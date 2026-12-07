"""Audit of VIKE-REST-PILOT-1: protected-holdout admissibility, tape gap semantics and a stage-by-stage coverage funnel.

Local files only: no request, no outcome read. Writes reports/vike_rest/{audit.json,audit.md} (aggregates only, the repository is public)
and the identity-level quarantine register data/protected/vike_pilot_quarantine.json (never committed). The pilot's own records and
report are left as they were; where this audit disagrees with them, this audit is the later statement.
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import vike_rest_pilot as V  # noqa: E402
from appl.em1_paper.engine import HORIZONS  # noqa: E402
from appl.multi_strategy import holdout_identity as H  # noqa: E402
from appl.multi_strategy.holdout_guard import overlaps_protected  # noqa: E402
from appl.prospective import vike_tape as T  # noqa: E402

OUT = ROOT / 'reports/vike_rest'
QUARANTINE = ROOT / 'data/protected/vike_pilot_quarantine.json'
PRIMARY = ('politics', 'geopolitics', 'tech', 'economy')
QUOTE = ('book', 'price_change')


def local(name):
    return json.loads((V.STATE / f'{name}.json').read_text())


def ms(text):
    return int(dt.datetime.fromisoformat(text + '+00:00').timestamp() * 1000)


def day(value_ms):
    return dt.datetime.fromtimestamp(value_ms / 1000, dt.timezone.utc).date()


def responses():
    out = {}
    for path in sorted((V.STATE / 'responses').glob('*.json')):
        x = json.loads(path.read_text())
        x['file'] = path
        out[x['meta']['label']] = x
    return out


def stamps(resp):
    """Every observation time carried by one response, in epoch ms. Market listings hold no observation."""
    route, body = resp['meta']['route'], resp['body']
    if route == 'events':
        return [int(e[k]) for e in body['events'] for k in ('ts', 'local_ts')]
    if route == 'orderbook':
        return [int(e['as_of_ts']) for e in body]
    if route == 'market_stats':
        return [int(e[k]) for e in body for k in ('first_ms', 'last_ms') if e.get(k)]
    return []


def holdout(r):
    inside, register = collections.defaultdict(lambda: {'responses': 0, 'records_with_time_in_window': 0, 'dates': set()}), []
    for label, resp in r.items():
        route, body = resp['meta']['route'], resp['body']
        hit = [t for t in stamps(resp) if overlaps_protected(day(t), day(t))]
        if not hit:
            continue
        rows = body['events'] if route == 'events' else body
        keys = {'events': ('ts', 'local_ts'), 'orderbook': ('as_of_ts',), 'market_stats': ('first_ms', 'last_ms')}[route]
        n = sum(any(e.get(k) and overlaps_protected(day(int(e[k])), day(int(e[k]))) for k in keys) for e in rows)
        group = inside[route]
        group['responses'] += 1
        group['records_with_time_in_window'] += n
        group['dates'] |= {day(t).isoformat() for t in hit}
        tokens = sorted({e['token_id'] for e in rows}) if route == 'events' else [resp['meta']['params'].get('token_id')]
        register.append({'label': label, 'file': resp['file'].name, 'sha256': hashlib.sha256(resp['file'].read_bytes()).hexdigest(),
                         'records': n, 'dates': sorted({day(t).isoformat() for t in hit}), 'tokens_param_or_returned': tokens})

    registry = H.ProtectedRegistry.from_json(json.loads((ROOT / 'data/protected/identity_registry.json').read_text()))
    markets = {}
    for name in ('hundred', 'picked', 'near'):
        for m in local(name):
            end = m['end'] if 'end' in m else m['end_date'] / 1000
            markets[m['condition_id']] = (m.get('tokens') or m['token_ids'], m['slug'], end)
    pm = local('parquet_market')
    markets[pm['condition_id']] = (pm['tokens'], pm['slug'], pm['end'])
    refused = collections.Counter()
    for cid, (tokens, slug, end) in markets.items():
        ok, why = H.classify(registry, condition_id=cid, token_ids=tokens, slug=slug, scheduled_end=end)
        refused.update(why)
    return ({k: v | {'dates': sorted(v['dates'])} for k, v in inside.items()},
            {'markets_checked': len(markets), 'refused_by_reason': dict(refused), 'earliest_scheduled_end': day(1000 * min(e for _, _, e in markets.values())).isoformat(),
             'event_identity_checked': False}, register)


def tape_semantics(r):
    seq, status, follow = collections.Counter(), collections.Counter(), collections.Counter()
    for label, resp in r.items():
        if resp['meta']['route'] != 'events' or label == 'geo_6h_p2':
            continue
        rows = resp['body']['events'] + (r['geo_6h_p2']['body']['events'] if label == 'geo_6h_p1' else [])
        by = collections.defaultdict(list)
        for e in sorted(rows, key=lambda e: (int(e['local_ts']), int(e['seq']), e['token_id'])):
            by[e['token_id']].append(e)
        for token_rows in by.values():
            previous, gap = None, False
            for i, e in enumerate(token_rows):
                if e['event_type'] == 'status':
                    status[e['status']] += 1
                    gap = gap or e['status'] == 'gap_start'
                    if e['status'] == 'live_resume':
                        follow[token_rows[i + 1]['event_type'] if i + 1 < len(token_rows) else 'nothing'] += 1
                elif e['event_type'] in QUOTE:
                    if previous is not None:
                        step = 'plus_one' if int(e['seq']) - previous == 1 else 'other'
                        seq[('across_marked_gap_' if gap else 'no_marker_') + step] += 1
                    previous, gap = int(e['seq']), False
    return {'sequence_steps': dict(seq), 'status_rows': dict(status), 'row_after_live_resume': dict(follow)}


def probe(events, markets, t_ms, exec_rows=None):
    """Funnel at ONE probe instant, under the engine's own reading of the adapter's rows (both tokens needed, 60 s maximum age)."""
    tokens = {tok: cid for cid, pair in markets.items() for tok in pair}
    events = [e for e in events if e['token_id'] in tokens]
    lo, hi = t_ms - 600_000, t_ms + 60_000
    table, _ = T.quote_table(events, tokens, lo, hi, 'audit')
    last_row = {}
    for e in events:
        if e['event_type'] in QUOTE and int(e['local_ts']) <= t_ms:
            last_row[e['token_id']] = max(int(e['local_ts']), last_row.get(e['token_id'], 0))
    snapshot = {e['token_id'] for e in events if e['event_type'] == 'book'}
    state = {}
    for tok in tokens:
        i = table.state_index(tok, t_ms)
        if tok not in last_row:
            state[tok] = 'no_row_silence_unclassifiable'
        elif tok not in snapshot:
            state[tok] = 'rows_but_no_snapshot_unverified'
        elif i is None or not table._valid(table.rows[tok], i):
            state[tok] = 'marked_gap_or_one_sided'
        elif t_ms - table.rows[tok]['local_ts'][i] <= 60_000:
            state[tok] = 'verified_two_sided_within_60s'
        elif t_ms - last_row[tok] <= 60_000:
            state[tok] = 'verified_top_unchanged_recorder_alive_but_older_than_60s_rule'
        else:
            state[tok] = 'verified_state_but_silent_over_60s'
    two_sided = [c for c, p in markets.items() if all(state[t].startswith('verified') for t in p)]
    eligible = [c for c, p in markets.items() if all(state[t] == 'verified_two_sided_within_60s' for t in p)]
    out = {'tokens_requested': len(tokens), 'tokens_recorded': len({e['token_id'] for e in events if e['event_type'] in QUOTE}),
           'markets_requested': len(markets), 'markets_two_sided_verified': len(two_sided), 'markets_eligible_at_probe': len(eligible),
           'token_state_at_probe': dict(collections.Counter(state.values()))}
    if exec_rows is None:
        out['markets_execution_row_upper_bound'] = None
    else:
        later = {e['token_id'] for e in exec_rows if e['event_type'] in QUOTE}
        out['markets_execution_row_upper_bound'] = sum(bool(set(markets[c]) & later) for c in eligible)
    return out


def projection(samples):
    forecast = json.loads((ROOT / 'reports/data_access_resolution/access_estimates.json').read_text())['prospective_recording']
    by = json.loads((ROOT / 'reports/domain_specific_research/existing_results_by_category.json').read_text())['strategies']
    total = lambda s, key: sum(by[s]['S1-P0-T600']['frozen']['by_category'][c][key] for c in PRIMARY)
    out = {'scheduled_decisions_per_30_days': 30 * forecast['decision_instants_per_day_forecast']}
    shares = sorted(s['markets_eligible_at_probe'] / s['markets_requested'] for s in samples)
    out['eligible_share_range'] = [shares[0], shares[-1]]
    out['eligible_decision_windows_per_30_days'] = [x * out['scheduled_decisions_per_30_days'] for x in out['eligible_share_range']]
    for sid in ('EM1', 'CAL60-30D'):
        usable, invoked, accepted, bought = (total(sid, k) for k in ('usable_decision_instants', 'model_invocations', 'accepted_signals', 'acquisitions'))
        row = {'experiment_2_primary_domains': {'usable_decisions': usable, 'model_evaluations': invoked, 'accepted': accepted, 'acquisitions': bought}}
        if invoked == 0:
            row['status'] = 'UNAVAILABLE: no primary-domain evaluation exists to estimate from'
        else:
            evaluable = [x * invoked / usable for x in out['eligible_decision_windows_per_30_days']]
            ceiling = 3 / invoked if accepted == 0 else None       # rule of three: approximate 95% upper bound for a count of zero
            row |= {'model_evaluable_per_30_days': evaluable, 'accepted_point_estimate_per_30_days': [x * accepted / invoked for x in evaluable],
                    'accepted_upper_95_per_30_days': None if ceiling is None else [x * ceiling for x in evaluable]}
        out[sid] = row
    return out


def build():
    r = responses()
    inside, identity, register = holdout(r)
    hundred = {m['condition_id']: m['tokens'] for m in local('hundred')}
    near = {m['condition_id']: m['token_ids'] for m in local('near')}
    t1 = ms('2026-12-04T12:00:00')
    t2 = int(r['near_10min_to_noon']['meta']['params']['from_ms']) + 600_000
    long_events = r['batch100_10min_before']['body']['events'] + r['batch100_2026-12-04_0']['body']['events']
    samples = {'long_horizon_markets_2026-12-04T12:00Z': probe(long_events, hundred, t1, r['batch100_2026-12-04_600']['body']['events']),
               'year_end_markets_2026-12-07T12:00Z': probe(r['near_10min_to_noon']['body']['events'], near, t2)}
    ends = [m['end'] for m in local('hundred')]
    scheduled = sum(t1 - 600_000 <= 1000 * (end - s) <= t1 + 660_000 for end in ends for s in HORIZONS.values())
    admissible = {k: x for k, x in r.items() if k.startswith('batch100_') and not any(overlaps_protected(day(t), day(t)) for t in stamps(x))}
    heard = {e['token_id'] for x in admissible.values() for e in x['body']['events'] if e['event_type'] in QUOTE}
    data = {'id': 'VIKE-REST-PILOT-1-AUDIT', 'attribution': '© Vike (vike.io)',
            'holdout': {'window': ['2026-10-01', '2026-11-15'], 'in_window_by_route': inside, 'identity_checks': identity,
                        'quarantined_responses': len(register)},
            'tape_semantics': tape_semantics(r), 'probes': samples, 'registered_decision_instants_inside_the_probe': scheduled,
            'admissible_only': {'hundred_token_windows': len(admissible), 'markets_with_no_row_in_any': sum(not set(p) & heard for p in hundred.values()),
                                'markets': len(hundred)},
            'projection': projection(list(samples.values()))}
    return data, register


def rng(pair):
    if pair is None:
        return 'UNAVAILABLE'
    return f'{pair[0]:,.0f}' if pair[0] == pair[1] else f'{pair[0]:,.0f} to {pair[1]:,.0f}'


def render(d):
    h, s, p = d['holdout'], d['tape_semantics'], d['projection']
    a, b = d['probes'].values()
    routes = '\n'.join(f"| `/{k}` | {v['responses']} | {v['records_with_time_in_window']} | {', '.join(v['dates'])} |" for k, v in sorted(h['in_window_by_route'].items()))
    stage = lambda label, key: f"| {label} | {a[key] if a[key] is not None else 'not measured'} | {b[key] if b[key] is not None else 'not measured'} |"
    states = '\n'.join(f"| {k.replace('_', ' ')} | {a['token_state_at_probe'].get(k, 0)} | {b['token_state_at_probe'].get(k, 0)} |"
                       for k in sorted(set(a['token_state_at_probe']) | set(b['token_state_at_probe'])))
    em1, cal = p['EM1'], p['CAL60-30D']
    ex = em1['experiment_2_primary_domains']
    q = s['sequence_steps']
    pilot_share = json.loads((OUT / 'results.json').read_text())['estimate']['usable_share_strict_rules']
    return f"""# Audit of the Vike REST pilot (VIKE-REST-PILOT-1)

