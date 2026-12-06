"""Experiment 2 (MULTI-STRATEGY-ECONOMIC-2): the same registered strategies over new, multi-day recorded data.

  register -> download -> metadata -> universe -> replay (journals frozen) -> settle -> ledger -> compare

Nothing about the strategies, thresholds, latencies, fees, portfolios or screens changes. What changes is registered in
config/preregistration_multi_strategy_2.yaml: the data (more UTC days and categories), the outcome-blind universe rule,
a second verified settlement structure, and a bound that stops a quote being carried past the end of the data.
Outcomes enter only in `settle` and `compare`, after the journal digests are written. The first experiment's files are
never written by this module.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import yaml

from appl.config import Config
from appl.em1_paper.engine import HORIZONS, Engine, arm_latency
from appl.em1_paper.genuine import EXEC_WINDOW_SECONDS, QuoteTable, Source
from appl.ingestion import vike
from appl.ingestion.http import AccessRefused
from appl.ingestion.storage import BudgetExceeded
from appl.multi_strategy import amendment, compare, inventory, ledger, negrisk, pipeline, registration, runner
from appl.multi_strategy import settlement as S
from appl.multi_strategy.holdout_guard import require_admissible_for_evaluation
from appl.multi_strategy.quota import QuotaState

ROOT = Path(__file__).resolve().parents[3]
ID = 'MULTI-STRATEGY-ECONOMIC-2'
PREREG_FILE = 'config/preregistration_multi_strategy_2.yaml'
STATE = ROOT / 'data/multi_strategy2'
ARCHIVE = ROOT / 'data/archive/vike2'
FIRST = ROOT / 'data/archive/vike'                      # experiment 1 files, read only
OUT = ROOT / 'reports/multi_strategy_2'
COHORT_START = date(2026, 11, 17)
STREAM = 'l1_quotes'


def _days(a, b):
    return [f'2026-11-{d:02d}' for d in range(a, b + 1)]


# Registered acquisition plan. Sizes come from the public archive index; the total stays under BYTE_CAP.
PLAN = {'politics': _days(17, 22), 'tech': _days(17, 22), 'finance': _days(17, 21), 'economy': _days(17, 21),
        'geopolitics': _days(17, 21), 'weather': _days(17, 18)}
LOOKBACK = {'politics': '2026-11-16', 'tech': '2026-11-16'}      # already held; only supplies quotes in force early on the 17th
CATEGORIES = tuple(PLAN)
BYTE_CAP = 1_850_000_000
LIST_QUERIES = tuple(f'november-{d}' for d in range(17, 30)) + tuple(f'december-{d}' for d in range(1, 7))
ORDER_KEY = 'ms-economic-2:'
RESERVE = 25                    # requests never spent
SETTLE_RESERVE = 40             # kept back from metadata so settlement can start the same day
AMENDMENT_FILE = 'config/amendment_multi_strategy_2_A1_served_day.yaml'
SERVED_DAY = '2026-11-16'
A1_CATEGORIES = ('weather', 'finance', 'economy', 'geopolitics', 'pop-culture', 'crypto', 'sports')    # acquisition order
A1_QUERIES = tuple(f'{stem}{d}' for d in ('16', '17', '19', '23', '30') for stem in ('november-', '2026-11-')) + ('december-16', '2026-12-16')
LATENCIES = tuple(sorted({arm_latency(a) for a in runner.EM1_ARMS + runner.OTHER_ARMS + runner.STATE_ARMS + (runner.TARGET_ARM,)}))


def ts(day: date) -> float:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()


def jdump(path, obj):
    pipeline.jdump(path, obj)


def sha(text) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def registry(entry):
    with (ROOT / 'experiments/results/registry.jsonl').open('a') as handle:
        handle.write(json.dumps({'run': 'multi_strategy_economic_2', 'utc': datetime.now(timezone.utc).isoformat()} | entry, sort_keys=True, default=str) + '\n')


# --- registration ------------------------------------------------------------------------------------------------------
def _hash(doc) -> str:
    return sha(json.dumps({k: v for k, v in doc.items() if k != 'registration_hash'}, sort_keys=True, default=str))


def build_registration(root=ROOT, now=None) -> dict:
    base = registration.verify(root)
    am = amendment.verify(root)
    return {
        'id': ID, 'status': 'FROZEN', 'frozen_utc': (now or datetime.now(timezone.utc)).isoformat(),
        'results_seen': ('Experiment 1 only: two conditions, both resolved for the acquired side, held by two state-in-force EM1 arms. '
                         'Those fills used a quote carried past the end of the archive and support no conclusion. No outcome of any condition '
                         'admissible here had been read, and no quote of any day from 2026-11-17 had been downloaded or opened.'),
        'purpose': 'A larger outcome-blind sample for the unchanged registered strategies. A shortlist screen only: not confirmation, not income.',
        'evidence_label': 'RETROSPECTIVE recorded top-of-book comparison on several UTC days. Hypothetical paper simulation.',
        'inherits': {'registration_hash': base['registration_hash'], 'amendment_hash': am['amendment_hash'],
                     'frozen_parameters_sha256': base['frozen_parameters']['sha256'],
                     'strategies': {s: v['config_hash'] for s, v in base['strategies_included'].items()},
                     'unchanged': ['strategy rules and parameters', 'reference R1', 'horizons', 'price ceilings', 'latencies 300 s and 600 s',
                                   'first-row-in-60-seconds primary execution', 'half-spread gate', 'minimum shares', 'assumed fees and sensitivities',
                                   '$1000 reference portfolios', 'TARGET50 portfolios and limits', 'statistics, Holm family and screen']},
        'primary': 'EM1 S1-P0-T600, first_row_in_window: net return per dollar deployed on settled positions, cluster = slug family',
        'data': {'provider': 'Vike Polymarket archive, personal non-commercial research licence', 'stream': STREAM, 'layout': 'category partitions',
                 'plan': PLAN, 'lookback_only': LOOKBACK, 'byte_cap': BYTE_CAP, 'order': 'date ascending, then category in the listed order',
                 'refusal': 'the first refusal ends acquisition; it is recorded and never retried or routed around',
                 'category_rule': 'categories the frozen models and fee table cover; elections, esports, ai, sports and crypto are not taken (not covered, or over the byte cap)'},
        'cohort': {'decision_start_utc': COHORT_START.isoformat() + 'T00:00:00Z',
                   'decision_end': 'end of the last contiguous recorded day of the market\'s category',
                   'coverage_bound': 'a quote in force exists only if both the instant and the row lie inside the contiguous recorded days; '
                                     'applies to decisions and to the state-in-force sensitivity'},
        'universe': {'rule': 'every condition of the acquired partitions with exactly two tokens, provider metadata obtained within the registered request budget, '
                             'a verified settlement structure and at least one decision instant inside its recorded days with both tokens already quoted',
                     'metadata_order': ['experiment 1 lookups already held', 'market list queries (words in the slug) ' + ', '.join(LIST_QUERIES),
                                        'one lookup per remaining condition in ascending sha256("ms-economic-2:" + condition_id)'],
                     'metadata_fields': list(vike.MARKET_FIELDS), 'dropped_fields': ['active', 'closed'],
                     'excluded': ['previously studied conditions or tokens', 'every condition admitted by experiment 1 and every condition in its slug families',
                                  'the condition touched by the collateral verification', 'scheduled end inside the sealed V2 window',
                                  'token ids matching neither verified structure'],
                     'neg_risk_flag': 'recorded, not used: on chain, flagged conditions with ordinary token ids trade on the ordinary exchange',
                     'selection_bias_note': 'the list queries over-sample markets whose title names a date; this is an inclusion rule, not a representative sample'},
        'settlement': {'structures': {negrisk.ORDINARY: 'USDC.e binary positions', negrisk.NEGRISK: {'adapter': negrisk.NEG_RISK_ADAPTER, 'wrapped_collateral': negrisk.WRAPPED_COLLATERAL}},
                       'source': 'provider bulk settlements as a block pointer only; proof from the Polygon log, receipt, block time and 128 confirmations',
                       'access': 'only after the journals are frozen and re-verified', 'order': ['held positions', 'in-cell calibration conditions', 'C5 invoked conditions']},
        'known_limits': ['end dates are retrieved after the event; their stability at resolution is checked and reported, not assumed',
                         'top of book only', 'fees assumed', 'slug families are a proxy for events', 'a few days of decisions support no income statement'],
        'amendments': []}


def register(root=ROOT):
    path = root / PREREG_FILE
    if path.exists():
        raise SystemExit('experiment 2 is already registered; amendments are appended by hand with a date and a results-seen flag')
    if (root / 'data/multi_strategy2/journal_record.json').exists() or list((root / 'data/archive/vike2').glob('*.parquet')):
        raise SystemExit('experiment 2 data or journals already exist; registration after the fact is refused')
    doc = build_registration(root)
    doc['registration_hash'] = _hash(doc)
    path.write_text(yaml.safe_dump(doc, sort_keys=True, width=140, allow_unicode=True))
    registry({'stage': 'register', 'registration_hash': doc['registration_hash']})
    return {'registration_hash': doc['registration_hash']}


def verify(root=ROOT) -> dict:
    doc = verify_base(root)
    am = amended(root)
    if am and am['amends'] != doc['registration_hash']:
        raise SystemExit('amendment A1 belongs to another registration; refusing to run')
    return doc


def verify_base(root=ROOT) -> dict:
    doc = yaml.safe_load((root / PREREG_FILE).read_text())
    if doc.get('status') != 'FROZEN' or doc.get('registration_hash') != _hash(doc):
        raise SystemExit('experiment 2 registration is not frozen or its hash does not match; refusing to run')
    base = registration.verify(root)
    if doc['inherits']['registration_hash'] != base['registration_hash'] or doc['inherits']['frozen_parameters_sha256'] != base['frozen_parameters']['sha256']:
        raise SystemExit('the inherited registration or frozen parameters changed; refusing to run')
    if doc['data']['plan'] != PLAN or doc['data']['byte_cap'] != BYTE_CAP:
        raise SystemExit('the acquisition plan in the code differs from the registered plan; refusing to run')
    return doc


def build_amendment(root=ROOT, now=None) -> dict:
    doc = verify_base(root)
    refusal = json.loads((root / 'data/archive/vike2/refusal.json').read_text())
    if (root / 'data/multi_strategy2/journal_record.json').exists() or records(root):
        raise SystemExit('this amendment must precede any experiment 2 data and journal')
    return {'id': ID + '-A1', 'status': 'FROZEN', 'frozen_utc': (now or datetime.now(timezone.utc)).isoformat(),
            'amends': doc['registration_hash'], 'results_seen': False, 'outcomes_seen': False, 'new_quotes_seen': False,
            'trigger': {'refused': refusal, 'effect': 'the first registered request (a 17 November file) was refused; no file was received'},
            'respecting_the_refusal': ['no file dated 2026-11-17 or later is requested again', 'nothing is retried, no other account, route or host is used, nothing is paid',
                                       'any further refusal ends acquisition completely'],
            'change': {'plan': {c: [SERVED_DAY] for c in A1_CATEGORIES},
                       'why_this_day': 'the provider has already served category files of this day to this key; these categories were never downloaded or opened',
                       'cohort': 'decision instants from 2026-11-16T00:00:00Z to the end of that day',
                       'also_admissible': 'politics and technology conditions of that day that experiment 1 did not admit (their quotes were never scored and no outcome was read)',
                       'list_queries': list(A1_QUERIES), 'replaces': ['data.plan', 'data.lookback_only', 'cohort.decision_start_utc', 'universe.metadata_order list queries']},
            'unchanged': 'strategies, thresholds, execution, fees, portfolios, exclusions, settlement, statistics, screens and byte cap',
            'limitation': 'one UTC day again: more categories and conditions, not more days'}


def amend(root=ROOT):
    path = root / AMENDMENT_FILE
    if path.exists():
        raise SystemExit('amendment A1 already exists')
    doc = build_amendment(root)
    doc['amendment_hash'] = sha(json.dumps(doc, sort_keys=True, default=str))
    path.write_text(yaml.safe_dump(doc, sort_keys=True, width=140, allow_unicode=True))
    registry({'stage': 'amend', 'amendment_hash': doc['amendment_hash'], 'reason': doc['trigger']['effect']})
    return {'amendment_hash': doc['amendment_hash']}


def amended(root=ROOT):
    path = root / AMENDMENT_FILE
    if not path.exists():
        return None
    doc = yaml.safe_load(path.read_text())
    if doc.get('amendment_hash') != sha(json.dumps({k: v for k, v in doc.items() if k != 'amendment_hash'}, sort_keys=True, default=str)):
        raise SystemExit('experiment 2 amendment A1 does not match its hash; refusing to run')
    if doc['change']['plan'] != {c: [SERVED_DAY] for c in A1_CATEGORIES} or doc['change']['list_queries'] != list(A1_QUERIES):
        raise SystemExit('amendment A1 differs from the code; refusing to run')
    return doc


def plan(root=ROOT) -> tuple[dict, tuple, date, tuple]:
    """Effective (plan, category order, cohort start, list queries)."""
    if amended(root):
        return {c: [SERVED_DAY] for c in A1_CATEGORIES}, A1_CATEGORIES, date.fromisoformat(SERVED_DAY), A1_QUERIES
    return PLAN, CATEGORIES, COHORT_START, LIST_QUERIES


# --- acquisition ---------------------------------------------------------------------------------------------------------
def records(root=ROOT) -> list:
    path = root / 'data/archive/vike2/records.json'
    return json.loads(path.read_text()) if path.exists() else []


def manifest_sizes() -> dict:
    doc = json.loads((ARCHIVE / 'manifest.json').read_text())
    return {(r['category'], r['date']): r['streams'][STREAM]['bytes'] for r in doc['categories'] if STREAM in r['streams']}


def download(clock=time.time):
    verify()
    wanted, order, _, _ = plan()
    sizes, held = manifest_sizes(), records()
    have = {(r['category'], r['date']) for r in held}
    first_refusal = ARCHIVE / 'refusal.json'
    final_refusal = ARCHIVE / 'refusal_final.json'
    if final_refusal.exists() or (first_refusal.exists() and not amended()):
        path = final_refusal if final_refusal.exists() else first_refusal
        return {'acquired': len(held), 'stopped': 'an earlier refusal ended acquisition: ' + json.loads(path.read_text())['reason']}
    barred = json.loads(first_refusal.read_text())['date'] if first_refusal.exists() else None
    todo = sorted(((d, c) for c, ds in wanted.items() for d in ds if (c, d) not in have), key=lambda x: (x[0], order.index(x[1])))
    total = sum(r['file_bytes'] for r in held)
    cfg, state, stopped = Config(), QuotaState(pipeline.STATE / 'quota_state.json', clock=clock), None
    for day, category in todo:
        require_admissible_for_evaluation(day, day)
        if barred is not None and day >= barred:
            raise SystemExit(f'{day} is on or after a refused date; it is never requested')
        size = sizes.get((category, day))
        if size is None:
            continue
        if total + size > BYTE_CAP:
            stopped = f'registered byte cap: {category} {day} ({size} bytes) would exceed {BYTE_CAP}'
            continue
        ok, why = state.permit(RESERVE)
        if not ok:
            stopped = why
            break
        dest = ARCHIVE / f'{STREAM}__{day}__{category}.parquet'
        try:
            with vike.accounted_client(cfg, f'multi-strategy 2: partition {category} {day}', int(size * 1.02) + 3_000_000, requests_per_second=0.8) as client:
                try:
                    url, meta = vike.request_download_url(client, STREAM, date=day, category=category)
                finally:
                    state.observe(client.last_quota, 'partition url')
                client.download_file(url, dest, max_bytes=int(meta.get('bytes', size) * 1.01) + 1_000_000)
        except (AccessRefused, BudgetExceeded) as exc:
            if isinstance(exc, AccessRefused):
                jdump(final_refusal if barred else first_refusal, {'category': category, 'date': day, 'reason': str(exc)[:200]})
            stopped = f'{type(exc).__name__} at {category} {day}: {str(exc)[:160]}'
            break
        total += dest.stat().st_size
        held.append({'category': category, 'date': day, 'file': dest.name, 'file_bytes': dest.stat().st_size, 'sha256': vike._digest_streaming(dest),
                     'rows': meta.get('rows')})
        jdump(ARCHIVE / 'records.json', held)
        print(f'  {day} {category} {dest.stat().st_size / 1e6:.1f} MB', flush=True)
    out = {'acquired': len(held), 'bytes': total, 'stopped': stopped}
    registry({'stage': 'download', **out})
    return out


def partitions() -> list:
    """(category, date, path, sha256) of every acquired file plus the lookback files of experiment 1, digest-checked."""
    out = [(r['category'], r['date'], ARCHIVE / r['file'], r['sha256']) for r in records()]
    em1 = yaml.safe_load((ROOT / 'config/preregistration_em1_economic.yaml').read_text())
    for category, day in LOOKBACK.items():          # after amendment A1 these two files are the cohort day itself
        out.append((category, day, FIRST / f'{STREAM}__{day}__{category}.parquet', em1['data']['sha256'][category]))
    for category, day, path, digest in out:
        if vike._digest_streaming(path) != digest:
            raise SystemExit(f'partition {category} {day} digest differs from its record; refusing')
    return sorted(out, key=lambda x: (x[1], x[0]))


def coverage_by_category(parts) -> dict:
    """category -> (start_s, end_s) of the contiguous run of recorded days from its first day."""
    days = {}
    for category, day, _, _ in parts:
        days.setdefault(category, set()).add(date.fromisoformat(day))
    out = {}
    for category, ds in days.items():
        first = last = min(ds)
        while last + timedelta(days=1) in ds:
            last += timedelta(days=1)
        out[category] = (ts(first), ts(last + timedelta(days=1)))
    return out


def inventory_of_conditions(parts):
    """condition -> {tokens: {token: first receipt ms}, categories}. Identifiers and timestamps only; no price is read."""
    out = {}
    for category, _, path, _ in parts:
        got = pl.scan_parquet(path).group_by('condition_id', 'token_id').agg(pl.col('local_ts').min().alias('first')).collect(engine='streaming')
        for cid, token, first in got.iter_rows():
            c = out.setdefault(cid.lower(), {'tokens': {}, 'categories': set()})
            c['categories'].add(category)
            c['tokens'][token] = min(first, c['tokens'].get(token, first))
    return out


def lookups() -> dict:
    out = {}
    for path in (FIRST / '_market_lookup.jsonl', ARCHIVE / 'market_lookup.jsonl'):
        for line in path.read_text().splitlines() if path.exists() else []:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            out.setdefault(row['condition_id'].lower(), row)
    return out


def project(row, via) -> dict:
    """Outcome-blind projection of a provider market row: the resolution-derived flags never reach disk."""
    return {k: row.get(k) for k in vike.MARKET_FIELDS} | {'via': via}


def metadata(clock=time.time, max_requests=None):
    verify()
    _, _, cohort_start, queries = plan()
    parts = partitions()
    conditions = inventory_of_conditions(parts)
    cfg, state = Config(), QuotaState(pipeline.STATE / 'quota_state.json', clock=clock)
    checkpoint, progress_path = ARCHIVE / 'market_lookup.jsonl', ARCHIVE / 'list_progress.json'
    progress = json.loads(progress_path.read_text()) if progress_path.exists() else {}
    known = lookups()
    made, stopped = 0, None

    def allowed():
        if max_requests is not None and made >= max_requests:
            return False, f'--max-requests {max_requests} reached'
        return state.permit(RESERVE + SETTLE_RESERVE)

    def save(rows):
        with checkpoint.open('a') as handle:
            for r in rows:
                handle.write(json.dumps(r, sort_keys=True) + '\n')
                known.setdefault(r['condition_id'].lower(), r)

    with vike.accounted_client(cfg, 'multi-strategy 2: market metadata (outcome-blind fields only)', 60_000_000, requests_per_second=0.8) as client:
        def get(path, params=None):
            nonlocal made
            try:
                out = client.get_json(vike.BASE + path, params)
            except Exception as exc:
                state.observe(client.last_quota, 'metadata (error)')
                raise S.Stop(f'request failed, stopping safely: {type(exc).__name__}')
            made += 1
            state.observe(client.last_quota, 'metadata')
            return out
        try:
            for query in queries:
                p = progress.get(query) or {'offset': 0, 'done': False, 'rows': 0}
                while not p['done']:
                    ok, why = allowed()
                    if not ok:
                        raise S.Stop(why)
                    rows = get('/v1/polymarket/markets', {'query': query, 'limit': '100', 'offset': str(p['offset'])})
                    save([project(r, f'list:{query}') for r in rows if r.get('condition_id') and r['condition_id'].lower() in conditions
                          and r['condition_id'].lower() not in known])
                    p['rows'] += len(rows)
                    p['offset'] += 100
                    ends = [r.get('end_date') for r in rows if r.get('end_date')]
                    # newest end first: once a page ends before the cohort nothing later in the list can have a decision window
                    p['done'] = len(rows) < 100 or p['offset'] > 10000 or bool(ends and ends[-1] / 1000. < ts(cohort_start))
                    progress[query] = p
                    jdump(progress_path, progress)
                print(f"  list {query}: {p['rows']} rows read", flush=True)
            for cid in sorted((c for c in conditions if c not in known), key=lambda c: sha(ORDER_KEY + c)):
                ok, why = allowed()
                if not ok:
                    raise S.Stop(why)
                rows = get(f'/v1/polymarket/markets/{cid}')
                save([project(rows[0], 'lookup') if rows else {'condition_id': cid, 'unknown': True, 'via': 'lookup'}])
        except S.Stop as exc:
            stopped = str(exc)
    out = {'conditions_in_partitions': len(conditions), 'with_metadata': sum(1 for c in conditions if c in known),
           'without_metadata': sum(1 for c in conditions if c not in known), 'requests_made': made, 'stopped': stopped,
           'list_queries_completed': sorted(q for q, p in progress.items() if p['done']), 'quota_last': state.state.get('last')}
    jdump(OUT / 'metadata_status.json', out)
    registry({'stage': 'metadata', **{k: v for k, v in out.items() if k != 'quota_last'}})
    return out


# --- universe ------------------------------------------------------------------------------------------------------------
def slug_family(slug) -> str:
    return 'fam:' + '-'.join(slug.split('-')[:4])


def consumed():
    """Identifiers that may not enter: studied before, admitted by experiment 1 (and their families), or read on chain."""
    prior = json.loads((FIRST / '_prior_ids.json').read_text())
    conditions = {c.lower() for c in prior['conditions']}
    pilot = ROOT / 'data/v4_em1/pilot_universe.json'
    if pilot.exists():
        for m in json.loads(pilot.read_text())['markets']:
            c = m.get('condition_id') or m.get('conditionId') or m.get('id')
            if isinstance(c, str):
                conditions.add(c.lower())
    first = json.loads((ROOT / 'reports/multi_strategy_economic/candidate_manifest.json').read_text())
    exp1 = {m['id'].lower() for m in first['markets']}
    families = {m['event_id'] for m in first['markets']}
    chain = set()
    ev = ARCHIVE / 'negrisk_collateral_evidence.json'
    if ev.exists():
        chain.add(negrisk.verify_collateral_evidence(*(lambda d: (d['redemption_log'], d['receipt']))(json.loads(ev.read_text())))['condition_id'].lower())
    return {'prior_conditions': conditions, 'prior_tokens': set(prior['tokens']), 'exp1': exp1, 'exp1_families': families, 'chain': chain}


def build_universe(conditions, known, cover, used, horizons=HORIZONS, cohort_start=COHORT_START, order=CATEGORIES + ('pop-culture', 'crypto', 'sports')):
    """Outcome-blind. Returns (markets, exclusions). Reads identifiers, timestamps and metadata only."""
    markets, excluded = [], {}

    def drop(cid, why):
        excluded.setdefault(why, []).append(cid)
    for cid in sorted(conditions):
        c = conditions[cid]
        if len(c['tokens']) != 2:
            drop(cid, 'not_two_tokens_in_archive'); continue
        if cid in used['prior_conditions'] or set(c['tokens']) & used['prior_tokens']:
            drop(cid, 'previously_studied'); continue
        if cid in used['exp1']:
            drop(cid, 'admitted_by_experiment_1'); continue
        if cid in used['chain']:
            drop(cid, 'read_by_collateral_verification'); continue
        row = known.get(cid)
        if row is None:
            drop(cid, 'no_metadata_within_request_budget'); continue
        if row.get('unknown') or not isinstance(row.get('end_date'), int) or not row.get('slug'):
            drop(cid, 'metadata_unknown_or_incomplete'); continue
        family = slug_family(row['slug'])
        if family in used['exp1_families']:
            drop(cid, 'slug_family_of_experiment_1'); continue
        tokens = [str(t) for t in row.get('token_ids') or []]
        if sorted(tokens) != sorted(c['tokens']):
            drop(cid, 'token_identity_mismatch'); continue
        structure = negrisk.structure_of(cid, tokens)
        if structure is None:
            drop(cid, 'unsupported_token_structure'); continue
        end = row['end_date'] / 1000.
        if ts(date(2026, 10, 1)) <= end < ts(date(2026, 11, 16)):
            drop(cid, 'end_inside_sealed_window'); continue
        category = min(c['categories'], key=order.index)
        span = (min(cover[k][0] for k in c['categories']), max(cover[k][1] for k in c['categories']))
        admitted = max(c['tokens'].values()) / 1000.
        due = {h: end - s for h, s in horizons.items()}
        covered = sorted(h for h, d in due.items() if max(ts(cohort_start), admitted) <= d < span[1])
        if not covered:
            drop(cid, 'no_decision_instant_inside_recorded_days'); continue
        markets.append({'id': cid, 'event_id': family, 'condition_cluster': cid, 'end': end, 'category': category, 'tokens': tokens,
                        'outcomes': ['outcome_0', 'outcome_1'], 'slug': row['slug'], 'structure': structure, 'neg_risk_flag': row.get('neg_risk'),
                        'coverage': list(span), 'covered_horizons': covered, 'metadata_via': row.get('via') or 'experiment_1_lookup',
                        'end_source': 'vike market metadata end_date, retrieved after the event'})
    return markets, excluded


def reduce_quotes(paths, markets):
    """Only the rows the engine can read: each token's first and last row, the row in force at every decision instant and at
    every decision plus latency, and every row inside every 60 second execution window. Replaying on this table is
    identical to replaying on the full archive (tested)."""
    states, windows, tokens = [], [], []
    for m in markets:
        dues = [m['end'] - HORIZONS[h] for h in m['covered_horizons']]
        for token in m['tokens']:
            tokens.append(token)
            for d in dues:
                states.append((token, int(d * 1000)))
                for lat in LATENCIES:
                    states.append((token, int((d + lat) * 1000)))
                    windows.append((token, int((d + lat) * 1000)))
    cols = ['token_id', 'condition_id', 'ts', 'local_ts', 'bid', 'ask', 'bid_size', 'ask_size']
    wanted = pl.DataFrame({'token_id': sorted(set(tokens))}, schema={'token_id': pl.Utf8})
    qs = pl.DataFrame(sorted(set(states)), schema={'token_id': pl.Utf8, 'at': pl.Int64}, orient='row').sort('at')
    ws = pl.DataFrame(sorted(set(windows)), schema={'token_id': pl.Utf8, 'lo': pl.Int64}, orient='row').sort('lo')
    first, last, state, inside = [], [], [], []
    for path in paths:
        df = pl.scan_parquet(path).select(cols).join(wanted.lazy(), on='token_id', how='semi').collect(engine='streaming')
        if not df.height:
            continue
        df = df.sort(['local_ts', 'ts'], maintain_order=True)
        first.append(df.group_by('token_id', maintain_order=True).first().select(cols))
        last.append(df.group_by('token_id', maintain_order=True).last().select(cols))
        state.append(qs.join_asof(df, left_on='at', right_on='local_ts', by='token_id', strategy='backward', check_sortedness=False)
                     .filter(pl.col('local_ts').is_not_null()).select(['at'] + cols))
        inside.append(df.join_asof(ws, left_on='local_ts', right_on='lo', by='token_id', strategy='backward', check_sortedness=False)
                      .filter(pl.col('lo').is_not_null() & (pl.col('local_ts') <= pl.col('lo') + EXEC_WINDOW_SECONDS * 1000)).select(cols))
    out = [pl.concat(first).sort(['local_ts', 'ts'], maintain_order=True).group_by('token_id', maintain_order=True).first().select(cols),
           pl.concat(last).sort(['local_ts', 'ts'], maintain_order=True).group_by('token_id', maintain_order=True).last().select(cols),
           pl.concat(state).sort(['local_ts', 'ts'], maintain_order=True).group_by(['token_id', 'at'], maintain_order=True).last().select(cols)]
    out += inside
    return pl.concat(out).unique(maintain_order=True)


def quote_table(frame, markets, digest) -> QuoteTable:
    table = QuoteTable.from_frame(frame, Source('vike l1_quotes multi-day experiment 2', digest, provider='Vike (personal research licence)'))
    for m in markets:
        for token in m['tokens']:
            if token in table.rows:
                table.rows[token]['coverage'] = (int(m['coverage'][0] * 1000), int(m['coverage'][1] * 1000))
    return table


def load_manifest() -> dict:
    return json.loads((STATE / 'candidate_manifest.json').read_text())


def load_table(manifest) -> QuoteTable:
    frame = pl.read_parquet(STATE / 'quotes_reduced.parquet')
    if vike._digest_streaming(STATE / 'quotes_reduced.parquet') != manifest['reduced_quotes_sha256']:
        raise SystemExit('the reduced quote table differs from the manifest; refusing')
    return quote_table(frame, manifest['markets'], manifest['dataset_sha256'])


def universe():
    doc = verify()
    if (STATE / 'journal_record.json').exists():
        raise SystemExit('journals are frozen; the universe is never rebuilt')
    parts = partitions()
    cover = coverage_by_category(parts)
    conditions = inventory_of_conditions(parts)
    markets, excluded = build_universe(conditions, lookups(), cover, consumed(), cohort_start=plan()[2])
    STATE.mkdir(parents=True, exist_ok=True)
    frame = reduce_quotes([p for _, _, p, _ in parts], markets)
    frame.write_parquet(STATE / 'quotes_reduced.parquet')
    dataset = sha(''.join(f'{c}:{d}:{h};' for c, d, _, h in parts))
    table = quote_table(frame, markets, dataset)
    rows = []
    for m in markets:
        for h in m['covered_horizons']:
            due = m['end'] - HORIZONS[h]
            ages = []
            for token in m['tokens']:
                i = table.state_index(token, int(due * 1000))
                ages.append(None if i is None or not table._valid(table.rows[token], i) else due - table.rows[token]['local_ts'][i] / 1000.)
            usable = all(a is not None and a <= 86400 for a in ages)
            execution = {}
            for lat in LATENCIES:
                execution[str(lat)] = all(table.first_valid_index(t, int((due + lat) * 1000), int((due + lat + EXEC_WINDOW_SECONDS) * 1000)) is not None
                                          for t in m['tokens'])
            rows.append({'market': m['id'], 'horizon': h, 'category': m['category'], 'due': due, 'usable_at_decision': usable,
                         'oldest_quote_age': None if any(a is None for a in ages) else max(ages), 'fresh_row_in_window_both_tokens': execution})
    usable = [r for r in rows if r['usable_at_decision']]

    def count(key, seq):
        out = {}
        for r in seq:
            out[r[key]] = out.get(r[key], 0) + 1
        return dict(sorted(out.items()))
    summary = {'registration_hash': doc['registration_hash'], 'amendment_hash': (amended() or {}).get('amendment_hash'), 'partitions': [{'category': c, 'date': d, 'sha256': h} for c, d, _, h in parts],
               'dataset_sha256': dataset, 'coverage_utc': {c: [datetime.fromtimestamp(x, timezone.utc).isoformat() for x in v] for c, v in sorted(cover.items())},
               'conditions_in_partitions': len(conditions), 'conditions_admitted': len(markets), 'exclusions': {k: len(v) for k, v in sorted(excluded.items())},
               'admitted_by_structure': count('structure', markets), 'admitted_by_category': count('category', markets),
               'admitted_by_metadata_route': count('metadata_via', [{'metadata_via': m['metadata_via'].split(':')[0]} for m in markets]),
               'neg_risk_flag_by_structure': count('k', [{'k': f"{m['structure']} flag={m['neg_risk_flag']}"} for m in markets]),
               'slug_families': len({m['event_id'] for m in markets}), 'decision_instants_inside_recorded_days': len(rows),
               'decision_instants_usable': len(usable), 'usable_by_horizon': count('horizon', usable), 'usable_by_category': count('category', usable),
               'markets_with_a_usable_decision': len({r['market'] for r in usable}),
               'usable_with_fresh_row_after_latency': {k: sum(1 for r in usable if r['fresh_row_in_window_both_tokens'][k]) for k in map(str, LATENCIES)},
               'note': 'identifiers, timestamps, quote validity and metadata only; no resolution status or outcome was read'}
    jdump(OUT / 'universe_summary.json', summary)
    manifest = summary | {'markets': markets, 'rows': rows, 'reduced_quotes_sha256': vike._digest_streaming(STATE / 'quotes_reduced.parquet'),
                          'reduced_rows': frame.height, 'excluded_ids': excluded}
    jdump(STATE / 'candidate_manifest.json', manifest)
    registry({'stage': 'universe', 'admitted': len(markets), 'usable_decisions': len(usable), 'dataset_sha256': dataset})
    return {k: v for k, v in summary.items() if k != 'partitions'}


# --- replay ----------------------------------------------------------------------------------------------------------------
def open_engines():
    out = {}
    for sid in runner.build_strategies(pipeline.load_frozen(), None).keys() | {'EM1'}:
        for mode in runner.MODES:
            p = STATE / runner.db_name(sid, mode)
            if p.exists():
                out[(sid, mode)] = Engine(p, None, arms=runner.arms_for(sid, mode), research_mode=True)
    return out


def verify_journals(engines) -> dict:
    rec = json.loads((STATE / 'journal_record.json').read_text())
    if len(engines) != len(rec['journals']):
        raise SystemExit('a frozen journal database is missing; refusing to read outcomes')
    for (sid, mode), eng in engines.items():
        want = rec['journals'][f'{sid}:{mode}']
        if pipeline.journal_parts(eng) != (want['decision_journal_sha256'], want['execution_journal_sha256']):
            raise SystemExit(f'{sid}:{mode} journal changed since it was frozen; refusing to read outcomes')
    return rec


def replay():
    doc = verify()
    manifest = load_manifest()
    if manifest['registration_hash'] != doc['registration_hash']:
        raise SystemExit('the manifest was built under a different registration')
    table = load_table(manifest)
    strategies = runner.build_strategies(pipeline.load_frozen(), pipeline.bundle())
    for sid, s in strategies.items():
        if sid != 'EM1' and s.config_hash != doc['inherits']['strategies'][sid]:
            raise SystemExit(f'strategy {sid} differs from its registered configuration')
    end = max(m['coverage'][1] for m in manifest['markets'])
    record = runner.run_all(manifest['markets'], table, strategies, STATE, window=(ts(plan()[2]), end))
    journals = {}
    for sid in strategies:
        for mode in runner.MODES:
            eng = Engine(STATE / runner.db_name(sid, mode), None, arms=runner.arms_for(sid, mode), research_mode=True)
            journals[f'{sid}:{mode}'] = dict(zip(('decision_journal_sha256', 'execution_journal_sha256'), pipeline.journal_parts(eng)))
            eng.close()
    frozen = {'registration_hash': doc['registration_hash'], 'dataset_sha256': manifest['dataset_sha256'],
              'candidate_manifest_sha256': vike._digest_streaming(STATE / 'candidate_manifest.json'), 'combined_journal_sha256': record['combined_journal_sha256'],
              'journals': journals, 'written_utc': datetime.now(timezone.utc).isoformat(), 'outcomes_read_before_this_record': False}
    path = STATE / 'journal_record.json'
    if path.exists():
        old = json.loads(path.read_text())
        if old['journals'] != journals:
            raise SystemExit('a frozen journal record exists and differs; refusing to overwrite')
        return {'status': 'journals already frozen and reproduced', 'combined_journal_sha256': old['combined_journal_sha256']}
    jdump(path, frozen)
    jdump(OUT / 'journal_record.json', frozen)
    registry({'stage': 'replay', 'combined_journal_sha256': record['combined_journal_sha256']})
    return {'status': 'journals frozen before any outcome', 'combined_journal_sha256': record['combined_journal_sha256']}


# --- settlement ------------------------------------------------------------------------------------------------------------
def needed(engines):
    """(held, in-cell, C5-invoked, other accepted) conditions. The first three are the registered order. The fourth was added
    after the first results: the accounting replay reuses settled cash and can therefore acquire an accepted signal that
    the frozen run could not fund; its proof is needed too. It follows the registered tiers, depends on no outcome and
    changes no decision. Held means any position, settled or not, so that a rerun reports the same sets."""
    key = lambda c: sha(pipeline.ORDER_KEY + c)
    held, cells, c5, accepted = set(), set(), set(), set()
    for (sid, mode), e in engines.items():
        held |= {r[0] for r in e.db.execute('SELECT DISTINCT market FROM positions')}
        if mode == 'first_row_in_window':
            accepted |= {r[0] for r in e.db.execute("SELECT DISTINCT market FROM decisions WHERE json_extract(payload,'$.accepted')=1")}
        if mode != 'first_row_in_window' or not sid.startswith(('CAL', 'FAV', 'C5')):
            continue
        for r in e.db.execute('SELECT payload FROM decisions WHERE arm=?', (runner.PRIMARY_ARM,)):
            d = json.loads(r[0])
            if not d.get('strategy_invoked'):
                continue
            if sid.startswith('C5'):
                c5.add(d['market'])
            elif any(a.get('note') is None for a in (d.get('strategy_decision') or {}).get('assessments', [])):
                cells.add(d['market'])
    return sorted(held, key=key), sorted(cells - held, key=key), sorted(c5 - held - cells, key=key), sorted(accepted - held - cells - c5, key=key)


def bulk_pages(get, from_ms, to_ms, wanted, cache_path):
    """Page the provider's bulk settlements (oldest first). Only rows of the conditions wanted when the scan BEGAN are
    kept, so the scan can only ever answer for those; a condition added later is looked up on its own (the pages already
    read are gone). Progress is persisted, so a stop resumes at the cursor."""
    state = json.loads(cache_path.read_text()) if cache_path.exists() else {'rows': {}, 'cursor': None, 'complete': False, 'pages': 0, 'from_ms': from_ms,
                                                                          'wanted': sorted(wanted)}
    state.setdefault('wanted', sorted(state['rows']))          # a scan saved before this field existed answers only for what it found
    wanted = set(state['wanted'])
    if state['complete'] and to_ms - state['to_ms'] >= S.RETRY_COOLDOWN * 1000 and wanted - set(state['rows']):
        state.update(complete=False, cursor=state.get('resume'))            # later resolutions: continue from the last page
    stopped = None
    while not state['complete'] and wanted - set(state['rows']):
        params = {'from_ms': str(state['from_ms']), 'to_ms': str(to_ms), 'limit': '5000'}
        if state['cursor']:
            params['cursor'] = state['cursor']
        try:
            page = get('/v1/polymarket/settlements/bulk', params)
        except S.Stop as exc:
            stopped = str(exc)
            break
        if not isinstance(page, dict) or not isinstance(page.get('settlements'), list) or 'has_more' not in page:
            stopped = 'unrecognised bulk response schema'
            break
        for row in page['settlements']:
            cid = str(row.get('condition_id', '')).lower()
            if cid in wanted:
                state['rows'][cid] = row
        state['pages'] += 1
        if page['has_more'] and page.get('next_cursor'):
            state['resume'] = state['cursor'] = page['next_cursor']
        else:
            state['complete'] = True
        state['to_ms'] = to_ms
        jdump(cache_path, state)
    return state['rows'], state['complete'], stopped, state['pages'], wanted


def answered_first(order, rows, complete, scanned, cache, tokens_of) -> list:
    """The same conditions, those that need no further request first, so that an exhausted quota on one lookup cannot
    stop the ones already answered."""
    free = {c for c in order if c in rows or (complete and c in scanned) or (cache.get(c, tokens_of[c]) or {}).get('status') == 'verified'}
    return [c for c in order if c in free] + [c for c in order if c not in free]


def settle(clock=time.time):
    verify()
    engines = open_engines()
    verify_journals(engines)                                     # nothing outcome-bearing happens before this line succeeds
    manifest = load_manifest()
    tokens_of = {m['id']: m['tokens'] for m in manifest['markets']}
    held, cells, c5, other = needed(engines)
    order = held + cells + c5 + other
    cache = S.ProofCache(STATE / 'proof_cache.jsonl')
    todo = {c for c in order if (cache.get(c, tokens_of[c]) or {}).get('status') != 'verified'}
    quota = QuotaState(pipeline.STATE / 'quota_state.json', clock=clock)
    cfg = Config()
    with vike.accounted_client(cfg, 'multi-strategy 2: bulk settlements (after the journals were frozen)', 200_000_000, requests_per_second=0.8) as client:
        def get(path, params):
            ok, why = quota.permit(RESERVE)
            if not ok:
                raise S.Stop(why)
            try:
                out = client.get_json(vike.BASE + path, params)
            except Exception as exc:
                quota.observe(client.last_quota, 'bulk settlements (error)')
                raise S.Stop(f'request failed, stopping safely: {type(exc).__name__}')
            quota.observe(client.last_quota, 'bulk settlements')
            return out
        rows, complete, stopped, pages, scanned = bulk_pages(get, int(ts(plan()[2]) * 1000), int(clock() * 1000), todo, STATE / 'bulk_settlements.json')

    from appl.ingestion.rpc import RpcClient
    rpc = RpcClient(requests_per_second=5, max_download_bytes=400_000_000)
    from appl.ingestion.storage import DownloadLedger
    book = DownloadLedger(cfg.path('data', 'download_ledger.json'))
    ident = book.reserve('multi-strategy 2: settlement proofs (chain reads)', 150_000_000, cfg.budgets.max_download_gb, daily_cap_bytes=5_000_000_000)
    single = vike.accounted_client(cfg, 'multi-strategy 2: single settlement lookups (after the journals were frozen)', 5_000_000, requests_per_second=0.8)
    try:
        latest = int(rpc.call('eth_blockNumber'), 16)
        rpc.max_download_bytes = 150_000_000
        with single as one:
            def provider(path):
                cid = path.rsplit('/', 1)[1].lower()
                if cid in rows:
                    return [rows[cid]]
                if complete and cid in scanned:
                    return []
                ok, why = quota.permit(RESERVE)
                if not ok:
                    raise S.Stop(why)
                try:
                    out = one.get_json(vike.BASE + path)
                except Exception as exc:
                    quota.observe(one.last_quota, 'single settlement (error)')
                    raise S.Stop(f'request failed, stopping safely: {type(exc).__name__}')
                quota.observe(one.last_quota, 'single settlement')
                return out
            ready = answered_first(order, rows, complete, scanned, cache, tokens_of)
            report = S.settle_conditions(ready, tokens_of, cache, list(engines.values()), vike_get=provider, rpc=rpc, latest_block=latest,
                                         permit=lambda r: (True, ''), retry_pending=True,
                                         stored_hints={c: [r] for c, r in rows.items()})
    finally:
        book.finalize_reservation(ident, rpc.bytes_downloaded)
        rpc.close()
    for e in engines.values():
        e.close()
    reasons = {}
    for r in report['pending'].values():
        reasons[r] = reasons.get(r, 0) + 1
    out = {'conditions_with_positions': len(held), 'in_cell_without_position': len(cells), 'c5_invoked_only': len(c5), 'needed': len(order),
           'other_accepted_signals_only': len(other),
           'not_yet_looked_up': sum(1 for c in order if (cache.get(c, tokens_of[c]) is None)), 'held_not_yet_looked_up': sum(1 for c in held if cache.get(c, tokens_of[c]) is None),
           'verified': report['verified'], 'pending': len(report['pending']), 'pending_reasons': reasons,
           'held_pending': sum(1 for c in held if c in report['pending']), 'positions_settled_this_run': report['applied'], 'rejected': report['rejected'],
           'bulk_pages': pages, 'bulk_complete': complete, 'stopped': report['stopped'] or stopped, 'rpc_requests': rpc.requests_made,
           'end_date_stability': end_date_stability(manifest, cache, tokens_of, order)}
    jdump(OUT / 'settlement_status.json', out)
    registry({'stage': 'settle', 'verified': out['verified'], 'pending': out['pending'], 'stopped': out['stopped']})
    return out


def end_date_stability(manifest, cache, tokens_of, order) -> dict:
    """Resolution time minus the scheduled end used to place decisions. A resolution BEFORE the scheduled end means the
    market was already decided in the world when a late-horizon decision was taken; it does not prove the end was rewritten."""
    end = {m['id']: m['end'] for m in manifest['markets']}
    lags = []
    for c in order:
        rec = cache.get(c, tokens_of[c])
        if rec and rec.get('status') == 'verified':
            lags.append(rec['resolved_at'] - end[c])
    if not lags:
        return {'n': 0}
    lags.sort()
    return {'n': len(lags), 'resolved_before_scheduled_end': sum(1 for x in lags if x < 0), 'median_hours_after_end': lags[len(lags) // 2] / 3600.,
            'min_hours': lags[0] / 3600., 'max_hours': lags[-1] / 3600.}


# --- accounting and comparison ----------------------------------------------------------------------------------------------
SLIM = ('positions', 'series', 'by_event_end', 'event_pnl')


def ledger_rows(ledgers) -> list:
    """Reference and TARGET50 portfolios on the historical-recycling basis, for the dashboard."""
    out = []
    for sid, arms in sorted(ledgers.items()):
        for arm in (runner.REFERENCE_ARM, runner.TARGET_ARM):
            m = arms.get(arm)
            if m:
                out.append({'strategy': sid, 'group': m['policy'], 'acquisitions': m['acquisitions'], 'settled': m['settled_positions'], 'pending': m['pending_positions'],
                            'cash': m['available_cash'], 'committed': m['committed_acquisition_cost'], 'cost': m['total_acquisition_cost'], 'fees': m['fees_assumed'],
                            'realized': m['net_realized_pnl'], 'return_initial': m['return_on_initial_capital'], 'win_rate': m['win_rate'],
                            'breakeven': m['breakeven_win_frequency'], 'status': m['economic_results']})
    return out


def results(now=None):
    """Accounting replay (historical recycling), frozen-basis comparison, statistics and the dashboard payload."""
    doc = verify()
    now = now or time.time()
    engines = open_engines()
    rec = verify_journals(engines)
    manifest = load_manifest()
    table = load_table(manifest)
    markets = manifest['markets']
    tokens_of = {m['id']: m['tokens'] for m in markets}
    cache = S.ProofCache(STATE / 'proof_cache.jsonl')
    ledgers = {}
    for (sid, mode), eng in sorted(engines.items()):
        if mode != 'first_row_in_window':
            continue
        arms = [r[0] for r in eng.db.execute('SELECT arm FROM cash ORDER BY arm')]
        led, meta = ledger.build_ledger(STATE / runner.db_name(sid, mode), STATE / 'ledger' / ledger.ledger_name(sid, mode), markets, table,
                                        tuple(arms), cache, tokens_of, initial_capital=eng.initial_capital)
        if meta['decisions_sha256'] != pipeline.journal_parts(eng)[0]:
            raise SystemExit(f'{sid}: the ledger decisions differ from the frozen journal; refusing')
        ledgers[sid] = {}
        for arm in arms:
            m = ledger.ledger_metrics(led, arm, now, policy_label=inventory.group_of(arm, mode))
            if not (abs(m['cost_basis_equity'] - (m['initial_capital'] + (m['net_realized_pnl'] or 0.))) < 1e-6 and m['available_cash'] >= -1e-9):
                raise SystemExit(f'{sid} {arm}: accounting identity broken')
            ledgers[sid][arm] = {k: v for k, v in m.items() if k not in SLIM}
        led.close()
    mj = json.loads((STATE / 'multi_journal.json').read_text())
    counts = {(sid, mode): v['counts'] for sid, d in mj['strategies'].items() for mode, v in d['modes'].items()}
    strategies = runner.build_strategies(pipeline.load_frozen(), pipeline.bundle())
    res = compare.compare_all(engines, cache, markets, counts, now, {sid: s.describe() for sid, s in strategies.items()})
    for e in engines.values():
        e.close()
    cover = {m['id']: m['coverage'][1] for m in markets}
    inv = inventory.build(STATE, markets, cover.get)
    one_day = bool(amended())
    head = {'registration_hash': doc['registration_hash'], 'combined_journal_sha256': rec['combined_journal_sha256'],
            'label': 'RETROSPECTIVE recorded top-of-book comparison on one UTC day (amendment A1). Hypothetical paper simulation.' if one_day else doc['evidence_label'], 'as_of_utc': datetime.fromtimestamp(now, timezone.utc).isoformat()}
    jdump(OUT / 'portfolio_ledgers.json', head | {'portfolios': ledgers})
    jdump(OUT / 'portfolio_comparison.json', head | {'portfolio_comparison': res['portfolio_comparison']})
    jdump(OUT / 'execution_funnel.json', head | {'strategy_execution_comparison': res['strategy_execution_comparison']})
    jdump(OUT / 'statistical_evaluation.json', head | {'statistical_evaluation': res['statistical_evaluation']})
    jdump(OUT / 'inventory_summary.json', head | {k: v for k, v in inv.items() if k != 'positions'})
    jdump(STATE / 'dashboard_experiment.json', {'id': ID, 'label': 'Expanded experiment (separately registered; 16 November, markets the original never admitted)' if one_day else 'Expanded experiment',
                                                'warning': ('Retrospective screen on ONE day of decisions, mostly sports, crypto and weather. Not confirmation and not an income estimate. '
                                                            'Pending positions are never counted as zero.'),
                                                'inventory': inv, 'ledger': ledger_rows(ledgers)})
    registry({'stage': 'results', 'combined_journal_sha256': rec['combined_journal_sha256'],
              'totals': {k: {x: v[x] for x in ('acquisitions', 'settled', 'pending', 'realized_pnl_sum_over_portfolios')} for k, v in inv['totals'].items()},
              'primary': res['statistical_evaluation']['primary_H_EM1_NET']})
    return {k: v for k, v in inv.items() if k not in ('positions', 'portfolios')}
