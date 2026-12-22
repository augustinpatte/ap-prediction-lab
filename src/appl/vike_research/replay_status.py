"""The local status report of the daily replay: accounts, progress counts, concentration. No test and no interval here."""
from __future__ import annotations

import collections
import json

from . import economics, outcome, replay, replay_eval, storage, store

REGIONS = {'North America': ('nyc', 'chicago', 'miami', 'austin', 'denver', 'seattle', 'san-francisco', 'dallas', 'atlanta', 'toronto',
                             'houston', 'los-angeles'),
           'South America': ('buenos-aires', 'sao-paulo'),
           'Europe': ('amsterdam', 'milan', 'munich', 'paris', 'london', 'madrid', 'warsaw'),
           'Middle East': ('ankara', 'tel-aviv'),
           'East and Southeast Asia': ('seoul', 'shanghai', 'tokyo', 'beijing', 'singapore'),
           'South Asia': ('lucknow',),
           'Oceania': ('wellington',)}
REGION_OF = {city: region for region, cities in REGIONS.items() for city in cities}


def shares(positions: list, key) -> dict:
    """Largest share of cost held by one value of `key`, and how many values there are."""
    total = sum(p['cost'] for p in positions)
    by: dict = collections.defaultdict(float)
    for p in positions:
        by[key(p)] += p['cost']
    if not total:
        return {'groups': 0}
    top = max(by, key=lambda k: by[k])
    return {'groups': len(by), 'largest': str(top), 'largest_share': round(by[top] / total, 3)}


def account(positions: list) -> dict:
    done = [p for p in positions if p['payoff'] is not None]
    return {'positions': len(positions), 'settled_verified': len(done), 'pending': len(positions) - len(done),
            'net_settled_usd': round(sum(p['shares'] * p['payoff'] - p['cost'] for p in done), 2),
            'cost_settled_usd': round(sum(p['cost'] for p in done), 2),
            'committed_pending_usd': round(sum(p['cost'] for p in positions if p['payoff'] is None), 2),
            'equity_usd': round(economics.CAPITAL + sum(p['shares'] * p['payoff'] - p['cost'] for p in done), 2)}


def regimes(records: list, books: dict) -> dict:
    """Coverage and account counts before and after the A18 parser, side by side. Descriptive only."""
    recs = replay_eval.split(records, lambda r: r['instant'])
    parts = {k: replay_eval.split(v, lambda p: p['t']) for k, v in books.items()}
    return {'boundary': replay.regime_boundary(),
            'coverage': {name: replay_eval.coverage(recs[name]) for name in recs},
            'accounts': {k: {name: replay_eval.money(v[name]) for name in v} for k, v in parts.items()}}


def summary(now: float) -> dict:
    records = store.journals(replay.DIR)
    proof = replay.proofs()
    books = {k: [replay.settled(p, proof) for p in v] for k, v in replay.accounts(records).items()}
    primary = books[replay_eval.PRIMARY]
    concentration = {}
    for key, positions in books.items():
        if key.startswith('weather|') and positions:
            concentration[key] = {'by_date': shares(positions, lambda p: p['obs_date']),
                                  'by_city': shares(positions, lambda p: p['city']),
                                  'by_region': shares(positions, lambda p: REGION_OF.get(p['city'], 'unknown'))}
    pending_next = replay.snapshot_path(replay.next_instant(now))
    snap = json.loads(pending_next.read_text()) if pending_next.exists() else None
    return {'campaign': {'instants_processed': len(records), 'of': replay.CAMPAIGN_INSTANTS,
                         'verdicts': dict(collections.Counter(r['verdict'] for r in records))},
            'accounts': {k: account(v) for k, v in books.items()},
            'progress': {'R_W': {'positions': len(primary), 'needed': replay_eval.R_W_POSITIONS,
                                 'decision_dates': len({p['t'] for p in primary}), 'dates_needed': replay_eval.R_W_DATES,
                                 'settled': sum(p['payoff'] is not None for p in primary)},
                         'R_C': {'event_groups': len({r['event_id'] for r in replay_eval.culture_rows(records)}),
                                 'needed': replay_eval.R_C_EVENTS}},
            'verdicts': replay_eval.verdicts(),
            'concentration': concentration,
            'coverage': replay_eval.coverage(records),
            'regimes': regimes(records, books),
            'settlement_deadline': str(replay.day_of(replay_eval.settlement_deadline())),
            'forecast_failures_last_instant': next((r.get('forecast_failures') for r in reversed(records) if r['verdict'] == 'replay'), None),
            'next_snapshot': None if snap is None else {'instant': str(replay.day_of(snap['instant'])), 'markets': len(snap['rows']),
                                                        'excluded': snap['excluded'], 'weather_series': snap.get('weather_series'),
                                                        'incomplete': snap.get('incomplete'),
                                                        'rejected_brackets': snap.get('rejected_brackets'),
                                                        'discovery': discovery_summary(snap.get('discovery'))},
            'storage': storage.snapshot(state=replay.STATE),
            'blocks': [name for name, path in (('Vike refused: no more requests', replay.STATE / 'refused.json'),
                                               ('weather data refused: W1 off', replay.weather_latch()),
                                               ('Polygon endpoint refused: no settlement', replay.DIR / 'rpc_refused.json'))
                       if path.exists()]}


