"""L3 replay of the consumed experiment 2 day (2026-11-16) on its recorded top-of-book quotes, without sports.

Order, enforced by files: freeze (model written and hashed) -> replay (journals written, digests recorded) -> settle (only
then are verified settlements read from the experiment 2 proof cache). No request of any kind is made. A position without an
already-verified proof stays PENDING: it is never counted as zero and no proof is fetched.
"""
from __future__ import annotations

import json
import re
import shutil
import time
from datetime import datetime, timezone

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..config import Config
from ..em1_paper import genuine
from ..em1_paper.engine import HORIZONS, Engine
from ..multi_strategy import compare, expansion, ledger, pipeline, runner
from ..multi_strategy import holdout_identity as H
from ..multi_strategy import settlement as S
from . import data as D
from . import features as F
from . import model as EM
from . import registration
from .common import EXP2, OUT, ROOT, STATE, clean, jdump, registry, sha_file, utc
from .strategy import EM2Strategy, feature_row

DAY0 = 1794787200                       # 2026-11-16T00:00Z
FROZEN = ROOT / 'experiments/manifests/em2_frozen.json'
JOURNALS = ROOT / 'experiments/manifests/em2_replay_journals.json'
GRID_STEP, MAX_QUOTE_AGE, MAX_SPREAD = 300, 900, 0.10
ARMS = (runner.REFERENCE_ARM, runner.TARGET_ARM)
EXP2_STRATEGIES = ('EM1', 'C5-LOGISTIC-1H', 'C5-HIER-1H', 'CAL60-30D', 'CAL70-24H', 'CAL70-6H', 'B1-FAV-BENCH')
EM2_NAMES = ('EM2-MF-AX', 'EM2-MF-A', 'EM2-MF-0')
COMBINED = 'ALL_NONSPORT'
LONG_CRYPTO = re.compile(r'-(in|by|before)-')


# --- freeze ----------------------------------------------------------------------------------------------------------------
def freeze() -> dict:
    doc = registration.verify()
    if JOURNALS.exists():
        raise SystemExit('replay journals exist; the frozen model is never rewritten')
    cfg = Config()
    pool = D.labelled(cfg, pl.read_parquet(STATE / 'features.parquet')).filter(~pl.col('is_sport') & (pl.col('closed_ts') + 2 * 86400 < DAY0))
    w = T.event_weights(pool)
    states = {name: EM.EM2.variant(name).fit(pool, w).state() for name in EM2_NAMES}
    body = {'registration_sha256': registration.body_hash(doc), 'feature_version': F.VERSION, 'training_rows': pool.height,
            'training_events': pool['event_id'].n_unique(), 'training_cutoff_utc': utc(DAY0), 'latest_training_close_utc': utc(pool['closed_ts'].max()),
            'features_sha256': sha_file(STATE / 'features.parquet'), 'models': states}
    jdump(FROZEN, body)
    registry({'stage': 'freeze', 'frozen_sha256': sha_file(FROZEN), 'training_rows': pool.height})
    return {k: v for k, v in body.items() if k != 'models'} | {'frozen_sha256': sha_file(FROZEN)}


# --- universe and quote grids ------------------------------------------------------------------------------------------------
def universe() -> tuple[dict, list]:
    manifest = expansion.load_manifest()
    return manifest, [m for m in manifest['markets'] if m['category'] not in D.SPORTS]


def domain_of(market: dict) -> str:
    if market['category'] != 'crypto':
        return market['category']
    return 'crypto_long' if LONG_CRYPTO.search(market['slug']) or market['end'] - DAY0 > D.SHORT_CRYPTO_MAX_LIFE else 'crypto_short'


def grid_from_rows(rows: pl.DataFrame, tokens: list) -> pl.DataFrame:
    """Five-minute samples of the quote in force: (token_id, tau, bid, ask, bid_size, ask_size). A sample exists only if the
    last row RECEIVED at or before tau is two-sided and at most MAX_QUOTE_AGE old. Nothing is carried further."""
    instants = pl.DataFrame({'tau': np.arange(DAY0, DAY0 + 86400 + 1, GRID_STEP)}).with_columns((pl.col('tau') * 1000).alias('tau_ms'))
    wanted = pl.DataFrame({'token_id': sorted(tokens)}, schema={'token_id': pl.Utf8}).join(instants, how='cross').sort('tau_ms')
    rows = rows.sort(['local_ts', 'ts'], maintain_order=True)
    out = wanted.join_asof(rows, left_on='tau_ms', right_on='local_ts', by='token_id', strategy='backward', check_sortedness=False)
    out = out.with_columns([pl.col(c).cast(pl.Float64, strict=False) for c in ('bid', 'ask', 'bid_size', 'ask_size')])
    valid = ((pl.col('local_ts').is_not_null()) & (pl.col('tau_ms') - pl.col('local_ts') <= MAX_QUOTE_AGE * 1000)
             & (pl.col('bid') > 0) & (pl.col('ask') < 1) & (pl.col('bid') < pl.col('ask')) & (pl.col('bid_size') > 0) & (pl.col('ask_size') > 0))
    return out.filter(valid).select('token_id', 'tau', 'bid', 'ask', 'bid_size', 'ask_size').sort(['token_id', 'tau'])


