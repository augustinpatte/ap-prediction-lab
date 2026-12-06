"""TARGET50 allocation and the historical-recycling accounting replay. SYNTHETIC archives only: never evidence, never a result."""
import json
from pathlib import Path

import pytest

from appl.em1_paper import allocation as A
from appl.em1_paper.engine import Engine
from appl.em1_paper.settlement import CTF, binary_position_id, USDC_E
from vike_doc import response
from appl.multi_strategy import compare, ledger, runner
from appl.multi_strategy import settlement as S
from appl.multi_strategy.strategies import FavouriteBenchmark

from test_ms_pipeline import DAY0, SRC, cell24, cid, q, res_log, table, toks

ARM, REF = runner.TARGET_ARM, runner.REFERENCE_ARM


def mk(i, end, event=None, related=None):
    m = {'id': cid(i), 'event_id': event or f'fam:{i}', 'end': end, 'category': 'politics', 'tokens': toks(i), 'outcomes': ['o0', 'o1']}
    if related:
        m['related_event'] = related
    return m


def rows_for(markets, size=500., step=30, stop=None):
    out = []
    for m in markets:
        i = int(m['id'][2:4], 16)
        stop_t = stop or m['end']
        out += q(toks(i)[0], m['id'], .295, .305, stop=stop_t, step=step, size=size) + q(toks(i)[1], m['id'], .695, .705, stop=stop_t, step=step, size=size)
    return out


def run(tmp_path, markets, rows, strategies=None):
    strategies = strategies or {'CAL70-24H': cell24()}
    tbl = table(rows)
    rec = runner.run_all(markets, tbl, strategies, tmp_path / 'state')
    engines = {sid: Engine(tmp_path / 'state' / runner.db_name(sid, 'first_row_in_window'), None, arms=runner.arms_for(sid, 'first_row_in_window'), research_mode=True)
               for sid in strategies}
    return tbl, rec, engines


def positions(engine, arm):
    return [json.loads(r[0]) for r in engine.db.execute('SELECT payload FROM positions WHERE arm=?', (arm,))]


def committed(engine, arm):
    return sum(p['total_acquisition_cost'] for p in positions(engine, arm))


# ------------------------------------------------------------------------------------------------------------ pure sizing
def test_budget_is_the_smallest_of_the_registered_limits_and_names_the_binding_one():
    b = A.target_budget(equity=1000, cash=1000, committed=0, event_used=0)
    assert b['budget'] == pytest.approx(50.) and b['binding'] == 'position_cap' and b['blocked_reason'] is None
    b = A.target_budget(equity=1000, cash=1000, committed=480, event_used=0)
    assert b['budget'] == pytest.approx(20.) and b['binding'] == 'target_reached'
    b = A.target_budget(equity=1000, cash=1000, committed=100, event_used=30)
    assert b['budget'] == pytest.approx(20.) and b['binding'] == 'event_cap' and b['exposure_limit_shortfall'] == pytest.approx(30.)
    b = A.target_budget(equity=1000, cash=12, committed=100, event_used=0)
    assert b['budget'] == pytest.approx(12.) and b['binding'] == 'cash_shortage'


def test_blocked_reasons_are_specific_and_budget_is_never_negative():
    assert A.target_budget(equity=1000, cash=1000, committed=500, event_used=0)['blocked_reason'] == 'target_reached'
    assert A.target_budget(equity=1000, cash=1000, committed=520, event_used=0)['blocked_reason'] == 'target_reached'
    assert A.target_budget(equity=1000, cash=1000, committed=0, event_used=50)['blocked_reason'] == 'event_cap'
    assert A.target_budget(equity=1000, cash=1000, committed=0, event_used=0, group_used=100, group_known=True)['blocked_reason'] == 'group_cap'
    assert A.target_budget(equity=1000, cash=0, committed=0, event_used=0)['blocked_reason'] == 'cash_shortage'
    assert A.target_budget(equity=1000, cash=1000, committed=450, event_used=0, reserved=50)['blocked_reason'] == 'cash_reserved_for_better_ranked'
    for bad in (-1, float('nan')):
        with pytest.raises(ValueError):
            A.target_budget(equity=1000, cash=bad, committed=0, event_used=0)


