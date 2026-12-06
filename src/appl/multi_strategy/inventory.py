"""Every portfolio and every simulated position of every variant, read straight from the engine databases (read only).

The comparison and ledger reports cover the registered first-row execution rule. This inventory also covers the secondary
latency arms and the state-in-force sensitivity, so a position cannot exist without being visible. Nothing is estimated:
an unsettled position has no payout and no P&L.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from appl.multi_strategy import runner

GROUPS = (('REFERENCE', 'Registered reference portfolios (first recorded row after latency)'),
          ('TARGET50', 'TARGET50 portfolios (first recorded row after latency)'),
          ('SECONDARY', 'Secondary latency and portfolio variants (first recorded row after latency)'),
          ('STATE-IN-FORCE', 'State-in-force sensitivity (exploratory, never merged with the others)'))


NO_OBSERVATION = ('missing_or_invalid_decision_book', 'market_not_accepting_orders', 'missing_valid_midpoint_reference', 'missed_decision')


def group_of(arm, mode) -> str:
    if mode != 'first_row_in_window':
        return 'STATE-IN-FORCE'
    return 'TARGET50' if arm == runner.TARGET_ARM else 'REFERENCE' if arm == runner.REFERENCE_ARM else 'SECONDARY'


def _validity(decision, coverage_end):
    """Whether the quotes behind a position lie inside the recorded data."""
    if coverage_end is None:
        return None
    if decision['decision_ts'] >= coverage_end:
        return 'NOT SUPPORTED: decided and filled after the last recorded day; the quote was carried past the end of the data'
    if decision.get('earliest_exec_ts', decision['decision_ts']) >= coverage_end:
        return 'NOT SUPPORTED: filled after the last recorded day'
    return 'inside the recorded data'


def build(state_dir, markets=(), coverage_end=None) -> dict:
    """`coverage_end` is the end (epoch s) of the recorded data, or a function of the condition id returning it."""
    state_dir = Path(state_dir)
    meta = {m['id']: m for m in markets}
    portfolios, positions = [], []
    instants, covered, beyond, invoked_keys = set(), set(), set(), set()
    for path in sorted(state_dir.glob('*__*.db')):
        strategy, mode = path.stem.split('__', 1)
        if mode not in runner.MODES:
            continue
        db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            cash = dict(db.execute('SELECT arm,amount FROM cash'))
            decisions = {r[0]: json.loads(r[1]) for r in db.execute('SELECT id,payload FROM decisions')}
            executions = {r[0]: json.loads(r[1]) for r in db.execute('SELECT id,payload FROM executions')}
            held = [(r[0], r[1], json.loads(r[2])) for r in db.execute('SELECT id,arm,payload FROM positions ORDER BY id')]
            settled = {r[0]: json.loads(r[1]) for r in db.execute('SELECT id,payload FROM settlements')}
        finally:
            db.close()
        per = {arm: {'decisions': 0, 'with_data': 0, 'invocations': 0, 'signals': 0, 'attempts': 0, 'reasons': {}} for arm in cash}
        for ident, d in decisions.items():
            c = per[d['arm']]
            c['decisions'] += 1
            key = (d['market'], d['horizon'])
            instants.add(key)
            if d.get('reason') not in NO_OBSERVATION:
                c['with_data'] += 1
                end = coverage_end(d['market']) if callable(coverage_end) else coverage_end
                (beyond if end is not None and d['decision_ts'] >= end else covered).add(key)
            if d.get('strategy_invoked'):
                c['invocations'] += 1
                invoked_keys.add((strategy,) + key)
            if d.get('accepted'):
                c['signals'] += 1
            e = executions.get(ident)
            if e is not None:
                c['attempts'] += 1
                if not e.get('executed'):
                    c['reasons'][e.get('reason')] = c['reasons'].get(e.get('reason'), 0) + 1
        for arm, c in per.items():
            mine = [(i, p) for i, a, p in held if a == arm]
            done = [(i, p) for i, p in mine if i in settled]
            realized = sum(settled[i]['realized_pnl'] for i, _ in done) if done else None
            if not mine:
                if not c['signals']:
                    why = ('the rule never accepted an opportunity' if c['invocations'] else 'the rule was never invoked on usable data')
                else:
                    why = 'accepted signals, no acquisition: ' + ', '.join(f'{k} {v}' for k, v in sorted(c['reasons'].items(), key=lambda kv: str(kv[0])))
            elif not done:
                why = 'positions exist and none has a verified settlement'
            elif len(done) < len(mine):
                why = f'{len(mine) - len(done)} positions still pending'
            else:
                why = None
            portfolios.append({'strategy': strategy, 'mode': mode, 'arm': arm, 'group': group_of(arm, mode), 'initial_capital': 1000.0,
                               'decisions_recorded': c['decisions'], 'decisions_with_data': c['with_data'], 'model_invocations': c['invocations'],
                               'accepted_signals': c['signals'], 'execution_attempts': c['attempts'], 'acquisitions': len(mine),
                               'cash': cash[arm], 'committed_pending': sum(p['total_acquisition_cost'] for i, p in mine if i not in settled),
                               'pending_positions': len(mine) - len(done), 'settled_positions': len(done),
                               'cost_settled': sum(p['total_acquisition_cost'] for _, p in done) if done else None, 'realized_pnl': realized,
                               'wins': sum(1 for i, _ in done if settled[i]['payout'] > 0) if done else None,
                               'unsupported_positions': None, 'reason': why})
        for ident, arm, p in held:
            s = settled.get(ident)
            end = coverage_end(p['market']) if callable(coverage_end) else coverage_end
            side = p.get('side')
            cand = next((c for c in p.get('candidates', []) if c['side'] == side), {})
            positions.append({'strategy': strategy, 'mode': mode, 'arm': arm, 'group': group_of(arm, mode), 'condition_id': p['market'],
                              'market': (meta.get(p['market']) or {}).get('slug'), 'side': side, 'outcome': cand.get('outcome_label'),
                              'horizon': p.get('horizon'), 'decision_ts': p['decision_ts'], 'acquisition_ts': p['opened_at'],
                              'decision_quote_age_seconds': max((p.get('decision_book_age_seconds') or {}).values(), default=None),
                              'acquisition_price': p.get('average_execution_price'), 'shares': p['shares'], 'cost': p['total_acquisition_cost'],
                              'fees': p['fees'], 'settlement_status': 'PENDING' if s is None else ('WON' if s['payout'] > 0 else 'LOST'),
                              'payout': None if s is None else s['payout'], 'net_pnl': None if s is None else s['realized_pnl'],
                              'resolved_available_at': None if s is None else s.get('historical_available_at'),
                              'data_support': _validity(p, end)})
    for row in portfolios:
        row['unsupported_positions'] = sum(1 for x in positions if (x['strategy'], x['mode'], x['arm']) == (row['strategy'], row['mode'], row['arm'])
                                           and str(x['data_support']).startswith('NOT SUPPORTED'))
    totals = {}
    for key, label in GROUPS:
        rows = [r for r in portfolios if r['group'] == key]
        mine = [x for x in positions if x['group'] == key]
        done = [x for x in mine if x['payout'] is not None]
        totals[key] = {'label': label, 'portfolios': len(rows), 'portfolios_with_positions': sum(1 for r in rows if r['acquisitions']),
                       'accepted_signals': sum(r['accepted_signals'] for r in rows), 'acquisitions': len(mine),
                       'distinct_conditions': len({x['condition_id'] for x in mine}), 'pending': len(mine) - len(done), 'settled': len(done),
                       'cost': sum(x['cost'] for x in mine), 'committed_pending': sum(r['committed_pending'] for r in rows),
                       'realized_pnl_sum_over_portfolios': sum(x['net_pnl'] for x in done) if done else None,
                       'positions_not_supported_by_data': sum(1 for x in mine if str(x['data_support']).startswith('NOT SUPPORTED'))}
    return {'scheduled_decision_instants': len(instants), 'decision_instants_with_data': len(covered),
            'decision_instants_using_data_past_its_end': len(beyond),
            'strategy_model_invocations': len(invoked_keys), 'acquisitions_all_variants': len(positions),
            'distinct_conditions_with_positions': len({x['condition_id'] for x in positions}),
            'totals': totals, 'portfolios': portfolios, 'positions': positions,
            'note': 'Sums across portfolios add independent hypothetical $1,000 accounts that often hold the same market; they are not one account and not independent evidence.'}