def discovery_summary(found: dict | None) -> dict | None:
    """What the listing reading of a snapshot spent and which queries could not be shown complete (amendment A17)."""
    if not found:
        return None
    return {study: {'queries': len(log), 'requests': sum(x['requests'] for x in log.values()),
                    'incomplete': {q: x['faults'] or [x['stopped']] for q, x in log.items() if not x['complete']}}
            for study, log in found.items()}


def label(account_key: str) -> str:
    return account_key.replace('|', ', ')              # a bar would split the table cell


def render(s: dict, run: dict) -> str:
    lines = ['# Daily replay status', '', 'Delayed replay of recorded quotes. Paper only: no order exists. Interim money figures are not a test.',
             'Dollar figures are conditional on assumed fee rates (1% category rate, not verified per market).',
             '', f"Instants processed: {s['campaign']['instants_processed']} of {s['campaign']['of']} {s['campaign']['verdicts']}"]
    if s['blocks']:
        lines += ['', '**BLOCKED:** ' + '; '.join(s['blocks'])]
    if run:
        status, problems, notes = outcome.classify(run, s['blocks'])
        lines += ['', f'This run ({outcome.utc()}): **{status}**'] + [f'* needs attention: {p}' for p in problems]
        lines += [f'* note: {n}' for n in notes]
    for key in ('errors', 'stopped'):
        if run.get(key):
            lines += ['', f'**{key} in this run:** {run[key]}']
    r_w, r_c = s['progress']['R_W'], s['progress']['R_C']
    lines += ['', '## Progress to the registered tests', '',
              f"* R_W: {r_w['positions']} of {r_w['needed']} positions, {r_w['decision_dates']} of {r_w['dates_needed']} dates "
              f"({r_w['settled']} settled). {s['verdicts']['R_W']['status']}.",
              f"* R_C: {r_c['event_groups']} of {r_c['needed']} culture event groups. {s['verdicts']['R_C']['status']}.",
              '', '## Paper accounts (each started at 1000 USD)', '', '| Account | Positions | Settled | Pending | Net settled | Locked | Equity |',
              '|---|---:|---:|---:|---:|---:|---:|']
    lines += [f"| {label(k)} | {a['positions']} | {a['settled_verified']} | {a['pending']} | {a['net_settled_usd']:.2f} | "
              f"{a['committed_pending_usd']:.2f} | {a['equity_usd']:.2f} |" for k, a in s['accounts'].items()]
    c = s['coverage']
    if c['instants_replayed']:
        lines += ['', '## Quote coverage over the replayed instants', '',
                  f"* Markets listed {c['universe']}, scored {c['scored']}.",
                  f"* Decision quote: first outcome {c['decision_quote_first']}, second {c['decision_quote_second']}. Execution book: "
                  f"{c['execution_first']} and {c['execution_second']}.",
                  f"* Window not completely read: {c['without_complete_window_first']} first books, "
                  f"{c['without_complete_window_second']} second books. Partial days: {c['partial_instants'] or 'none'}."]
    r = s['regimes']
    start = 'no snapshot yet' if r['boundary'] is None else f"from the instant of {replay.day_of(r['boundary'])}"
    lines += ['', '## Before and after the A18 bracket parser (descriptive, not a test)', '',
              f'post_A18 starts {start}. The accounts carry capital across the boundary, so the two columns are not independent.',
              f"Instants replayed: pre {r['coverage']['pre_A18']['instants_replayed']}, post {r['coverage']['post_A18']['instants_replayed']}. "
              f"Markets listed: pre {r['coverage']['pre_A18']['universe']}, post {r['coverage']['post_A18']['universe']}. "
              f"Scored: pre {r['coverage']['pre_A18']['scored']}, post {r['coverage']['post_A18']['scored']}.",
              '', '| Account | Positions pre | Settled pre | Net pre | Positions post | Settled post | Net post |',
              '|---|---:|---:|---:|---:|---:|---:|']
    lines += [f"| {label(k)} | " + ' | '.join(f"{a[n]['positions']} | {a[n]['settled']} | {a[n]['net_settled_usd']:.2f}"
                                             for n in ('pre_A18', 'post_A18')) + ' |' for k, a in r['accounts'].items()]
    lines += ['', f"Every hypothesis is closed, with a result or a shortfall, from {s['settlement_deadline']}: run the command once after that."]
    if s['concentration']:
        lines += ['', '## Weather concentration (share of cost in the single largest group; positions on one date are correlated)', '',
                  '| Account | Dates | Largest date | Cities | Largest city | Largest region |', '|---|---:|---:|---:|---:|---|']
        lines += [f"| {label(k)} | {c['by_date']['groups']} | {c['by_date']['largest_share']:.0%} | {c['by_city']['groups']} | "
                  f"{c['by_city']['largest_share']:.0%} | {c['by_region']['largest']} {c['by_region']['largest_share']:.0%} |"
                  for k, c in s['concentration'].items()]
    snap = s['next_snapshot']
    lines += ['', '## Next universe snapshot', '']
    lines += ['None yet for the next instant.'] if snap is None else [
        f"{snap['instant']}: {snap['markets']} markets. Excluded: {snap['excluded']}."
        + (f" INCOMPLETE: {snap['incomplete']}" if snap['incomplete'] else '')]
    if snap and snap.get('rejected_brackets'):
        x = snap['rejected_brackets']
        lines += [f"UNREADABLE temperature brackets: {len(x)}, for example {sorted({r['bracket'] for r in x})[:5]} in "
                  f"{sorted({r['city'] for r in x})}. Tell Claude: the listing format may have changed."]
    if snap and snap['weather_series']:
        off = {c: v for c, v in snap['weather_series'].items() if v != 'rules_confirmed'}
        if off:
            lines += [f'Temperature series left out: {off}']
    if snap and snap.get('discovery'):
        for study, d in snap['discovery'].items():
            lines += [f"Listing discovery, {study}: {d['queries']} queries, {d['requests']} requests"
                      + (f"; NOT shown complete: {d['incomplete']}" if d['incomplete'] else '; every query shown complete')]
    st = s['storage']
    lines += ['', f"Active storage: {st['used_gb']} GB of {st['ceiling_gb']} GB ({st['fraction']:.0%})"
              + (' WARNING: near the ceiling; collection stops at it and nothing is deleted' if st['warning'] else '')]
    if s['forecast_failures_last_instant']:
        lines += ['', f"W1 data failures at the last replayed instant (other models unaffected): {s['forecast_failures_last_instant']}"]
    return '\n'.join(lines) + '\n'


def write(now: float, run: dict):
    path = replay.DIR / 'status.md'
    path.write_text(render(summary(now), run))
    return path