Generated by `scripts/vike_rest_audit.py` from cached files. No request, no outcome read. Data © Vike (vike.io).
The pilot is a **limited feasibility result**. It does not show that coverage is sufficient for research. Where this file and `report.md`
differ, this file is later.

## 1. Protected holdout ({h['window'][0]} to {h['window'][1]})

The pilot read records dated inside the window, on more days than 8 November:

| Route | Responses | Records dated inside | Dates |
|---|---:|---:|---|
{routes}

* Market identity: {h['identity_checks']['markets_checked']} pilot markets checked against protected condition, token, slug family, recurring series and
  end date: {sum(h['identity_checks']['refused_by_reason'].values())} refusals (earliest end {h['identity_checks']['earliest_scheduled_end']}). **Event identity was not checked**: Vike has no event id.
* The registered rule refuses any in-window observation for outcome access, whatever the market. **All {h['quarantined_responses']} responses above are
  quarantined**: identity-level register in `data/protected/` (local), never usable for an outcome evaluation, a model fit or a threshold.
* Enforced: `vike_tape.quote_table` now refuses in-window times, so these rows cannot reach the paper engine.
* Consequence for the pilot's claims: "history 29 days back" rests only on quarantined rows. It stands as an engineering observation.
  Without them, history is shown back to 16 November, and {d['admissible_only']['markets_with_no_row_in_any']} of {d['admissible_only']['markets']} markets had no row in any of the {d['admissible_only']['hundred_token_windows']} remaining windows.