def build_grids(markets: list) -> pl.DataFrame:
    path = STATE / 'replay_grids.parquet'
    if path.exists():
        return pl.read_parquet(path)
    tokens = [m['tokens'][0] for m in markets]
    wanted = pl.DataFrame({'token_id': tokens}, schema={'token_id': pl.Utf8})
    parts = []
    for category, _, file, _ in expansion.partitions():
        if category in D.SPORTS:
            continue
        df = pl.scan_parquet(file).select('token_id', 'ts', 'local_ts', 'bid', 'ask', 'bid_size', 'ask_size') \
            .join(wanted.lazy(), on='token_id', how='semi').collect(engine='streaming')
        if df.height:
            parts.append(grid_from_rows(df, df['token_id'].unique().to_list()))
    grids = pl.concat(parts).unique(['token_id', 'tau'], keep='first', maintain_order=True).sort(['token_id', 'tau'])
    STATE.mkdir(parents=True, exist_ok=True)
    grids.write_parquet(path)
    return grids


def histories(grids: pl.DataFrame, markets: list) -> dict:
    """{condition: (t, midpoint)} from samples whose spread is at most MAX_SPREAD (a wider midpoint is not a price)."""
    tight = grids.filter(pl.col('ask') - pl.col('bid') <= MAX_SPREAD + 1e-9)
    by_token = {k[0]: (v['tau'].to_numpy(), ((v['bid'] + v['ask']) / 2).to_numpy()) for k, v in tight.partition_by('token_id', as_dict=True).items()}
    empty = (np.array([], dtype=np.int64), np.array([]))
    return {m['id']: by_token.get(m['tokens'][0], empty) for m in markets}


def history_at(series: tuple, due: float) -> dict:
    """The five-minute and hourly histories as they existed at `due`."""
    t, p = series
    n = int(np.searchsorted(t, due, side='right'))
    t, p = t[:n], p[:n]
    hourly = t % 3600 == 0
    return {'m': (t, p), 'h': (t[hourly], p[hourly]), 'd': None}


def provider(hist: dict, domains: dict):
    return lambda market_id, due: {'history': history_at(hist[market_id], due), 'domain': domains[market_id]}


def strategies() -> dict:
    frozen = json.loads(FROZEN.read_text())
    exp2 = runner.build_strategies(pipeline.load_frozen(), pipeline.bundle())
    out = {name: EM2Strategy(frozen['models'][name]) for name in EM2_NAMES}
    out.update({sid: exp2[sid] for sid in EXP2_STRATEGIES})
    return out


def cohorts(markets: list) -> dict:
    out = {COMBINED: markets}
    for dom in D.DOMAINS:
        ms = [m for m in markets if domain_of(m) == dom]
        if ms:
            out[dom] = ms
    return out


def db_path(cohort: str, sid: str):
    return STATE / 'replay' / cohort / f'{sid}.db'


# --- replay ------------------------------------------------------------------------------------------------------------------
def replay() -> dict:
    registration.verify()
    manifest, markets = universe()
    table = expansion.load_table(manifest)
    grids = build_grids(markets)
    hist = histories(grids, markets)
    domains = {m['id']: domain_of(m) for m in markets}
    strats = strategies()
    window = (expansion.ts(expansion.plan()[2]), max(m['coverage'][1] for m in markets))
    record = {'frozen_model_sha256': sha_file(FROZEN), 'dataset_sha256': manifest['dataset_sha256'], 'journals': {},
              'strategy_config_hashes': {s: v.config_hash for s, v in strats.items()}}
    for cohort, ms in cohorts(markets).items():
        for sid, strat in strats.items():
            path = db_path(cohort, sid)
            path.parent.mkdir(parents=True, exist_ok=True)
            engine, counts = genuine.run(ms, table, None, arms=ARMS, initial_capital=1000., db_path=str(path), strategy=strat,
                                         horizons=list(strat.horizons), window=window, configuration=f'{sid}:{strat.config_hash[:12]}:R1',
                                         context_provider=provider(hist, domains))
            record['journals'][f'{cohort}:{sid}'] = {'journal_sha256': genuine.journal_digest(engine), 'counts': counts}
            engine.close()
        print(f'  cohort {cohort}: {len(ms)} markets done', flush=True)
    if JOURNALS.exists():
        old = json.loads(JOURNALS.read_text())
        if {k: v['journal_sha256'] for k, v in old['journals'].items()} != {k: v['journal_sha256'] for k, v in record['journals'].items()}:
            raise SystemExit('frozen EM2 replay journals exist and this replay differs; refusing to overwrite')
        return {'status': 'journals reproduced', 'journals': len(old['journals'])}
    record['written_utc'] = datetime.now(timezone.utc).isoformat()
    record['outcomes_read_before_this_record_by_this_run'] = False
    jdump(JOURNALS, record)
    registry({'stage': 'replay', 'journals': len(record['journals']), 'record_sha256': sha_file(JOURNALS)})
    return {'status': 'journals frozen before settlement', 'journals': len(record['journals']), 'markets': len(markets)}


