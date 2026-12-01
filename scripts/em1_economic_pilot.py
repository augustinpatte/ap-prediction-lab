"""EM1 economic pilot driver (pre-registration config/preregistration_em1_economic.yaml, hash-checked).

Stages are separate, resumable and quota-aware. Nothing here supplies a decision: stage `replay` runs the
frozen model over recorded quotes. Outcomes are read only in stage `settle`, after the decision and execution
journal has been written and its sha256 recorded.

  python scripts/em1_economic_pilot.py lookup    # Vike market metadata, one request per condition, checkpointed
  python scripts/em1_economic_pilot.py manifest  # outcome-blind candidate manifest and exclusions
  python scripts/em1_economic_pilot.py replay    # genuine frozen-model replay, journal digest
  python scripts/em1_economic_pilot.py settle    # on-chain settlement of simulated positions, evaluation
Run `lookup` only after the Vike daily quota has reset (X-Vike-Quota-Reset); it stops before the last 25 requests.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import yaml

from appl.config import Config
from appl.em1_paper import genuine
from appl.em1_paper.evaluation import evaluate_arm
from appl.em1_paper.genuine import QuoteTable, Replay, Source
from appl.em1_paper.settlement import USDC_E, binary_position_id
from appl.entry_models.em1 import Bundle
from appl.ingestion import vike

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'data/archive/vike'
STATE_DIR = ROOT / 'data/em1_economic'
OUT = ROOT / 'reports/em1_economic'
PREREG = ROOT / 'config/preregistration_em1_economic.yaml'
CATEGORIES = ('politics', 'tech')
DAY = '2026-11-16'
ARMS = ('S1-P0-T300', 'S1-P0-T600', 'S1-P1-T300', 'S1-P1-T600', 'S1-P2R-T300', 'S1-P2R-T600', 'S1-P2-T300', 'S1-P2-T600',
        'S1-PC-T600', 'S2-P2-T600', 'S5-P0-T600', 'S10-P0-T600')
PRIMARY = 'S1-P0-T600'
SENS_ARMS = ('S1-P0-T300', 'S1-P0-T600', 'S1-P2R-T600', 'S1-PC-T600')
DBS = {'first_row_in_window': ('pilot.db', ARMS), 'state_in_force': ('pilot_state_in_force.db', SENS_ARMS)}


def prereg():
    doc = yaml.safe_load(PREREG.read_text())
    recorded = doc.pop('registration_hash')
    if doc.get('status') != 'FROZEN' or recorded != hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest():
        raise SystemExit('pre-registration is not frozen or its hash does not match; refusing to run')
    return doc, recorded


def frame():
    parts, digests = [], {}
    for category in CATEGORIES:
        path = ARCHIVE / f'l1_quotes__{DAY}__{category}.parquet'
        h = hashlib.sha256(path.read_bytes()).hexdigest()
        doc, _ = prereg()
        if h != doc['data']['sha256'][category]:
            raise SystemExit(f'{category} partition digest differs from the registration')
        digests[category] = h
        parts.append(pl.read_parquet(path).with_columns(pl.lit(category).alias('category')))
    return pl.concat(parts), digests


def source_for(digests):
    combined = hashlib.sha256(''.join(digests[c] for c in sorted(digests)).encode()).hexdigest()
    return Source(f'vike l1_quotes {DAY} ' + '+'.join(sorted(digests)), combined, provider='Vike (personal research licence)')


def cmd_lookup():
    cfg = Config()
    order = json.loads((ARCHIVE / '_lookup_order.json').read_text())['order']
    with vike.accounted_client(cfg, 'vike pilot: market metadata lookups (outcome-blind fields only)', 8_000_000,
                               requests_per_second=0.8) as client:
        done, stopped = vike.lookup_markets(client, order, quota_reserve=25, checkpoint=ARCHIVE / '_market_lookup.jsonl')
        print(json.dumps({'looked_up': len(done), 'pool': len(order), 'stopped': stopped, 'quota': client.last_quota}, indent=1))


def build_markets(data, digests):
    """Join archive tokens, Vike metadata and exclusions. Returns (markets, exclusions) with every drop counted."""
    lookup = {}
    path = ARCHIVE / '_market_lookup.jsonl'
    for line in path.read_text().splitlines() if path.exists() else []:
        row = json.loads(line)
        lookup[row['condition_id'].lower()] = row
    prior = json.loads((ARCHIVE / '_prior_ids.json').read_text())
    prior_c, prior_t = set(prior['conditions']), set(prior['tokens'])
    cat_of = {r['condition_id'].lower(): r['category'] for r in data.select('condition_id', 'category').unique().to_dicts()}
    tokens_of = {}
    for r in data.select('condition_id', 'token_id').unique().to_dicts():
        tokens_of.setdefault(r['condition_id'].lower(), set()).add(r['token_id'])
    markets, excluded = [], {}
    def drop(cid, why):
        excluded.setdefault(why, []).append(cid)
    for cid, category in sorted(cat_of.items()):
        row = lookup.get(cid)
        if row is None:
            drop(cid, 'not_looked_up_quota'); continue
        if row.get('unknown'):
            drop(cid, 'unknown_to_vike'); continue
        if cid in prior_c or tokens_of[cid] & prior_t:
            drop(cid, 'previously_studied'); continue
        if row.get('neg_risk') != 0:
            drop(cid, 'neg_risk_or_unknown_unsupported_settlement'); continue
        vt = [str(t) for t in row['token_ids']]
        derived = [binary_position_id(cid, i, USDC_E) for i in (1, 2)]
        if vt != derived or set(vt) != tokens_of[cid]:
            drop(cid, 'token_mapping_unverified'); continue
        slug = row.get('slug') or cid
        markets.append({'id': cid, 'event_id': 'fam:' + '-'.join(slug.split('-')[:4]), 'condition_cluster': cid,
                        'end': row['end_date'] / 1000., 'category': category, 'tokens': vt,
                        'outcomes': ['outcome_0', 'outcome_1'], 'slug': slug,
                        'end_source': 'vike /markets/{condition_id} end_date, retrieved after the event'})
    return markets, excluded


def cmd_manifest():
    doc, digest = prereg()
    data, digests = frame()
    markets, excluded = build_markets(data, digests)
    table = QuoteTable.from_frame(data.select('token_id', 'condition_id', 'ts', 'local_ts', 'bid', 'ask', 'bid_size', 'ask_size'), source_for(digests))
    rows = genuine.candidate_manifest(markets, table)
    usable = [r for r in rows if r['data_covers_decision']]
    payload = {'registration_hash': digest, 'archive_digests': digests, 'archive_day': DAY,
               'markets_in_pool': int(data['condition_id'].str.to_lowercase().n_unique()),
               'markets_eligible': len(markets), 'exclusions': {k: len(v) for k, v in excluded.items()},
               'excluded_ids': excluded, 'candidate_decisions': len(rows), 'decisions_with_data_at_decision_time': len(usable),
               'by_horizon': {h: sum(1 for r in usable if r['horizon'] == h) for h in genuine.HORIZONS},
               'markets_with_at_least_one_decision': len({r['market'] for r in usable}),
               'slug_families': len({m['event_id'] for m in markets}),
               'note': 'built from timestamps and metadata only; no price, no resolution status, no outcome was read',
               'markets': markets, 'rows': rows}
    OUT.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=1, sort_keys=True, allow_nan=False)
    (OUT / 'candidate_manifest.json').write_text(text + '\n')
    print(json.dumps({k: v for k, v in payload.items() if k not in ('markets', 'rows', 'excluded_ids')}, indent=1))
    print('candidate_manifest sha256', hashlib.sha256(text.encode()).hexdigest())


def cmd_replay():
    doc, digest = prereg()
    cfg = Config()
    manifest = json.loads((OUT / 'candidate_manifest.json').read_text())
    data, digests = frame()
    table = QuoteTable.from_frame(data.select('token_id', 'condition_id', 'ts', 'local_ts', 'bid', 'ask', 'bid_size', 'ask_size'), source_for(digests))
    bundle = Bundle.from_state(json.loads((ROOT / 'experiments/manifests/frozen_v3_candidates.json').read_text())['body']['entry_model'])
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    record = {'registration_hash': digest, 'written_utc': datetime.now(timezone.utc).isoformat(), 'modes': {}}
    for mode, (name, arms) in DBS.items():
        db = STATE_DIR / name
        if db.exists():
            raise SystemExit(f'{name} exists; never overwrite a journal (move it aside deliberately)')
        engine, counts = genuine.run(manifest['markets'], table, bundle, arms=arms, db_path=str(db), exec_mode=mode)
        record['modes'][mode] = {'db': name, 'journal_sha256_before_outcomes': genuine.journal_digest(engine), 'counts': counts,
                                 'funnels': {arm: genuine.funnel(engine, counts, arm) for arm in arms},
                                 'label': 'PRIMARY (pre-registered)' if mode == 'first_row_in_window' else 'EXPLORATORY sensitivity (amendment A1)'}
        engine.close()
    (OUT / 'pilot_journal.json').write_text(json.dumps(record, indent=1, sort_keys=True) + '\n')
    print(json.dumps({m: {'journal': v['journal_sha256_before_outcomes'], 'funnel': v['funnels'][PRIMARY if m == 'first_row_in_window' else 'S1-P0-T600']}
                      for m, v in record['modes'].items()}, indent=1))


def cmd_settle():
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.settlement import CTF, TOPIC
    from appl.ingestion.rpc import RpcClient
    doc, digest = prereg()
    journal = json.loads((OUT / 'pilot_journal.json').read_text())
    cfg = Config()
    manifest = json.loads((OUT / 'candidate_manifest.json').read_text())
    tokens = {m['id']: m['tokens'] for m in manifest['markets']}
    engines = {}
    for mode, (name, arms) in DBS.items():
        engines[mode] = Engine(STATE_DIR / name, None, arms=arms, research_mode=True)
        if genuine.journal_digest(engines[mode]) != journal['modes'][mode]['journal_sha256_before_outcomes']:
            raise SystemExit(f'{mode} journal changed since it was digested; refusing to read outcomes')
    open_markets = sorted({r[0] for e in engines.values() for r in e.db.execute('SELECT DISTINCT market FROM positions WHERE settled=0')})
    rpc = RpcClient(requests_per_second=4, max_download_bytes=200_000_000)
    latest = int(rpc.call('eth_blockNumber'), 16)
    report = {'markets_with_positions': len(open_markets), 'verified': 0, 'pending': {}}
    with vike.accounted_client(cfg, 'vike pilot: settlement block hints (read after journal digest)', 4_000_000, requests_per_second=0.8) as client:
        for cid in open_markets:
            hint = client.get_json(f'{vike.BASE}/v1/polymarket/settlements/{cid}')
            row = (hint[0] if isinstance(hint, list) and hint else hint) if hint else None
            block = None
            if isinstance(row, dict):
                for key in ('block_number', 'block', 'blockNumber'):
                    if isinstance(row.get(key), int):
                        block = row[key]; break
            if block is None:
                report['pending'][cid] = 'no block hint from the provider response'
                continue
            logs = rpc.call('eth_getLogs', [{'address': CTF, 'fromBlock': hex(max(0, block - 4)), 'toBlock': hex(block + 5), 'topics': [TOPIC, cid]}])
            if len(logs) != 1:
                report['pending'][cid] = f'{len(logs)} matching logs near the hinted block'
                continue
            receipt = rpc.call('eth_getTransactionReceipt', [logs[0]['transactionHash']])
            proof = {'log': logs[0], 'receipt': receipt, 'latest_block': latest, 'condition_id': cid, 'tokens': tokens[cid],
                     'received_at': time.time()}
            applied = 0
            for engine in engines.values():
                for r in engine.db.execute('SELECT id FROM positions WHERE market=? AND settled=0', (cid,)).fetchall():
                    applied += bool(engine.settle_onchain(r['id'], proof))
            if applied:
                report['verified'] += 1
            else:
                report['pending'][cid] = 'on-chain proof did not verify (confirmations, receipt or token mapping)'
    now = time.time()
    results = {mode: {arm: evaluate_arm(engine, arm, now, cluster_of=lambda p: p['event_id']) for arm in DBS[mode][1]}
               for mode, engine in engines.items()}
    (OUT / 'pilot_results.json').write_text(json.dumps({'registration_hash': digest, 'settlement': report, 'modes': results},
                                                       indent=1, sort_keys=True, default=str, allow_nan=False) + '\n')
    primary = results['first_row_in_window'][PRIMARY]
    with (ROOT / 'experiments/results/registry.jsonl').open('a') as handle:
        handle.write(json.dumps({'run': 'em1_economic_pilot_1', 'utc': datetime.now(timezone.utc).isoformat(),
                                 'registration_hash': digest,
                                 'journal_sha256': journal['modes']['first_row_in_window']['journal_sha256_before_outcomes'],
                                 'primary_arm': PRIMARY, 'primary': {k: primary[k] for k in
                                 ('positions', 'settled_positions', 'net_pnl_settled', 'event_weighted_return')}},
                                sort_keys=True, default=str) + '\n')
    for engine in engines.values():
        engine.close()
    print(json.dumps(report, indent=1))


if __name__ == '__main__':
    command = sys.argv[1] if len(sys.argv) > 1 else ''
    {'lookup': cmd_lookup, 'manifest': cmd_manifest, 'replay': cmd_replay, 'settle': cmd_settle}.get(
        command, lambda: sys.exit(__doc__))()