def test_limits_scale_with_current_equity_not_initial_capital():
    low = A.target_budget(equity=800, cash=800, committed=0, event_used=0)
    high = A.target_budget(equity=1500, cash=1500, committed=0, event_used=0)
    assert low['budget'] == pytest.approx(40.) and high['budget'] == pytest.approx(75.)
    assert A.target_budget(equity=1500, cash=1500, committed=700, event_used=0)['remaining_target'] == pytest.approx(50.)


def test_group_cap_is_inactive_without_a_verified_group():
    b = A.target_budget(equity=1000, cash=1000, committed=0, event_used=0, group_used=999, group_known=False)
    assert b['budget'] == pytest.approx(50.) and b['related_group_cap_active'] is False


# --------------------------------------------------------------------------------------------------------- engine allocation
def test_target50_reaches_but_never_exceeds_half_of_equity_and_reference_stays_untouched(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(i, end) for i in range(1, 15)]
    _, _, eng = run(tmp_path, markets, rows_for(markets))
    e = eng['CAL70-24H']
    assert len(positions(e, ARM)) == 10 and committed(e, ARM) == pytest.approx(500.)
    assert all(p['total_acquisition_cost'] == pytest.approx(50.) for p in positions(e, ARM))     # 5 percent of 1000, fees included
    assert len(positions(e, REF)) == 14 and all(p['total_acquisition_cost'] < 11 for p in positions(e, REF))   # reference rule unchanged
    cash = e.db.execute('SELECT amount FROM cash WHERE arm=?', (ARM,)).fetchone()[0]
    assert cash == pytest.approx(500.)
    reasons = [json.loads(r[0]).get('reason') for r in e.db.execute("SELECT e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?", (ARM,))]
    assert reasons.count('target_reached') == 4 and reasons.count('recorded_depth_fill') == 10
    e.close()


def test_every_strategy_portfolio_starts_with_its_own_1000_and_they_do_not_share_cash(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(i, end) for i in range(1, 5)]
    strategies = {'CAL70-24H': cell24(), 'CAL70-6H': cell24('CAL70-6H'), 'B1-FAV-BENCH': FavouriteBenchmark()}
    _, rec, eng = run(tmp_path, markets, rows_for(markets), strategies)
    for sid, e in eng.items():
        for arm in runner.arms_for(sid, 'first_row_in_window'):
            assert e.initial_capital == 1000.
        assert e.db.execute('SELECT amount FROM cash WHERE arm=?', (ARM,)).fetchone()[0] == pytest.approx(1000. - committed(e, ARM))
    assert len(positions(eng['CAL70-24H'], ARM)) == 4                     # a strategy's spending does not reduce another's cash
    assert all(runner.TARGET_ARM in runner.arms_for(s, 'first_row_in_window') for s in strategies)
    assert ARM not in runner.arms_for('EM1', 'state_in_force')
    for e in eng.values():
        e.close()


def test_few_opportunities_invest_less_than_the_target_and_nothing_is_forced(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(i, end) for i in (1, 2, 3)]
    _, _, eng = run(tmp_path, markets, rows_for(markets))
    e = eng['CAL70-24H']
    assert committed(e, ARM) == pytest.approx(150.)
    cash = e.db.execute('SELECT amount FROM cash WHERE arm=?', (ARM,)).fetchone()[0]
    assert cash == pytest.approx(850.)
    e.close()


def test_no_qualifying_opportunity_leaves_the_portfolio_entirely_in_cash(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(1, end)]
    rows = q(toks(1)[0], cid(1), .795, .805, stop=end, step=30) + q(toks(1)[1], cid(1), .195, .205, stop=end, step=30)    # named side priced .20: outside the region
    _, _, eng = run(tmp_path, markets, rows)
    e = eng['CAL70-24H']
    assert positions(e, ARM) == [] and e.db.execute('SELECT amount FROM cash WHERE arm=?', (ARM,)).fetchone()[0] == 1000.
    e.close()