# --- settlement and results ------------------------------------------------------------------------------------------------
def predictive_on_day(markets: list, cache, tokens_of: dict) -> tuple[dict, pl.DataFrame]:
    """Score each strategy's probability on decisions of the combined cohort whose market has a verified on-chain outcome."""
    y = {}
    for m in markets:
        rec = cache.get(m['id'], tokens_of[m['id']])
        if rec and rec.get('status') == 'verified':
            payouts = rec['proof']
            y[m['id']] = payout_first(payouts, m['tokens'])
    domain = {m['id']: domain_of(m) for m in markets}
    family = {m['id']: m['event_id'] for m in markets}
    rows = {}
    for sid in EM2_NAMES + ('EM1', 'C5-LOGISTIC-1H', 'C5-HIER-1H'):
        engine = Engine(db_path(COMBINED, sid), None, arms=ARMS, research_mode=True)
        for (payload,) in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (runner.REFERENCE_ARM,)):
            d = json.loads(payload)
            if d.get('predicted_probability_A') is None or y.get(d['market']) is None:
                continue
            key = (d['market'], d['horizon'])
            r = rows.setdefault(key, {'cid': d['market'], 'horizon': d['horizon'], 'domain': domain[d['market']], 'event_id': family[d['market']],
                                      'E': d['scheduled_end'], 'p': d['reference_probability_A'], 'y': y[d['market']],
                                      'spread': d['candidates'][0]['ask'] - d['candidates'][0]['bid']})
            r[f'p:{sid}'] = d['predicted_probability_A']
        engine.close()
    names = EM2_NAMES + ('EM1', 'C5-LOGISTIC-1H', 'C5-HIER-1H')
    frame = pl.DataFrame([{**r, **{f'p:{n}': r.get(f'p:{n}', float('nan')) for n in names}} for _, r in sorted(rows.items())], infer_schema_length=None)
    from . import evaluate as E
    out = {}
    for label, sub in (('all_books', frame), ('tight_books_spread_at_most_2c', frame.filter(pl.col('spread') <= 0.02 + 1e-9))):
        out[label] = {n: E.paired(sub, n) for n in names}
        out[label]['EM2-MF-AX_vs_EM1'] = E.paired(sub, 'EM2-MF-AX', 'EM1')
    return out, frame


def payout_first(proof: dict, tokens: list):
    """Payout of the first outcome token from a verified proof, through the existing on-chain verifier."""
    from ..multi_strategy.negrisk import verifier_for
    v = verifier_for(proof.get('structure'))(proof['log'], proof['latest_block'], proof['condition_id'], proof['tokens'], proof['received_at'])
    x = float(v['token_payouts'][str(tokens[0])])
    return x if x in (0.0, 1.0) else None


def apply_proofs(engine, cache, tokens_of) -> int:
    n = 0
    for r in engine.db.execute('SELECT id,market FROM positions WHERE settled=0').fetchall():
        rec = cache.get(r['market'], tokens_of[r['market']])
        if rec and rec.get('status') == 'verified':
            n += bool(engine.settle_onchain(r['id'], rec['proof']))
    return n


def pending_bounds(engine, arm) -> dict:
    """Unsettled positions are not zero: net P&L if every one of them lost, and if every one won."""
    worst = best = realised = 0.0
    n = 0
    for r in engine.db.execute('SELECT id,payload,settled FROM positions WHERE arm=?', (arm,)):
        p = json.loads(r['payload'])
        if r['settled']:
            realised += json.loads(engine.db.execute('SELECT payload FROM settlements WHERE id=?', (r['id'],)).fetchone()[0])['realized_pnl']
        else:
            n += 1
            worst -= p['total_acquisition_cost']
            best += p['shares'] - p['total_acquisition_cost']
    return {'pending_positions': n, 'net_if_all_pending_lose': realised + worst, 'net_if_all_pending_win': realised + best}


