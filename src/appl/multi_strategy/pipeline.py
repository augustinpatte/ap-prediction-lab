"""Stage functions of the multi-strategy evaluation. Each stage is resumable and prints a JSON summary.

  check -> freeze -> register -> verify -> lookup -> manifest -> replay -> settle -> compare -> dashboard
Outcomes are read only by `settle` and `compare`, after `replay` has written the journal digests.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import yaml

from appl.config import Config
from appl.em1_paper import genuine
from appl.em1_paper.engine import Engine, HORIZONS
from appl.em1_paper.genuine import QuoteTable, Source
from appl.em1_paper.universe import build_markets
from appl.entry_models.em1 import Bundle
from appl.ingestion import vike
from appl.multi_strategy import compare, freeze, registration, runner
from appl.multi_strategy import settlement as S
from appl.multi_strategy.quota import QuotaState

ROOT = Path(__file__).resolve().parents[3]
ARCHIVE = ROOT / 'data/archive/vike'
STATE = ROOT / 'data/multi_strategy'
OUT = ROOT / 'reports/multi_strategy_economic'
DAY, CATEGORIES = '2026-11-16', ('politics', 'tech')
RESERVE = 25                      # requests kept back at every stage for failures, retries and probes
ORDER_KEY = 'ms-economic-1:'


def jdump(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, indent=1, sort_keys=True, default=str, allow_nan=False) + '\n')


def sha_text(text) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def load_frozen():
    return json.loads((ROOT / registration.FROZEN_FILE).read_text())


def bundle():
    return Bundle.from_state(json.loads((ROOT / 'experiments/manifests/frozen_v3_candidates.json').read_text())['body']['entry_model'])


def archive_frame(doc=None):
    em1 = yaml.safe_load((ROOT / 'config/preregistration_em1_economic.yaml').read_text())
    parts, digests = [], {}
    for category in CATEGORIES:
        path = ARCHIVE / f'l1_quotes__{DAY}__{category}.parquet'
        h = freeze.sha256_file(path)
        if h != em1['data']['sha256'][category]:
            raise SystemExit(f'{category} partition digest differs from the registration')
        digests[category] = h
        parts.append(pl.read_parquet(path).with_columns(pl.lit(category).alias('category')))
    return pl.concat(parts), digests


def quote_table(data, digests):
    combined = hashlib.sha256(''.join(digests[c] for c in sorted(digests)).encode()).hexdigest()
    src = Source(f'vike l1_quotes {DAY} ' + '+'.join(sorted(digests)), combined, provider='Vike (personal research licence)')
    return QuoteTable.from_frame(data.select('token_id', 'condition_id', 'ts', 'local_ts', 'bid', 'ask', 'bid_size', 'ask_size'), src)


# ---------------------------------------------------------------------------------------------------------------------
def stage_freeze():
    path = ROOT / registration.FROZEN_FILE
    if path.exists():
        raise SystemExit('the frozen parameter file exists; it is never regenerated after registration')
    built = freeze.build(Config())
    jdump(path, built['frozen'])
    jdump(OUT / 'historical_lead_reconstruction.json', built['reconstruction'])
    return {'frozen_sha256': freeze.sha256_file(path), 'cells_usable': {k: v['usable'] for k, v in built['frozen']['cells'].items()},
            'c5_verified_reuse': {k: v['verified_reuse'] for k, v in built['frozen']['c5'].items()}}


def stage_register():
    return {'registration_hash': registration.write(ROOT)}


def stage_verify():
    doc = registration.verify(ROOT)
    return {'registration_hash': doc['registration_hash'], 'strategies': sorted(doc['strategies_included']), 'status': doc['status']}


def lookup_order():
    return json.loads((ARCHIVE / '_lookup_order.json').read_text())['order']


def lookup_status():
    done = {}
    path = ARCHIVE / '_market_lookup.jsonl'
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        done[row['condition_id'].lower()] = row
    order = lookup_order()
    return {'pool': len(order), 'looked_up': sum(1 for c in order if c.lower() in done), 'remaining': sum(1 for c in order if c.lower() not in done)}


def stage_lookup(max_requests=None, clock=time.time):
    """Vike market metadata, one request per condition, checkpointed after every response. The persistent quota state is
    consulted BEFORE each request; an exhausted endpoint is not polled."""
    state = QuotaState(STATE / 'quota_state.json', clock=clock)
    status = lookup_status()
    if not status['remaining']:
        return {**status, 'stopped': None, 'note': 'lookup complete'}
    ok, why = state.permit(RESERVE)
    if not ok:
        return {**status, 'stopped': why, 'requests_made': 0}
    cfg = Config()
    order = lookup_order()
    checkpoint = ARCHIVE / '_market_lookup.jsonl'
    done = {json.loads(l)['condition_id'].lower() for l in checkpoint.read_text().splitlines() if l.strip()} if checkpoint.exists() else set()
    made, stopped = 0, None
    with vike.accounted_client(cfg, 'multi-strategy: Vike market metadata lookups (outcome-blind fields only)', 8_000_000, requests_per_second=0.8) as client:
        for cid in order:
            if cid.lower() in done:
                continue
            if max_requests is not None and made >= max_requests:
                stopped = f'--max-requests {max_requests} reached'
                break
            ok, why = state.permit(RESERVE)
            if not ok:
                stopped = why
                break
            try:
                rows = client.get_json(f'{vike.BASE}/v1/polymarket/markets/{cid}')
            except Exception as exc:                       # 429 after the client's single retry, or a refusal: stop, never loop
                state.observe(client.last_quota, 'lookup (error)')
                stopped = f'request failed, stopping safely: {type(exc).__name__}'
                break
            made += 1
            state.observe(client.last_quota, 'lookup')
            row = ({k: rows[0].get(k) for k in vike.MARKET_FIELDS} | {'source': rows[0].get('source')}) if rows else {'condition_id': cid, 'unknown': True}
            with checkpoint.open('a') as handle:
                handle.write(json.dumps(row, sort_keys=True) + '\n')
            done.add(cid.lower())
    return {**lookup_status(), 'requests_made': made, 'stopped': stopped, 'quota_last': (state.state.get('last') or {})}


def stage_manifest(require_complete=True):
    doc = registration.verify(ROOT)
    st = lookup_status()
    if require_complete and st['remaining']:
        return {**st, 'stopped': f"{st['remaining']} market lookups are still pending; the universe is frozen only when the outcome-blind lookup is complete. Run `lookup` again after the provider quota reset."}
    data, digests = archive_frame()
    markets, excluded = build_markets(data, ARCHIVE)
    table = quote_table(data, digests)
    rows = genuine.candidate_manifest(markets, table)
    usable = [r for r in rows if r['data_covers_decision']]
    payload = {'registration_hash': doc['registration_hash'], 'archive_digests': digests, 'archive_day': DAY,
               'markets_in_pool': int(data['condition_id'].str.to_lowercase().n_unique()), 'markets_eligible': len(markets),
               'exclusions': {k: len(v) for k, v in excluded.items()}, 'excluded_ids': excluded, 'candidate_decisions': len(rows),
               'decisions_with_data_at_decision_time': len(usable),
               'by_horizon': {h: sum(1 for r in usable if r['horizon'] == h) for h in HORIZONS},
               'markets_with_at_least_one_decision': len({r['market'] for r in usable}),
               'slug_families': len({m['event_id'] for m in markets}), 'conditions': len(markets),
               'note': 'built from timestamps and metadata only; no price, resolution status or outcome was read', 'markets': markets, 'rows': rows}
    text = json.dumps(payload, indent=1, sort_keys=True, allow_nan=False)
    (OUT).mkdir(parents=True, exist_ok=True)
    (OUT / 'candidate_manifest.json').write_text(text + '\n')
    return {k: v for k, v in payload.items() if k not in ('markets', 'rows', 'excluded_ids')} | {'candidate_manifest_sha256': sha_text(text)}


def journal_parts(engine):
    d = [list(r) for r in engine.db.execute('SELECT id,payload FROM decisions ORDER BY id')]
    e = [list(r) for r in engine.db.execute('SELECT id,payload FROM executions ORDER BY id')]
    return sha_text(json.dumps(d, sort_keys=True)), sha_text(json.dumps(e, sort_keys=True))


def stage_replay():
    doc = registration.verify(ROOT)
    if not (OUT / 'candidate_manifest.json').exists():
        raise SystemExit('no candidate manifest; run `manifest` first')
    manifest_text = (OUT / 'candidate_manifest.json').read_text()
    manifest = json.loads(manifest_text)
    if manifest['registration_hash'] != doc['registration_hash']:
        raise SystemExit('the candidate manifest was built under a different registration')
    data, digests = archive_frame()
    table = quote_table(data, digests)
    frozen = load_frozen()
    strategies = runner.build_strategies(frozen, bundle())
    record = runner.run_all(manifest['markets'], table, strategies, STATE)
    parts = {}
    for sid in strategies:
        for mode in runner.MODES:
            eng = Engine(STATE / runner.db_name(sid, mode), None, arms=runner.arms_for(sid, mode), research_mode=True)
            parts[f'{sid}:{mode}'] = dict(zip(('decision_journal_sha256', 'execution_journal_sha256'), journal_parts(eng)))
            eng.close()
    freeze_record = {'registration_hash': doc['registration_hash'], 'dataset_hash': manifest['archive_digests'],
                     'candidate_manifest_sha256': sha_text(manifest_text), 'frozen_parameters_sha256': doc['frozen_parameters']['sha256'],
                     'model_hashes': {'EM1_manifest_sha256': frozen['em1']['manifest_sha256_registered'],
                                      'strategy_config_hashes': {s: v.config_hash for s, v in strategies.items()}},
                     'combined_journal_sha256': record['combined_journal_sha256'], 'journals': parts,
                     'written_utc': datetime.now(timezone.utc).isoformat(), 'outcomes_read_before_this_record': False}
    path = STATE / 'journal_record.json'
    if path.exists():
        old = json.loads(path.read_text())
        if old['combined_journal_sha256'] != freeze_record['combined_journal_sha256'] or old['journals'] != parts:
            raise SystemExit('a frozen journal record exists and differs; refusing to overwrite')
        return {'status': 'journal already frozen and reproduced', 'combined_journal_sha256': old['combined_journal_sha256']}
    jdump(path, freeze_record)
    jdump(OUT / 'journal_record.json', freeze_record)
    return {'status': 'journals frozen before any outcome', 'combined_journal_sha256': record['combined_journal_sha256'],
            'strategies': {s: {m: v['counts']['admitted'] for m, v in d['modes'].items()} for s, d in record['strategies'].items()}}


def open_engines():
    frozen = load_frozen()
    out = {}
    for sid in runner.build_strategies(frozen, None).keys() | {'EM1'}:
        for mode in runner.MODES:
            p = STATE / runner.db_name(sid, mode)
            if p.exists():
                out[(sid, mode)] = Engine(p, None, arms=runner.arms_for(sid, mode), research_mode=True)
    return out


def verify_journals_unchanged(engines):
    rec = json.loads((STATE / 'journal_record.json').read_text())
    for (sid, mode), eng in engines.items():
        d, e = journal_parts(eng)
        want = rec['journals'][f'{sid}:{mode}']
        if (d, e) != (want['decision_journal_sha256'], want['execution_journal_sha256']):
            raise SystemExit(f'{sid}:{mode} journal changed since it was frozen; refusing to read outcomes')


def priority_order(engines):
    held = sorted({r[0] for e in engines.values() for r in e.db.execute('SELECT DISTINCT market FROM positions WHERE settled=0')},
                  key=lambda c: sha_text(ORDER_KEY + c))
    cells = set()
    for (sid, mode), e in engines.items():
        if mode != 'first_row_in_window' or not (sid.startswith('CAL') or sid.startswith('FAV')):
            continue
        for r in e.db.execute('SELECT payload FROM decisions WHERE arm=?', (runner.PRIMARY_ARM,)):
            d = json.loads(r[0])
            named = [a for a in (d.get('strategy_decision') or {}).get('assessments', []) if a.get('note') is None]
            if named and d.get('strategy_invoked'):
                cells.add(d['market'])
    second = sorted(cells - set(held), key=lambda c: sha_text(ORDER_KEY + c))
    return held, second


def stage_settle(max_requests=None, clock=time.time):
    registration.verify(ROOT)
    engines = open_engines()
    verify_journals_unchanged(engines)
    manifest = json.loads((OUT / 'candidate_manifest.json').read_text())
    tokens_of = {m['id']: m['tokens'] for m in manifest['markets']}
    held, second = priority_order(engines)
    state = QuotaState(STATE / 'quota_state.json', clock=clock)
    cache = S.ProofCache(STATE / 'proof_cache.jsonl')
    todo = [c for c in held + second if cache.get(c, tokens_of[c]) is None or cache.get(c, tokens_of[c])['status'] != 'verified']
    result = {'conditions_with_positions': len(held), 'in_cell_without_position': len(second), 'to_fetch_or_apply': len(todo)}
    cfg = Config()
    from appl.ingestion.rpc import RpcClient
    rpc = RpcClient(requests_per_second=4, max_download_bytes=200_000_000)
    made = [0]
    try:
        latest = int(rpc.call('eth_blockNumber'), 16)
        with vike.accounted_client(cfg, 'multi-strategy: settlement block hints (after the journals were frozen)', 4_000_000, requests_per_second=0.8) as client:
            def vike_get(path):
                if max_requests is not None and made[0] >= max_requests:
                    raise S.Stop(f'--max-requests {max_requests} reached')
                try:
                    out = client.get_json(vike.BASE + path)
                except Exception as exc:
                    state.observe(client.last_quota, 'settle (error)')
                    raise S.Stop(f'request failed, stopping safely: {type(exc).__name__}')
                made[0] += 1
                state.observe(client.last_quota, 'settle')
                return out

            def permit(reserve):
                return state.permit(reserve)
            rep = S.settle_conditions(held + second, tokens_of, cache, [e for e in engines.values() if True], vike_get=vike_get, rpc=rpc,
                                      latest_block=latest, permit=permit, reserve=RESERVE)
    finally:
        rpc.close()
    for e in engines.values():
        e.close()
    result.update(rep | {'vike_requests': made[0], 'rpc_requests': rpc.requests_made, 'tiers': 'positions first, then in-cell replication conditions'})
    jdump(OUT / 'settlement_status.json', result)
    return result


# ---------------------------------------------------------------------------------------------------------------------
def stage_compare(now=None):
    registration.verify(ROOT)
    engines = open_engines()
    verify_journals_unchanged(engines)
    manifest = json.loads((OUT / 'candidate_manifest.json').read_text())
    rec = json.loads((STATE / 'journal_record.json').read_text())
    frozen = load_frozen()
    strategies = runner.build_strategies(frozen, bundle())
    counts = {}
    mj = json.loads((STATE / 'multi_journal.json').read_text())
    for sid, d in mj['strategies'].items():
        for mode, v in d['modes'].items():
            counts[(sid, mode)] = v['counts']
    cache = S.ProofCache(STATE / 'proof_cache.jsonl')
    meta = {sid: s.describe() for sid, s in strategies.items()}
    res = compare.compare_all(engines, cache, manifest['markets'], counts, now or time.time(), meta)
    for k, v in res.items():
        jdump(OUT / f'{k}.json', {'registration_hash': rec['registration_hash'], 'combined_journal_sha256': rec['combined_journal_sha256'],
                                  'label': 'RETROSPECTIVE recorded top-of-book comparison; not prospective, not confirmation', k: v})
    for e in engines.values():
        e.close()
    with (ROOT / 'experiments/results/registry.jsonl').open('a') as handle:
        em1 = res['portfolio_comparison'].get('EM1', {}).get('first_row_in_window', {}).get(compare.PRIMARY_ARM, {})
        handle.write(json.dumps({'run': 'multi_strategy_economic_1', 'utc': datetime.now(timezone.utc).isoformat(), 'registration_hash': rec['registration_hash'],
                                 'journal_sha256': rec['combined_journal_sha256'],
                                 'screens': {sid: d['first_row_in_window'][compare.PRIMARY_ARM]['screen'][0] for sid, d in res['portfolio_comparison'].items()
                                             if 'first_row_in_window' in d and compare.PRIMARY_ARM in d['first_row_in_window']},
                                 'em1_primary_economic_results': em1.get('economic_results')}, sort_keys=True, default=str) + '\n')
    return {'strategies': sorted(res['portfolio_comparison']), 'screens': {sid: d['first_row_in_window'][compare.PRIMARY_ARM]['screen']
                                                                          for sid, d in res['portfolio_comparison'].items()}}