def test_price_ceiling_is_never_overridden_by_the_target(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(i, end) for i in range(1, 4)]
    rows = []
    for m in markets:
        i = int(m['id'][2:4], 16)
        rows += q(toks(i)[0], m['id'], .295, .305, stop=end, step=30) + q(toks(i)[1], m['id'], .695, .705, stop=end, step=30)
    strat = cell24()
    _, _, eng = run(tmp_path, markets, rows, {'CAL70-24H': strat})
    e = eng['CAL70-24H']
    ceiling = max(c['ceiling'] for r in e.db.execute("SELECT payload FROM decisions WHERE arm=?", (ARM,)) for c in json.loads(r[0]).get('candidates', []) if c['ceiling'])
    assert all(p['average_execution_price'] <= ceiling + 1e-12 for p in positions(e, ARM))
    e.close()


def test_event_exposure_cap_limits_one_event_to_five_percent_of_equity(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(i, end, event='fam:same') for i in range(1, 6)] + [mk(i, end) for i in range(6, 9)]
    _, _, eng = run(tmp_path, markets, rows_for(markets))
    e = eng['CAL70-24H']
    by_event = {}
    for p in positions(e, ARM):
        by_event[p['event_id']] = by_event.get(p['event_id'], 0.) + p['total_acquisition_cost']
    assert by_event['fam:same'] == pytest.approx(50.)                      # five candidate conditions, one event: one position's worth
    assert committed(e, ARM) == pytest.approx(50. + 3 * 50.)
    blocked = [json.loads(r[0])['allocation'] for r in e.db.execute("SELECT e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?", (ARM,))
               if json.loads(r[0]).get('reason') == 'event_cap']
    assert len(blocked) == 4 and all(a['blocked_reason'] == 'event_cap' for a in blocked)
    d = ledger.target_diagnostics(e, ARM)
    assert d['blocked_by_reason']['event_cap'] == 4 and d['share_of_attempts_limited_by_exposure_caps'] == pytest.approx(4 / 8)
    e.close()


def test_related_group_cap_applies_only_with_a_verified_group_and_limits_to_ten_percent(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(i, end, related='group-A') for i in range(1, 9)]
    _, _, eng = run(tmp_path, markets, rows_for(markets))
    e = eng['CAL70-24H']
    assert committed(e, ARM) == pytest.approx(100.)                        # 10 percent of 1000: two positions of 5 percent
    reasons = [json.loads(r[0]).get('reason') for r in e.db.execute("SELECT e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?", (ARM,))]
    assert reasons.count('group_cap') == 6
    e.close()


def test_recorded_depth_limits_the_fill_and_no_unlimited_depth_is_assumed(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(i, end) for i in range(1, 4)]
    _, _, eng = run(tmp_path, markets, rows_for(markets, size=40.))     # 40 shares at ~0.70 is about $28 < the $50 cap
    e = eng['CAL70-24H']
    ps = positions(e, ARM)
    assert len(ps) == 3 and all(p['shares'] <= 40. + 1e-9 for p in ps) and all(p['total_acquisition_cost'] < 50 for p in ps)
    allocs = [json.loads(r[0])['allocation'] for r in e.db.execute("SELECT e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?", (ARM,))]
    assert all(a['depth_limited'] for a in allocs)
    e.close()


def test_depth_below_the_minimum_quantity_is_not_filled(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(1, end)]
    _, _, eng = run(tmp_path, markets, rows_for(markets, size=3.))
    e = eng['CAL70-24H']
    assert positions(e, ARM) == []
    e.close()


def test_reservation_for_better_ranked_decided_opportunities_is_deterministic(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(i, end) for i in range(1, 15)]
    _, rec1, eng1 = run(tmp_path / 'a', markets, rows_for(markets))
    _, rec2, eng2 = run(tmp_path / 'b', markets, rows_for(markets))
    assert rec1['combined_journal_sha256'] == rec2['combined_journal_sha256']
    for e in list(eng1.values()) + list(eng2.values()):
        e.close()