def settle(now=None) -> dict:
    doc = registration.verify()
    now = now or time.time()
    rec = json.loads(JOURNALS.read_text())
    manifest, markets = universe()
    table = expansion.load_table(manifest)
    tokens_of = {m['id']: m['tokens'] for m in markets}
    cache = S.ProofCache(EXP2 / 'proof_cache.jsonl')
    results = {}
    for cohort, ms in cohorts(markets).items():
        ids = {m['id'] for m in ms}
        results[cohort] = {}
        for sid in EM2_NAMES + EXP2_STRATEGIES:
            frozen_db = db_path(cohort, sid)
            copy = frozen_db.with_suffix('.settled.db')
            shutil.copy(frozen_db, copy)
            engine = Engine(copy, None, arms=ARMS, research_mode=True)
            if genuine.journal_digest(engine) != rec['journals'][f'{cohort}:{sid}']['journal_sha256']:
                raise SystemExit(f'{cohort}:{sid} journal changed since it was frozen')
            apply_proofs(engine, cache, tokens_of)
            counts = rec['journals'][f'{cohort}:{sid}']['counts']
            led, _ = ledger.build_ledger(frozen_db, frozen_db.with_suffix('.ledger.db'), [m for m in manifest['markets'] if m['id'] in ids], table,
                                         ARMS, cache, tokens_of, initial_capital=engine.initial_capital)
            results[cohort][sid] = {}
            for arm in ARMS:
                funnel = runner.funnel(engine, counts, arm)
                frozen_basis = compare.arm_metrics(engine, arm, now)
                replayed = ledger.ledger_metrics(led, arm, now, policy_label='TARGET50' if arm == runner.TARGET_ARM else 'REFERENCE')
                results[cohort][sid][arm] = {
                    'funnel': {k: funnel[k] for k in ('decisions_recorded', 'decision_reasons', 'valid_rule_invocations', 'eligible_signals',
                                                      'execution_reasons', 'simulated_acquisitions')},
                    'frozen_basis': {k: v for k, v in frozen_basis.items() if k not in ('arm',)},
                    'pending_bounds': pending_bounds(engine, arm),
                    'recycling_ledger': {k: v for k, v in replayed.items() if k not in ('positions', 'series', 'by_event_end', 'event_pnl')}}
            led.close()
            engine.close()
            copy.unlink()                                       # derived copies, rebuilt on every run
            frozen_db.with_suffix('.ledger.db').unlink()
    predictive, _ = predictive_on_day(markets, cache, tokens_of)
    reg = H.ProtectedRegistry.from_json(json.loads((ROOT / 'data/protected/identity_registry.json').read_text()))
    refused = {}
    for m in markets:
        ok, why = H.classify(reg, condition_id=m['id'], token_ids=m['tokens'], slug=m['slug'], scheduled_end=m['end'])
        for w in why:
            refused[w] = refused.get(w, 0) + 1
    grids = build_grids(markets)
    hist = histories(grids, markets)
    availability, total = {}, 0
    for row in manifest['rows']:
        if row['market'] not in hist or not row['usable_at_decision']:
            continue
        total += 1
        feats = feature_row(history_at(hist[row['market']], row['due']), row['due'])
        for n in F.PRICE_ANTI + F.PRICE_SYM:
            availability[n] = availability.get(n, 0) + (1 if np.isfinite(feats[n]) else 0)
    proofs = sum(1 for m in markets if (r := cache.get(m['id'], tokens_of[m['id']])) and r.get('status') == 'verified')
    payload = {'registration_sha256': registration.body_hash(doc),
               'label': 'L3 recorded top-of-book paper replay of ONE consumed UTC day (2026-11-16). Exploratory. Not confirmation.',
               'universe': {'markets': len(markets), 'markets_with_a_verified_outcome_on_file': proofs,
                            'by_domain': {d: len(v) for d, v in cohorts(markets).items()},
                            'usable_decisions': total, 'feature_availability_share': {k: v / total for k, v in availability.items()},
                            'would_be_refused_by_the_later_identity_amendment': refused,
                            'settlement_note': 'proofs come from the experiment 2 cache; no new request was made, so some positions can be pending'},
               'predictive_on_verified_decisions': {'warning': 'the verified subset was chosen by which strategies had signals in experiment 2: NOT a random sample',
                                                    **predictive},
               'cohorts': results}
    jdump(STATE / 'l3.json', clean(payload))
    top = {sid: {arm: {k: results[COMBINED][sid][arm]['frozen_basis'][k] for k in
                       ('acquisitions', 'settled_positions', 'pending_positions', 'net_realized_pnl', 'return_on_deployed_capital_settled')}
                 for arm in ARMS} for sid in results[COMBINED]}
    registry({'stage': 'settle', 'combined_non_sport': top})
    return {'universe': {k: payload['universe'][k] for k in ('markets', 'markets_with_a_verified_outcome_on_file', 'usable_decisions')}, 'combined': top}
