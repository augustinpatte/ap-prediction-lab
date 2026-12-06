"""Post-outcome ACCOUNTING REPLAY with historical capital recycling, kept apart from signal generation.

Why this exists. The frozen journals are produced before any outcome is read, so inside them no payout ever returns to cash:
that is the registered conservative pending-capital accounting. A portfolio that really held these positions would have
received each payout once the resolution was final, and could have used that cash for later acquisitions. This module
re-runs the EXECUTION and ACCOUNTING of the frozen decisions in one chronological event stream in which verified
settlements are merged at their historically supportable availability time (block time of the resolution block plus 127,
the 128-confirmation rule). It is a second, separately labelled accounting basis. It never re-evaluates a strategy:

  * decisions are copied byte for byte from the frozen journal (their digest is asserted equal);
  * no decision is added, removed or changed, whatever any outcome was;
  * the only thing that can differ from the frozen run is whether cash or a cap allowed an acquisition and how large it was,
    exactly as it would for a real portfolio whose cash balance depends on earlier payouts;
  * a position without a verified proof (pending or unsettleable) stays committed for ever: nothing is invented;
  * the present verification time is kept separately (`verified_at`) and never releases capital.

Remaining conservative limitations (documented, not hidden): redemption latency after finality is not modelled (an upper
bound on how fast capital returns); block timestamps and the archive receipt clock are different clocks; cost-basis equity
excludes unrealised gains of open positions; one archive day means the cohort is a single decision day.
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

from appl.em1_paper import genuine
from appl.em1_paper.engine import Engine
from appl.multi_strategy import settlement as S

LEVELS = (.25, .50, .75, .90)
EXPOSURE_LIMIT_REASONS = ('event_cap', 'group_cap')
SIZING_REASONS = ('target_reached', 'budget_below_minimum_size', 'cash_reserved_for_better_ranked')
CASH_REASONS = ('cash_shortage', 'cash_shortage_or_insufficient_depth')
DEPTH_REASONS = ('insufficient_depth_or_budget', 'insufficient_depth', 'size_below_minimum')
EVIDENCE_REASONS = ('no_valid_post_latency_book', 'missing_or_invalid_execution_book', 'execution_processing_timeout',
                    'execution_observation_gap_after_restart', 'market_not_accepting_orders', 'outside_execution_window')
SKIP_TABLES = ('executions', 'positions', 'settlements', 'cash', 'marks', 'valuation_marks', 'liquidity')


def ledger_name(strategy_id, mode):
    return f'{strategy_id}__{mode}__ledger.db'


def _copy_decisions(frozen_db: Path, ledger_engine: Engine):
    """Copy markets, token registry, schedules and DECISIONS verbatim. Executions, cash and positions are not copied."""
    src = sqlite3.connect(f'file:{frozen_db}?mode=ro', uri=True)
    try:
        dst = ledger_engine.db
        with dst:
            for table in ('markets', 'identity_history', 'market_tokens', 'schedules', 'decisions'):
                rows = src.execute(f'SELECT * FROM {table}').fetchall()
                if not rows:
                    continue
                marks = ','.join('?' * len(rows[0]))
                dst.executemany(f'INSERT OR IGNORE INTO {table} VALUES ({marks})', rows)
            # no schedule may trigger a model or strategy evaluation here: decisions come only from the frozen journal
            dst.execute("UPDATE schedules SET status='copied_from_frozen_journal'")
    finally:
        src.close()


def decisions_digest(db) -> str:
    import hashlib
    rows = [list(r) for r in db.execute('SELECT id,payload FROM decisions ORDER BY id')]
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def build_ledger(frozen_db, ledger_db, markets, table, arms, cache, tokens_of, *, initial_capital=1000., exec_mode='first_row_in_window', until=math.inf):
    """Rebuild one strategy's ledger database from its frozen journal and the shared proof cache. Derived data: always
    rebuilt from scratch, deterministic, never a source of decisions. Returns (engine, info); the caller closes the engine."""
    frozen_db, ledger_db = Path(frozen_db), Path(ledger_db)
    ledger_db.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ('', '-journal', '-wal', '-shm'):
        Path(str(ledger_db) + suffix).unlink(missing_ok=True)
    engine = Engine(ledger_db, None, arms=arms, initial_capital=initial_capital, decision_book_max_age=86400, research_mode=True,
                    execution_book_max_age=86400 if exec_mode == 'state_in_force' else 60)
    _copy_decisions(frozen_db, engine)
    proofs = {}
    for m in markets:
        rec = cache.get(m['id'], tokens_of[m['id']]) if cache is not None else None
        if rec and rec.get('status') == 'verified':
            proofs[m['id'].lower()] = rec
    replay = genuine.Replay(engine, markets, table, exec_mode=exec_mode, settlements=proofs)
    replay.step(until)       # `until` stays infinite for a finished archive; a live prospective run passes its frontier
    return engine, {'settlement_records_available': len(proofs), **replay.settle_stats,
                    'decisions_sha256': decisions_digest(engine.db)}


# ---------------------------------------------------------------------------------------------------------------------
def _load(engine, arm):
    positions = {r['id']: json.loads(r['payload']) for r in engine.db.execute('SELECT id,payload FROM positions WHERE arm=?', (arm,))}
    settlements = {r['id']: json.loads(r['payload']) for r in engine.db.execute(
        'SELECT s.id,s.payload FROM settlements s JOIN positions p ON p.id=s.id WHERE p.arm=?', (arm,))}
    return positions, settlements


def _meta(engine):
    out = {}
    for r in engine.db.execute('SELECT id,metadata FROM markets'):
        out[r['id']] = json.loads(r['metadata'])
    return out


def timeline(engine, arm, now):
    """Step series of the ledger. Each point is the state AFTER the events at its timestamp:
    cash, committed (cost basis of unsettled positions), equity (cost basis, = cash + committed), cumulative realized P&L,
    committed by event and by condition. A pending position stays committed through `now`. Marked and liquidation values are
    not computed here: no recorded mark exists for them at this stage, and none is invented."""
    positions, settlements = _load(engine, arm)
    initial = engine.initial_capital
    events = []
    for pid, p in positions.items():
        events.append((p['opened_at'], 0, pid, 'acquire'))
        s = settlements.get(pid)
        if s is not None:
            released = s.get('historical_available_at')
            events.append((max(released, p['opened_at']) if released is not None else now, 1, pid, 'release'))
    events.sort()
    cash, realized = initial, 0.
    committed, by_event, by_market = 0., {}, {}
    points = [{'ts': None, 'cash': cash, 'committed': 0., 'equity': initial, 'realized': 0., 'utilization': 0.}]
    for ts, _, pid, kind in events:
        p = positions[pid]
        c = p['total_acquisition_cost']
        if kind == 'acquire':
            cash -= c; committed += c
            by_event[p['event_id']] = by_event.get(p['event_id'], 0.) + c
            by_market[p['market']] = by_market.get(p['market'], 0.) + c
        else:
            s = settlements[pid]
            cash += s['payout']; committed -= c; realized += s['realized_pnl']
            by_event[p['event_id']] -= c
            by_market[p['market']] -= c
        equity = cash + committed
        points.append({'ts': ts, 'cash': cash, 'committed': committed, 'equity': equity, 'realized': realized,
                       'utilization': (committed / equity) if equity > 0 else None,
                       'max_event_committed': max(by_event.values()) if by_event else 0.,
                       'max_market_committed': max(by_market.values()) if by_market else 0.,
                       'by_event': {k: v for k, v in by_event.items() if v > 1e-9}, 'kind': kind, 'position': pid})
    return points


def utilization_stats(points, lo, hi):
    """Time-weighted utilisation (committed cost / cost-basis equity) of the step series over [lo, hi]. Before the first
    acquisition the level is zero; a state holds until the next event. Peak counts every level reached up to `hi`."""
    if lo is None or hi is None or hi <= lo:
        return None
    segs, t, level, peak = [], lo, (0., 0.), 0.
    for pt in points:
        ts = pt['ts']
        if ts is None:
            continue
        if ts >= hi:
            break
        if ts > t:
            segs.append((ts - t, level[0], level[1]))
            t = ts
        level = (pt['utilization'] or 0., pt['committed'])
        peak = max(peak, level[0])
    if hi > t:
        segs.append((hi - t, level[0], level[1]))
    dur = sum(d for d, _, _ in segs)
    if dur <= 0:
        return None
    srt = sorted(segs, key=lambda x: x[1])
    acc, median = 0., srt[-1][1]
    for d, u, _ in srt:
        acc += d
        if acc >= dur / 2:
            median = u
            break
    out = {'mean': sum(d * u for d, u, _ in segs) / dur, 'median': median, 'peak': peak,
           'dollar_days_deployed': sum(d * c for d, _, c in segs) / 86400., 'window_days': dur / 86400.}
    for lv in LEVELS:
        out[f'time_above_{int(lv * 100)}pct'] = sum(d for d, u, _ in segs if u > lv) / dur
    return out


def realized_drawdown(points):
    """Peak-to-trough fall of cost-basis equity along the released-capital path. Equity changes only when a settlement is
    released, so this is realised-path drawdown, not market-risk drawdown."""
    peak = dd = 0.
    peak_equity = None
    for pt in points:
        if pt['ts'] is None:
            continue
        e = pt['equity']
        peak_equity = e if peak_equity is None else max(peak_equity, e)
        dd = max(dd, peak_equity - e)
    if peak_equity is None:
        return None
    return {'value': dd, 'fraction_of_peak': (dd / peak_equity) if peak_equity > 0 else None,
            'basis': 'cost-basis equity on the released-capital path (realised only); marked drawdown unavailable'}


def classify_decisions(engine, arm):
    """Why opportunities did not become capital. Counts of decisions and execution attempts, from the persisted journal."""
    decisions = [json.loads(r[0]) for r in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (arm,))]
    execs = {r[0]: json.loads(r[1]) for r in engine.db.execute('SELECT e.id,e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?', (arm,))}
    out = {'decisions': len(decisions), 'rule_not_invoked_or_region_not_met': 0, 'ask_above_price_ceiling': 0, 'spread_gate': 0, 'accepted_by_rule': 0}
    for d in decisions:
        cands = d.get('candidates') or []
        if d.get('accepted'):
            out['accepted_by_rule'] += 1
        elif not cands or all(c.get('ceiling') is None for c in cands):
            out['rule_not_invoked_or_region_not_met'] += 1       # rule did not apply, region not met, or no positive ceiling
        elif d.get('reason') == 'half_spread_exceeds_one_cent':
            out['spread_gate'] += 1
        else:
            out['ask_above_price_ceiling'] += 1                  # a ceiling existed and the recorded ask was above it
    attempts = {'executed': 0, 'event_or_group_cap': 0, 'target_reached_or_sizing': 0, 'insufficient_cash': 0, 'insufficient_depth': 0,
                'missing_execution_evidence': 0, 'other': 0}
    detail = {}
    for e in execs.values():
        r = e.get('reason')
        if e.get('executed'):
            attempts['executed'] += 1
            continue
        detail[r] = detail.get(r, 0) + 1
        if r in EXPOSURE_LIMIT_REASONS or r == 'single_open_market':
            attempts['event_or_group_cap'] += 1
        elif r in SIZING_REASONS:
            attempts['target_reached_or_sizing'] += 1
        elif r in CASH_REASONS or r == 'rounding_exceeds_available_budget':
            attempts['insufficient_cash'] += 1
        elif r in DEPTH_REASONS:
            attempts['insufficient_depth'] += 1
        elif r in EVIDENCE_REASONS:
            attempts['missing_execution_evidence'] += 1
        else:
            attempts['other'] += 1
    # accepted decisions that never reached an execution row (cannot be classified further)
    out['accepted_without_execution_row'] = sum(1 for d in decisions if d.get('accepted') and f"{d['arm']}:{d['market']}:{d['horizon']}" not in execs)
    out['execution_attempts'] = attempts
    out['execution_rejection_reasons'] = detail
    return out


def target_diagnostics(engine, arm):
    """TARGET50 only: how often the registered limits bound the acquisition, and the dollars they took away."""
    rows = []
    for r in engine.db.execute('SELECT e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?', (arm,)):
        e = json.loads(r[0])
        if e.get('allocation'):
            rows.append(e)
    binding, blocked = {}, {}
    shortfall = 0.
    limited_attempts = 0
    for e in rows:
        a = e['allocation']
        if e.get('executed'):
            key = 'depth' if a.get('depth_limited') else a['binding']
            binding[key] = binding.get(key, 0) + 1
        elif a.get('blocked_reason'):
            blocked[a['blocked_reason']] = blocked.get(a['blocked_reason'], 0) + 1
        s = a.get('exposure_limit_shortfall') or 0.
        shortfall += s
        if s > 1e-9 or a.get('blocked_reason') in EXPOSURE_LIMIT_REASONS:
            limited_attempts += 1
    return {'attempts_with_allocation_record': len(rows), 'executed_by_binding_constraint': binding, 'blocked_by_reason': blocked,
            'attempts_limited_by_event_or_group_cap': limited_attempts,
            'share_of_attempts_limited_by_exposure_caps': (limited_attempts / len(rows)) if rows else None,
            'dollars_not_acquired_because_of_exposure_caps': shortfall,
            'related_group_cap_active_attempts': sum(1 for e in rows if (e.get('allocation') or {}).get('related_group_cap_active'))}


def ledger_metrics(engine, arm, now, *, policy_label, decision_window=None):
    """Financial and capital-allocation metrics of one portfolio on the ledger (historical recycling) basis."""
    positions, settlements = _load(engine, arm)
    initial = engine.initial_capital
    decisions_ts = [json.loads(r[0])['decision_ts'] for r in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (arm,))]
    pts = timeline(engine, arm, now)
    acq_times = [p['opened_at'] for p in positions.values()]
    release_times = [pt['ts'] for pt in pts if pt.get('kind') == 'release']
    lo = decision_window[0] if decision_window else (min(decisions_ts) if decisions_ts else None)
    last_acq = max(acq_times) if acq_times else None
    acquisition_window = (lo, last_acq) if lo is not None and last_acq is not None and last_acq > lo else None
    observation_window = (lo, max([now] + release_times)) if lo is not None else None
    cash = engine.db.execute('SELECT amount FROM cash WHERE arm=?', (arm,)).fetchone()[0]
    committed = sum(p['total_acquisition_cost'] for pid, p in positions.items() if pid not in settlements)
    settled = [(positions[pid], s) for pid, s in settlements.items()]
    pnls = [s['realized_pnl'] for _, s in settled]
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x <= 0]
    cost_settled = sum(p['total_acquisition_cost'] for p, _ in settled)
    total_cost = sum(p['total_acquisition_cost'] for p in positions.values())
    fees = sum(p['fees'] for p in positions.values())
    gross = sum(s['payout'] - p['acquisition_notional'] for p, s in settled) if settled else None
    by_event, by_market = {}, {}
    for p, s in settled:
        by_event[p['event_id']] = by_event.get(p['event_id'], 0.) + s['realized_pnl']
        by_market[p['market']] = by_market.get(p['market'], 0.) + s['realized_pnl']
    net = sum(pnls) if settled else None
    top5 = sorted(by_event.values(), reverse=True)[:5]
    mean_win = (sum(wins) / len(wins)) if wins else None
    mean_loss = (sum(losses) / len(losses)) if losses else None
    holds = [s['historical_available_at'] - p['opened_at'] for p, s in settled if s.get('historical_available_at') is not None]
    shares = sum(p['shares'] for p, _ in settled)
    rets = [s['realized_pnl'] / p['total_acquisition_cost'] for p, s in settled if p['total_acquisition_cost'] > 0]
    exposure = {'position': max((p['total_acquisition_cost'] for p in positions.values()), default=None),
                'event_simultaneous': max((pt.get('max_event_committed', 0.) for pt in pts), default=None) if positions else None,
                'condition_simultaneous': max((pt.get('max_market_committed', 0.) for pt in pts), default=None) if positions else None}
    groups = {pid: _meta_group(engine, p['market']) for pid, p in positions.items()}
    verified_groups = {g for g in groups.values() if g}
    n_pos = len(positions)
    util_acq = utilization_stats(pts, *acquisition_window) if acquisition_window else None
    util_obs = utilization_stats(pts, *observation_window) if observation_window else None
    status = ('UNAVAILABLE: no simulated acquisition' if not n_pos else 'PENDING: acquisitions exist and none is settled' if not settled
              else 'PARTIAL: some positions are still pending' if len(settled) < n_pos else 'COMPLETE for this cohort')
    equity_end = cash + committed
    return {
        'arm': arm, 'policy': policy_label, 'accounting_basis': 'HISTORICAL-RECYCLING ledger (settlements merged at historical availability)',
        'initial_capital': initial, 'cost_basis_equity': equity_end, 'available_cash': cash, 'committed_acquisition_cost': committed,
        'pending_acquisition_attempts': _pending_attempts(engine, arm),
        'acquisitions': n_pos, 'settled_positions': len(settled), 'pending_positions': n_pos - len(settled),
        'total_acquisition_cost': total_cost, 'fees_assumed': fees, 'gross_pnl_before_fees': gross, 'net_realized_pnl': net,
        'return_on_initial_capital': (net / initial) if net is not None else None,
        'return_on_deployed_capital_settled': (net / cost_settled) if net is not None and cost_settled else None,
        'win_rate': (len(wins) / len(settled)) if settled else None, 'wins': len(wins), 'losses': len(losses),
        'mean_winning_position': mean_win, 'mean_losing_position': mean_loss,
        'breakeven_win_frequency': (cost_settled / shares) if shares else None,
        'average_profit_over_average_loss': (mean_win / -mean_loss) if mean_win is not None and mean_loss not in (None, 0) else None,
        'winners_needed_to_offset_one_loser': (-mean_loss / mean_win) if mean_win and mean_loss is not None else None,
        'worst_settled_position': min(pnls) if pnls else None, 'best_settled_position': max(pnls) if pnls else None,
        'largest_single_event_loss': min(by_event.values()) if by_event else None, 'largest_single_event_profit': max(by_event.values()) if by_event else None,
        'profit_concentration': {'top5_cluster_pnl': sum(top5) if top5 else None, 'share_of_net_profit': (sum(top5) / net) if top5 and net and net > 0 else None,
                                 'net_excluding_top5_clusters': (net - sum(top5)) if net is not None else None, 'clusters_settled': len(by_event),
                                 'note': 'clusters are slug families, not verified independent events'},
        'realized_return_dispersion_std': _pstdev(rets), 'holding_period_seconds': {'mean': (sum(holds) / len(holds)) if holds else None},
        'utilization_basis': 'committed acquisition cost / cost-basis equity, time-weighted',
        'utilization_acquisition_window': util_acq, 'utilization_through_observation_end': util_obs,
        'current_capital_utilization': (committed / equity_end) if equity_end > 0 else None,
        'capital_turnover': (total_cost / initial), 'dollar_days_deployed': (util_obs or {}).get('dollar_days_deployed'),
        'max_exposure': exposure | {'related_group': None if not verified_groups else max(_group_totals(positions, groups).values()),
                                    'related_group_note': 'UNMEASURABLE: no verified related-event group identity exists in this archive' if not verified_groups else 'verified groups'},
        'drawdown': realized_drawdown(pts),
        'economic_results': status,
        'unused_capital': classify_decisions(engine, arm),
        'target': target_diagnostics(engine, arm) if arm.startswith('TARGET50') else None,
        'periods': {'decision_cohort_utc': [lo, last_acq], 'settlement_release_utc': [min(release_times) if release_times else None, max(release_times) if release_times else None]},
        'series': [{k: pt[k] for k in ('ts', 'cash', 'committed', 'equity', 'realized', 'utilization')} for pt in pts if pt['ts'] is not None],
        'by_event_end': {k: v for k, v in (pts[-1].get('by_event') or {}).items()} if len(pts) > 1 else {},
        'event_pnl': dict(sorted(by_event.items(), key=lambda kv: kv[0])),
        'positions': position_rows(engine, arm, positions, settlements),
    }


def _pending_attempts(engine, arm):
    """Accepted decisions whose execution has not yet been attempted (none once the replay ran to the end of the archive)."""
    done = {r[0] for r in engine.db.execute('SELECT id FROM executions')}
    return sum(1 for r in engine.db.execute('SELECT id,payload FROM decisions WHERE arm=?', (arm,))
               if r['id'] not in done and json.loads(r['payload']).get('accepted'))


def _pstdev(xs):
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


def _meta_group(engine, market_id):
    row = engine.db.execute('SELECT metadata FROM markets WHERE id=?', (market_id,)).fetchone()
    return (json.loads(row[0]).get('related_event') if row else None) or None


def _group_totals(positions, groups):
    out = {}
    for pid, p in positions.items():
        g = groups.get(pid)
        if g:
            out[g] = out.get(g, 0.) + p['total_acquisition_cost']
    return out


def position_rows(engine, arm, positions, settlements):
    """One row per accepted decision with its execution and settlement evidence (filters: winning, losing, pending, rejected)."""
    decisions = {}
    for r in engine.db.execute('SELECT id,payload FROM decisions WHERE arm=? ORDER BY id', (arm,)):
        d = json.loads(r['payload'])
        if d.get('accepted'):
            decisions[r['id']] = d
    execs = {r[0]: json.loads(r[1]) for r in engine.db.execute('SELECT e.id,e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=? ORDER BY e.id', (arm,))}
    meta = _meta(engine)
    rows = []
    for ident, d in decisions.items():
        e = execs.get(ident)
        p = positions.get(ident)
        s = settlements.get(ident)
        cand = next((c for c in d.get('candidates', []) if c['side'] == d['side']), {})
        m = meta.get(d['market'], {})
        row = {'id': ident, 'condition_id': d['market'], 'event_id': d['event_id'], 'horizon': d['horizon'], 'question': m.get('slug') or m.get('question'),
               'outcome_label': cand.get('outcome_label'), 'token_id': d.get('token_id'), 'decision_ts': d['decision_ts'],
               'reference_probability': (d.get('reference') or {}).get('value'), 'predicted_probability': cand.get('probability'),
               'price_ceiling': d.get('ceiling'), 'decision_ask': cand.get('ask'), 'strategy_rule': (d.get('strategy_decision') or {}).get('strategy_id')}
        if e is None:
            row['status'] = 'PENDING_EXECUTION'
        elif not e.get('executed'):
            row['status'] = 'REJECTED'
            row['rejection_reason'] = e.get('reason')
            row['allocation'] = e.get('allocation')
        else:
            row.update(acquisition_ts=p['opened_at'], acquisition_price=e.get('average_execution_price'), shares=p['shares'], cost=p['total_acquisition_cost'],
                       notional=p['acquisition_notional'], fees=p['fees'], exposure=p['total_acquisition_cost'], levels=e.get('levels'),
                       execution_ask=e.get('observed_ask'), allocation=e.get('allocation'), observation_id=e.get('observation_id'),
                       decision_to_execution_ask_change=e.get('decision_to_execution_ask_change'))
            if s is None:
                row['status'] = 'PENDING'
            else:
                row.update(status='WON' if s['payout'] > 0 else 'LOST', settlement_ts=s.get('historical_available_at'), verified_at=s.get('verified_at'),
                           payout=s['payout'], pnl=s['realized_pnl'], holding_seconds=(s['historical_available_at'] - p['opened_at']) if s.get('historical_available_at') is not None else None)
        rows.append(row)
    return rows