# --------------------------------------------------------------------------------------------------- accounting replay
class TimedRpc:
    """Resolution logs whose block time is chosen per condition. Everything synthetic."""
    def __init__(self, winners, available):
        self.winners, self.available, self.calls = winners, available, []
        self.block_of = {cid(i): 100 + 1000 * k for k, i in enumerate(sorted(available))}
        self.by_block = {hex(b): c for c, b in self.block_of.items()}

    def vike(self, path):
        c = path.rsplit('/', 1)[1]
        return response(c, self.block_of[c], self.available[int(c[2:4], 16)] - 254)

    def call(self, method, params=None):
        self.calls.append(method)
        if method == 'eth_getLogs':
            c = params[0]['topics'][1]
            return [res_log(c, *((1, 0) if self.winners[c] == 0 else (0, 1)), block=self.block_of[c])]
        if method == 'eth_getTransactionReceipt':
            c = '0x' + params[0][2:10] * 8
            return {'status': '0x1', 'logs': [res_log(c, *((1, 0) if self.winners[c] == 0 else (0, 1)), block=self.block_of[c])]}
        if method == 'eth_getBlockByNumber':
            number = int(params[0], 16)
            for c, block in self.block_of.items():
                if number in (block, block + S.CONFIRMATIONS - 1):
                    return {'timestamp': hex(self.available[int(c[2:4], 16)] - (254 if number == block else 0))}
        raise AssertionError(method)


def settle_all(tmp_path, markets, winners, available, engines):
    cache = S.ProofCache(tmp_path / 'proofs.jsonl')
    tokens = {m['id']: m['tokens'] for m in markets}
    rpc = TimedRpc(winners, available)
    S.settle_conditions([m['id'] for m in markets], tokens, cache, list(engines.values()),
                        vike_get=rpc.vike, rpc=rpc, latest_block=900_000, permit=lambda r: (True, ''))
    return cache, rpc


def recycling_world(tmp_path):
    """10 early conditions fill the 50 percent target and settle (available) BEFORE 4 later conditions are decided."""
    end1, end2 = DAY0 + 90_000, DAY0 + 190_000
    markets = [mk(i, end1) for i in range(1, 11)] + [mk(i, end2) for i in range(11, 15)]
    tbl, rec, eng = run(tmp_path, markets, rows_for(markets))
    winners = {cid(i): (1 if i <= 5 else 0) for i in range(1, 15)}        # we buy side B: conditions 1-5 win, 6-10 lose
    available = {i: DAY0 + 95_000 for i in range(1, 11)} | {i: DAY0 + 195_000 for i in range(11, 15)}
    cache, rpc = settle_all(tmp_path, markets, winners, available, eng)
    return markets, tbl, eng, cache, rpc


def test_ledger_recycles_capital_released_at_the_historical_availability_time(tmp_path):
    markets, tbl, eng, cache, rpc = recycling_world(tmp_path)
    frozen = eng['CAL70-24H']
    assert len(positions(frozen, ARM)) == 10                           # frozen conservative basis: target reached, later opportunities refused
    led, info = ledger.build_ledger(tmp_path / 'state' / runner.db_name('CAL70-24H', 'first_row_in_window'), tmp_path / 'led' / 'x.db',
                                    markets, tbl, runner.arms_for('CAL70-24H', 'first_row_in_window'), cache, {m['id']: m['tokens'] for m in markets})
    assert info['decisions_sha256'] == ledger.decisions_digest(frozen.db)         # decisions byte-identical, nothing re-decided
    assert len(positions(led, ARM)) == 14                              # released capital allowed the later, already-qualified opportunities
    later = [p for p in positions(led, ARM) if p['market'] in {cid(i) for i in range(11, 15)}]
    assert all(p['opened_at'] > DAY0 + 95_000 for p in later)
    m = ledger.ledger_metrics(led, ARM, DAY0 + 400_000, policy_label='TARGET50')
    assert m['accounting_basis'].startswith('HISTORICAL-RECYCLING') and m['acquisitions'] == 14
    # equity changed with realised results; sizing followed it. 5 winners and 5 losers at ~0.70: net slightly negative after costs
    assert m['cost_basis_equity'] == pytest.approx(1000. + (m['net_realized_pnl'] or 0.), abs=60)
    led.close()
    # the reference arm (1 percent positions) never needed the cash: identical on both bases
    assert len(positions(frozen, REF)) == 14
    for e in eng.values():
        e.close()