* Eligibility is not established for any pilot market-instant. They were read before any registration and are never fresh evidence.

## 2. Unchanged book or recording gap

ASSUMPTION: these meanings are read from the cached rows. The provider's written definition of `seq` and `status` is not held locally
and was not fetched.

* `seq` rose by exactly one on {q.get('no_marker_plus_one', 0):,} of {q.get('no_marker_plus_one', 0) + q.get('no_marker_other', 0):,} book rows with no marker, and also on {q.get('across_marked_gap_plus_one', 0)} of {q.get('across_marked_gap_plus_one', 0) + q.get('across_marked_gap_other', 0)} rows **across a marked gap**.
  So `seq` shows that no stored row is missing from an answer. It cannot show that the recorder missed nothing.
* `status`: {s['status_rows'].get('gap_start', 0)} `gap_start`, {s['status_rows'].get('live_resume', 0)} `live_resume`; a full snapshot followed `live_resume` in {s['row_after_live_resume'].get('book', 0)} of {sum(s['row_after_live_resume'].values())} cases.

| Case | Treatment |
|---|---|
| Snapshot in the same contiguous fetch, no `gap_start` since, row within 60 s | state known |
| `gap_start` since the last snapshot | nothing carried until the next snapshot |
| Rows but no snapshot in the fetch | unverified, nothing used |
| No row at all | **cannot be told apart** from a stopped recorder: treated as not recorded |
| Interval between two separate fetches | unverified, nothing carried across |