def test_pending_positions_stay_committed_and_unsettled_conditions_never_release(tmp_path):
    end = DAY0 + 90_000
    markets = [mk(i, end) for i in range(1, 11)]
    tbl, rec, eng = run(tmp_path, markets, rows_for(markets))
    cache = S.ProofCache(tmp_path / 'proofs.jsonl')                      # empty: nothing verified
    led, info = ledger.build_ledger(tmp_path / 'state' / runner.db_name('CAL70-24H', 'first_row_in_window'), tmp_path / 'led' / 'x.db',
                                    markets, tbl, runner.arms_for('CAL70-24H', 'first_row_in_window'), cache, {m['id']: m['tokens'] for m in markets})
    m = ledger.ledger_metrics(led, ARM, DAY0 + 500_000, policy_label='TARGET50')
    assert m['pending_positions'] == 10 and m['settled_positions'] == 0 and m['net_realized_pnl'] is None
    assert m['committed_acquisition_cost'] == pytest.approx(500.) and m['economic_results'].startswith('PENDING')
    assert m['win_rate'] is None and m['return_on_initial_capital'] is None            # never a placeholder zero
    led.close()
    for e in eng.values():
        e.close()


def test_ledger_never_changes_the_frozen_journal_and_is_deterministic(tmp_path):
    markets, tbl, eng, cache, rpc = recycling_world(tmp_path)
    e = eng['CAL70-24H']
    before = (ledger.decisions_digest(e.db), [list(r) for r in e.db.execute('SELECT id,payload FROM executions ORDER BY id')])
    out = []
    for k in range(2):
        led, _ = ledger.build_ledger(tmp_path / 'state' / runner.db_name('CAL70-24H', 'first_row_in_window'), tmp_path / 'led' / f'{k}.db',
                                     markets, tbl, runner.arms_for('CAL70-24H', 'first_row_in_window'), cache, {m['id']: m['tokens'] for m in markets})
        out.append([list(r) for r in led.db.execute('SELECT id,payload FROM executions ORDER BY id')])
        led.close()
    assert out[0] == out[1]
    assert (ledger.decisions_digest(e.db), [list(r) for r in e.db.execute('SELECT id,payload FROM executions ORDER BY id')]) == before
    for x in eng.values():
        x.close()


def test_adding_portfolios_does_not_add_settlement_requests(tmp_path):
    markets, tbl, eng, cache, rpc = recycling_world(tmp_path)
    calls = len(rpc.calls)
    assert sum(1 for r in cache.records.values() if r['status'] == 'verified') == 14           # one proof per condition
    assert rpc.calls.count('eth_getLogs') == 14
    led, _ = ledger.build_ledger(tmp_path / 'state' / runner.db_name('CAL70-24H', 'first_row_in_window'), tmp_path / 'led' / 'x.db',
                                 markets, tbl, runner.arms_for('CAL70-24H', 'first_row_in_window'), cache, {m['id']: m['tokens'] for m in markets})
    led.close()
    assert len(rpc.calls) == calls                                                              # the ledger consumed the cache only
    for e in eng.values():
        e.close()


def test_utilisation_statistics_use_time_weights_and_the_registered_levels(tmp_path):
    pts = [{'ts': 100., 'committed': 600., 'utilization': .6}, {'ts': 200., 'committed': 200., 'utilization': .2}]
    u = ledger.utilization_stats(pts, 0., 300.)
    assert u['mean'] == pytest.approx((100 * 0 + 100 * .6 + 100 * .2) / 300)
    assert u['peak'] == pytest.approx(.6) and u['time_above_50pct'] == pytest.approx(1 / 3) and u['time_above_25pct'] == pytest.approx(1 / 3)
    assert u['time_above_75pct'] == 0 and u['dollar_days_deployed'] == pytest.approx((100 * 600 + 100 * 200) / 86400)
    assert ledger.utilization_stats(pts, 5., 5.) is None


def test_drawdown_is_realised_path_only_and_marked_drawdown_is_not_claimed():
    pts = [{'ts': None, 'equity': 1000.}, {'ts': 1., 'equity': 1100.}, {'ts': 2., 'equity': 950.}, {'ts': 3., 'equity': 1000.}]
    d = ledger.realized_drawdown(pts)
    assert d['value'] == pytest.approx(150.) and d['fraction_of_peak'] == pytest.approx(150 / 1100) and 'marked drawdown unavailable' in d['basis']


def test_settlement_without_a_supportable_release_time_never_frees_capital(tmp_path):
    markets, tbl, eng, cache, rpc = recycling_world(tmp_path)
    key = S.proof_key(cid(1), toks(1))
    cache.records[key]['historical_available_at'] = None                 # block timestamp unavailable: no supportable release time
    cache.records[key]['proof']['historical_available_at'] = None
    led, info = ledger.build_ledger(tmp_path / 'state' / runner.db_name('CAL70-24H', 'first_row_in_window'), tmp_path / 'led' / 'x.db',
                                    markets, tbl, runner.arms_for('CAL70-24H', 'first_row_in_window'), cache, {m['id']: m['tokens'] for m in markets})
    assert info['without_availability_time'] == 1
    m = ledger.ledger_metrics(led, ARM, DAY0 + 400_000, policy_label='TARGET50')
    assert m['pending_positions'] == 1 and m['settled_positions'] == 13        # that position stays committed; nothing is invented
    led.close()
    for e in eng.values():
        e.close()


def test_verification_time_is_kept_apart_from_the_availability_time_that_releases_cash(tmp_path):
    markets, tbl, eng, cache, rpc = recycling_world(tmp_path)
    led, _ = ledger.build_ledger(tmp_path / 'state' / runner.db_name('CAL70-24H', 'first_row_in_window'), tmp_path / 'led' / 'x.db',
                                 markets, tbl, runner.arms_for('CAL70-24H', 'first_row_in_window'), cache, {m['id']: m['tokens'] for m in markets})
    s = [json.loads(r[0]) for r in led.db.execute('SELECT payload FROM settlements')]
    assert s and all(x['historical_available_at'] in (DAY0 + 95_000, DAY0 + 195_000) for x in s)
    assert all(x['verified_at'] > DAY0 + 1_000_000 for x in s)                   # verified "today" (wall clock), long after the release time
    rows = ledger.position_rows(led, ARM, *ledger._load(led, ARM))
    assert all(r['settlement_ts'] < r['verified_at'] for r in rows if r['status'] in ('WON', 'LOST'))
    led.close()
    for e in eng.values():
        e.close()


def test_a_position_acquired_after_its_availability_time_is_flagged_and_settles_at_acquisition(tmp_path):
    markets, tbl, eng, cache, rpc = recycling_world(tmp_path)
    key = S.proof_key(cid(11), toks(11))
    cache.records[key]['historical_available_at'] = DAY0 + 50_000         # earlier than the decision: an anomaly that must be visible
    cache.records[key]['proof']['historical_available_at'] = DAY0 + 50_000
    led, info = ledger.build_ledger(tmp_path / 'state' / runner.db_name('CAL70-24H', 'first_row_in_window'), tmp_path / 'led' / 'x.db',
                                    markets, tbl, runner.arms_for('CAL70-24H', 'first_row_in_window'), cache, {m['id']: m['tokens'] for m in markets})
    assert info['opened_after_availability'] >= 1
    led.close()
    for e in eng.values():
        e.close()