The only carry is the existing rule that a quote may be up to 60 s old.

## 3. Coverage funnel

Two single probe instants. Neither is a registered decision instant (registered instants inside the first probe: {d['registered_decision_instants_inside_the_probe']}).

| Stage (measured) | {a['markets_requested']} long-horizon markets | {b['markets_requested']} year-end markets |
|---|---:|---:|
{stage('Tokens requested', 'tokens_requested')}
{stage('Tokens recorded', 'tokens_recorded')}
{stage('Markets two-sided on both tokens, verified', 'markets_two_sided_verified')}
{stage('Markets eligible (both tokens, quote at most 60 s old)', 'markets_eligible_at_probe')}
{stage('Of those, a row 600 to 660 s later (upper bound)', 'markets_execution_row_upper_bound')}

The pilot's "{pilot_share:.0%} usable" counted any row on one token without rebuilding the book. The engine needs both tokens, so it overstated.
Verified execution was not measured: the pilot fetched the execution minute separately, with no snapshot to anchor it.

Token state at the probe:

| State | Long-horizon | Year-end |
|---|---:|---:|
{states}

| Stage (PROJECTION per 30 days, primary domains) | EM1 | CAL60-30D |
|---|---:|---:|
| Scheduled decisions (one-day forecast) | {p['scheduled_decisions_per_30_days']:,.0f} | not split out |
| Eligible decision windows | {rng(p['eligible_decision_windows_per_30_days'])} | not split out |
| Model-evaluable decisions | {rng(em1.get('model_evaluable_per_30_days'))} | UNAVAILABLE |
| Accepted signals, point estimate | {rng(em1.get('accepted_point_estimate_per_30_days'))} | UNAVAILABLE |
| Accepted signals, approximate 95% upper bound | {rng(em1.get('accepted_upper_95_per_30_days'))} | UNAVAILABLE |
| Executable acquisitions | at most the accepted signals; no rate measured | UNAVAILABLE |
| Resolved independent event groups | at most the acquisitions; no rate measured | UNAVAILABLE |

**The main finding.** In experiment 2, EM1 evaluated {ex['model_evaluations']} primary-domain decisions and accepted {ex['accepted']}. CAL60-30D evaluated
{cal['experiment_2_primary_domains']['model_evaluations']}. There is no evidence yet that either primary hypothesis would produce a position in the primary domains.
A usable observation is not a signal, a signal is not an acquisition, and an acquisition is not a settled position.
The upper bound treats decisions as independent, which they are not, and rests on one day of another source.
"""


if __name__ == '__main__':
    data, register = build()
    QUARANTINE.parent.mkdir(parents=True, exist_ok=True)
    QUARANTINE.write_text(json.dumps({'rule': 'observation dated inside the protected window: never used for outcome evaluation, fitting or thresholds',
                                      'responses': register}, indent=1) + '\n')
    (OUT / 'audit.json').write_text(json.dumps(data, indent=1, sort_keys=True) + '\n')
    (OUT / 'audit.md').write_text(render(data))
    digest = hashlib.sha256((OUT / 'audit.json').read_bytes()).hexdigest()
    path = ROOT / 'experiments/results/registry.jsonl'
    if digest not in path.read_text():
        with path.open('a') as handle:
            handle.write(json.dumps({'run': 'vike_rest_pilot_1_audit', 'stage': 'audit', 'utc': dt.datetime.now(dt.timezone.utc).isoformat(),
                                     'provider_requests': 0, 'new_data_acquired': False, 'outcomes_read': False, 'strategies_run': False,
                                     'results_sha256': digest}, sort_keys=True) + '\n')
    print(json.dumps(data, indent=1, sort_keys=True))
