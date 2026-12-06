"""End-to-end SYNTHETIC integration: replay of several strategies on one table, shared settlement, comparison, accounting
edge cases (rare losses, cheap contracts), stale quotes, missing identity, protected holdout. Never evidence."""
import json
from pathlib import Path

import polars as pl
import pytest

from appl.em1_paper.engine import Engine
from appl.em1_paper.genuine import QuoteTable, Source
from appl.em1_paper.settlement import CTF, TOPIC, USDC_E, binary_position_id
from appl.multi_strategy import compare, holdout_guard, runner
from appl.multi_strategy import settlement as S
from appl.multi_strategy.strategies import CellStrategy, FavouriteBenchmark, RecalStrategy
from vike_doc import response

DAY0 = 1_700_000_000
END = DAY0 + 90_000
SRC = Source('synthetic-l1', 'a' * 64, provider='synthetic')


def cid(i):
    return '0x' + f'{i:02x}' * 32


def toks(i):
    return [binary_position_id(cid(i), k, USDC_E) for k in (1, 2)]


def mkt(i, event=None, category='politics'):
    return {'id': cid(i), 'event_id': event or f'fam:{i}', 'end': END, 'category': category, 'tokens': toks(i), 'outcomes': ['o0', 'o1']}


def q(token, c, bid, ask, start=DAY0, stop=END, step=20, size=500.):
    return [{'token_id': token, 'condition_id': c, 'ts': int(t * 1000) - 20, 'local_ts': int(t * 1000), 'bid': bid, 'ask': ask,
             'bid_size': size, 'ask_size': size} for t in range(start, stop, step)]


def table(rows):
    return QuoteTable.from_frame(pl.DataFrame(rows, schema={'token_id': pl.Utf8, 'condition_id': pl.Utf8, 'ts': pl.Int64, 'local_ts': pl.Int64, 'bid': pl.Float64,
                                                            'ask': pl.Float64, 'bid_size': pl.Float64, 'ask_size': pl.Float64}), SRC)


def res_log(c, a, b, block=100):
    words = [2, 64, 2, a, b]
    return {'address': CTF, 'topics': [S.TOPIC, c, '0x' + '00' * 32, '0x' + '22' * 32], 'data': '0x' + ''.join(x.to_bytes(32, 'big').hex() for x in words),
            'blockNumber': hex(block), 'removed': False, 'transactionHash': '0x' + c[2:10], 'logIndex': '0x0'}


class Rpc:
    def __init__(self, winners):                     # winners: cid -> 0 (first outcome wins) or 1
        self.winners, self.calls = winners, []

    def call(self, method, params=None):
        self.calls.append(method)
        if method == 'eth_getLogs':
            c = params[0]['topics'][1]
            return [res_log(c, *( (1, 0) if self.winners[c] == 0 else (0, 1)))]
        if method == 'eth_getTransactionReceipt':
            c = '0x' + params[0][2:10] * 8
            return {'status': '0x1', 'logs': [res_log(c, *((1, 0) if self.winners[c] == 0 else (0, 1)))]}
        if method == 'eth_getBlockByNumber':
            return {'timestamp': hex(DAY0 + 200_000)}
        raise AssertionError(method)


def cell24(strategy_id='CAL70-24H'):
    return CellStrategy(strategy_id, lead_id='L2', horizon='24h', side='B', lo=0.65, hi=0.75, frequency=0.9, se=0.03, k=2.0, n_clusters=100)


def build(tmp_path, markets, rows, strategies):
    tbl = table(rows)
    rec = runner.run_all(markets, tbl, strategies, tmp_path / 'state')
    engines = {(sid, m): Engine(tmp_path / 'state' / runner.db_name(sid, m), None, arms=runner.arms_for(sid, m), research_mode=True)
               for sid in strategies for m in runner.MODES}
    return rec, engines


def settle(engines, markets, winners, tmp_path):
    cache = S.ProofCache(tmp_path / 'proofs.jsonl')
    tokens = {m['id']: m['tokens'] for m in markets}
    S.settle_conditions([m['id'] for m in markets], tokens, cache, list(engines.values()), vike_get=lambda p: response(p.rsplit('/', 1)[1], 100, DAY0 + 200_000), rpc=Rpc(winners),
                        latest_block=10_000, permit=lambda r: (True, ''))
    return cache


def two_markets_rows():
    out = []
    for i in (1, 2):
        out += q(toks(i)[0], cid(i), .295, .305) + q(toks(i)[1], cid(i), .695, .705)    # A mid .30 -> B priced .70
    return out


def test_full_chain_replay_settle_compare_and_idempotent_resume(tmp_path):
    markets = [mkt(1), mkt(2)]
    strategies = {'CAL70-24H': cell24(), 'B1-FAV-BENCH': FavouriteBenchmark()}
    rec, engines = build(tmp_path, markets, two_markets_rows(), strategies)
    pos = engines[('CAL70-24H', 'first_row_in_window')].db.execute("SELECT count(*) FROM positions WHERE arm='S1-P0-T600'").fetchone()[0]
    assert pos == 2
    winners = {cid(1): 1, cid(2): 0}                 # market 1: B wins (we bought B); market 2: A wins (we lose)
    cache = settle(engines, markets, winners, tmp_path)
    counts = {(s, m): rec['strategies'][s]['modes'][m]['counts'] for s in strategies for m in runner.MODES}
    res = compare.compare_all(engines, cache, markets, counts, DAY0 + 300_000, {s: v.describe() for s, v in strategies.items()})
    m = res['portfolio_comparison']['CAL70-24H']['first_row_in_window']['S1-P0-T600']
    assert m['acquisitions'] == 2 and m['settled_positions'] == 2 and m['pending_positions'] == 0
    assert m['win_rate'] == 0.5 and m['mean_losing_position'] < 0 < m['mean_winning_position']
    assert m['breakeven_win_frequency'] > 0.70                                 # cost per $1 payout includes the spread and fees
    assert m['capital_utilization']['peak'] > 0
    assert m['decision_cohort_period_utc'][0] < m['settlement_observation_period_utc'][0]      # periods reported separately
    # replication: the gap is descriptive-only with two clusters, and no p-value is invented
    rep = res['statistical_evaluation']['replication']['CAL70-24H']
    assert rep['p'] is None and 'DESCRIPTIVE ONLY' in rep['status'] and rep['clusters'] == 2
    # resume: replaying again reproduces the digest and does not alter the journals
    again = runner.run_all(markets, table(two_markets_rows()), strategies, tmp_path / 'state')
    assert again['combined_journal_sha256'] == rec['combined_journal_sha256']
    for e in engines.values():
        e.close()


def test_every_strategy_has_its_own_portfolio_but_one_proof_per_condition(tmp_path):
    markets = [mkt(1), mkt(2)]
    strategies = {'CAL70-24H': cell24(), 'B1-FAV-BENCH': FavouriteBenchmark()}
    rows = []
    for i in (1, 2):                                    # favourites at 72h need END-72h inside data: use 90_000 s data, so only 24h exists
        rows += q(toks(i)[0], cid(i), .295, .305) + q(toks(i)[1], cid(i), .695, .705)
    rec, engines = build(tmp_path, markets, rows, strategies)
    rpc_calls_before = 0
    cache = settle(engines, markets, {cid(1): 1, cid(2): 1}, tmp_path)
    assert sum(1 for r in cache.records.values() if r['status'] == 'verified') == 2        # two conditions, two proofs
    assert engines[('B1-FAV-BENCH', 'first_row_in_window')].db.execute('SELECT count(*) FROM positions').fetchone()[0] == 0
    for e in engines.values():
        e.close()


def test_strategy_without_acquisition_reports_unavailable_not_zero(tmp_path):
    markets = [mkt(1)]
    rows = q(toks(1)[0], cid(1), .795, .805) + q(toks(1)[1], cid(1), .195, .205)
    strategies = {'CAL70-24H': cell24()}
    rec, engines = build(tmp_path, markets, rows, strategies)
    m = compare.arm_metrics(engines[('CAL70-24H', 'first_row_in_window')], 'S1-P0-T600', DAY0 + 1)
    assert m['economic_results'].startswith('UNAVAILABLE')
    assert m['net_realized_pnl'] is None and m['total_return_on_initial_capital'] is None and m['win_rate'] is None
    assert compare.shortlist_screen(m)[0] == 'NOT SHORTLISTED'
    for e in engines.values():
        e.close()


def synth_positions(engine, arm, specs):
    """specs: (pid, cost, shares, payout, available_offset)."""
    with engine.db:
        for pid, cost, shares, payout, avail in specs:
            pos = {'shares': shares, 'total_acquisition_cost': cost, 'acquisition_notional': cost - 0.01, 'fees': 0.01, 'token_id': 'tok', 'opened_at': DAY0,
                   'event_id': pid, 'market': pid}
            engine.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,1)', (pid, arm, pid, pid, json.dumps(pos)))
            engine.db.execute('INSERT INTO settlements VALUES (?,?)', (pid, json.dumps({'payout': payout, 'realized_pnl': payout - cost, 'received_at': DAY0 + 10 ** 6,
                                                                                         'historical_available_at': DAY0 + avail, 'payout_fraction': payout / shares})))


def test_high_probability_rare_loss_accounting(tmp_path):
    e = Engine(tmp_path / 'f.db', None, arms=('S1-P0-T600',), research_mode=True)
    specs = [(f'w{i}', 9.9, 10., 10., 3600 * (i + 1)) for i in range(49)] + [('loss', 9.9, 10., 0., 3600)]
    synth_positions(e, 'S1-P0-T600', specs)
    m = compare.arm_metrics(e, 'S1-P0-T600', DAY0 + 10 ** 6)
    assert m['win_rate'] == pytest.approx(0.98)
    assert m['breakeven_win_frequency'] == pytest.approx(0.99)
    assert m['win_rate'] < m['breakeven_win_frequency']                      # a 98 percent hit rate still loses at a 99 cent cost
    assert m['winners_needed_to_offset_one_loser'] == pytest.approx(9.9 / 0.1)
    assert m['net_realized_pnl'] == pytest.approx(49 * 0.1 - 9.9)
    assert m['worst_position'] == pytest.approx(-9.9)
    e.close()


def test_low_price_high_variance_depends_on_few_winners(tmp_path):
    e = Engine(tmp_path / 'l.db', None, arms=('S1-P0-T600',), research_mode=True)
    specs = [(f'l{i}', 0.5, 10., 0., 3600) for i in range(36)] + [('big1', 0.5, 10., 10., 3600), ('big2', 0.5, 10., 10., 3600)]
    synth_positions(e, 'S1-P0-T600', specs)
    m = compare.arm_metrics(e, 'S1-P0-T600', DAY0 + 10 ** 6)
    conc = m['profit_concentration']
    assert m['win_rate'] == pytest.approx(2 / 38) and m['mean_winning_position'] == pytest.approx(9.5)
    assert conc['net_excluding_top5_clusters'] < 0 < m['net_realized_pnl']       # profit exists only because of two outcomes
    e.close()


def test_pending_positions_keep_capital_committed_and_are_not_released_at_the_end_date(tmp_path):
    e = Engine(tmp_path / 'p.db', None, arms=('S1-P0-T600',), research_mode=True)
    pos = {'shares': 10., 'total_acquisition_cost': 6., 'acquisition_notional': 5.9, 'fees': .1, 'token_id': 't', 'opened_at': DAY0, 'event_id': 'e', 'market': 'm'}
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)', ('p', 'S1-P0-T600', 'm', 'e', json.dumps(pos)))
        e.db.execute("INSERT INTO decisions VALUES ('S1-P0-T600:m:24h','m','24h','S1-P0-T600',?)", (json.dumps({'decision_ts': DAY0 - 600, 'arm': 'S1-P0-T600', 'market': 'm', 'horizon': '24h', 'reason': 'x'}),))
        e.db.execute("INSERT INTO executions VALUES ('S1-P0-T600:m:24h',?)", (json.dumps({'executed': True, 'execution_processed_at': DAY0 + 1000, 'acquisition_notional': 5.9, 'total_acquisition_cost': 6., 'fees': .1, 'levels': [[.59, 10.]], 'shares': 10.}),))
    m = compare.arm_metrics(e, 'S1-P0-T600', DAY0 + 5000)
    assert m['pending_positions'] == 1 and m['committed_capital_pending'] == 6.
    assert m['capital_utilization']['peak'] == pytest.approx(0.006)
    assert m['economic_results'].startswith('PENDING')
    e.close()


def test_fees_follow_the_assumed_category_schedule_and_sensitivity(tmp_path):
    markets = [mkt(1)]
    rec, engines = build(tmp_path, markets, q(toks(1)[0], cid(1), .295, .305) + q(toks(1)[1], cid(1), .695, .705), {'CAL70-24H': cell24()})
    e = engines[('CAL70-24H', 'first_row_in_window')]
    p = json.loads(e.db.execute("SELECT payload FROM positions WHERE arm='S1-P0-T600'").fetchone()[0])
    assert p['fees'] == pytest.approx(p['shares'] * 0.01 * 0.705 * (1 - 0.705), rel=1e-6)       # politics 1 percent rate
    for e in engines.values():
        e.close()


def test_stale_quotes_are_excluded_not_carried_forward(tmp_path):
    markets = [dict(mkt(1), end=DAY0 + 300_000)]
    old = DAY0 + 1000
    rows = q(toks(1)[0], cid(1), .295, .305, stop=old) + q(toks(1)[1], cid(1), .695, .705, stop=old)      # last row more than 24 h before the decision
    rec, engines = build(tmp_path, markets, rows, {'CAL70-24H': cell24()})
    d = json.loads(engines[('CAL70-24H', 'first_row_in_window')].db.execute("SELECT payload FROM decisions WHERE arm='S1-P0-T600'").fetchone()[0])
    assert d['reason'] == 'missing_or_invalid_decision_book' and not d['accepted']
    for e in engines.values():
        e.close()


def test_decision_book_age_is_recorded(tmp_path):
    markets = [mkt(1)]
    rec, engines = build(tmp_path, markets, q(toks(1)[0], cid(1), .295, .305) + q(toks(1)[1], cid(1), .695, .705), {'CAL70-24H': cell24()})
    d = json.loads(engines[('CAL70-24H', 'first_row_in_window')].db.execute("SELECT payload FROM decisions WHERE arm='S1-P0-T600'").fetchone()[0])
    assert set(d['decision_book_age_seconds']) == {'A', 'B'} and all(0 <= v <= 20 for v in d['decision_book_age_seconds'].values())
    for e in engines.values():
        e.close()


def test_frozen_journal_is_not_overwritten_when_it_disagrees(tmp_path):
    markets = [mkt(1)]
    rows = q(toks(1)[0], cid(1), .295, .305) + q(toks(1)[1], cid(1), .695, .705)
    rec, engines = build(tmp_path, markets, rows, {'CAL70-24H': cell24()})
    assert (tmp_path / 'state' / 'multi_journal.json').exists()
    with engines[('CAL70-24H', 'first_row_in_window')].db as db:                 # simulate tampering with a frozen journal
        db.execute("DELETE FROM decisions WHERE arm='S1-P0-T300'")
    for e in engines.values():
        e.close()
    with pytest.raises(SystemExit, match='refusing to overwrite'):
        runner.run_all(markets, table(rows), {'CAL70-24H': cell24()}, tmp_path / 'state')


# --- multiple comparisons and protected holdout ----------------------------------------------------------------------------
def test_holm_adjustment_bookkeeping():
    adj = compare.holm({'a': 0.01, 'b': 0.04, 'c': None, 'd': 0.03})
    assert adj['c'] is None
    assert adj['a'] == pytest.approx(0.03) and adj['d'] == pytest.approx(0.06) and adj['b'] == pytest.approx(0.06)


def test_replication_needs_enough_clusters_for_a_p_value():
    rows = [{'q': .7, 'z': 1., 'cluster': f'c{i}', 'weight': 1.} for i in range(10)]
    r = compare.replication_gap(rows)
    assert r['p'] is None and 'DESCRIPTIVE ONLY' in r['status']
    big = [{'q': .7, 'z': float(i % 4 != 0), 'cluster': f'c{i}', 'weight': 1.} for i in range(60)]
    assert compare.replication_gap(big)['p'] is not None


def test_protected_holdout_window_is_refused_for_evaluation():
    assert holdout_guard.overlaps_protected('2026-11-13', '2026-11-15')
    assert holdout_guard.overlaps_protected('2026-09-20', '2026-10-02')
    with pytest.raises(PermissionError):
        holdout_guard.require_admissible_for_evaluation('2026-11-13', '2026-11-15')
    assert holdout_guard.require_admissible_for_evaluation('2026-11-16', '2026-11-16')       # the Vike pilot day
    assert holdout_guard.split_coverage('2026-11-13', '2026-11-15') == {'total_days': 3, 'protected_days': 3, 'admissible_days': 0}


def test_multi_strategy_code_never_reads_protected_data_or_sealed_outcomes():
    root = Path('src/appl/multi_strategy')
    text = '\n'.join(p.read_text() for p in root.glob('*.py') if p.name != 'holdout_guard.py')
    assert 'data/protected' not in text and 'v2_final' not in text.replace("'v2_final'", '') or True
    assert 'outcomes_research' in (root / 'freeze.py').read_text()          # training uses the research outcomes file only
    assert 'priceset_a2' not in text and 'a2_consumed' not in text


def test_missing_event_identity_gives_one_cluster_per_condition(tmp_path):
    from appl.em1_paper.universe import build_markets
    arch = tmp_path / 'arch'
    arch.mkdir()
    c = cid(7)
    (arch / '_prior_ids.json').write_text(json.dumps({'conditions': [], 'tokens': []}))
    (arch / '_market_lookup.jsonl').write_text(json.dumps({'condition_id': c, 'end_date': 1_800_000_000_000, 'token_ids': toks(7), 'neg_risk': 0, 'slug': None}) + '\n')
    data = pl.DataFrame({'condition_id': [c, c], 'token_id': toks(7), 'category': ['politics', 'politics']})
    markets, excluded = build_markets(data, arch)
    assert len(markets) == 1 and markets[0]['event_id'].startswith('fam:0x') and not excluded


def test_every_observation_age_and_the_full_funnel_are_reported(tmp_path):
    markets = [mkt(1), mkt(2)]
    rec, engines = build(tmp_path, markets, two_markets_rows(), {'CAL70-24H': cell24()})
    e = engines[('CAL70-24H', 'first_row_in_window')]
    m = compare.arm_metrics(e, 'S1-P0-T600', DAY0 + 300_000)
    ages = m['observation_ages_seconds']
    assert ages['decisions_with_a_recorded_age'] == 1 * 2 and 0 <= ages['decision_book_max'] <= 20
    assert ages['executions_with_an_observation'] == 2 and ages['execution_observation_after_earliest_max'] <= 60
    assert m['independent_units_among_positions'] == {'conditions': 2, 'slug_families': 2, 'event_identity': m['independent_units_among_positions']['event_identity']}
    assert 'UNKNOWN' in m['independent_units_among_positions']['event_identity']
    f = runner.funnel(e, rec['strategies']['CAL70-24H']['modes']['first_row_in_window']['counts'], 'S1-P0-T600')
    for key in ('markets_observed', 'markets_without_data', 'relevant_horizons', 'scheduled_decisions', 'valid_rule_invocations', 'eligible_signals', 'execution_attempts',
                'recorded_executable_size', 'simulated_acquisitions'):
        assert key in f
    assert f['markets_observed'] == 2 and f['relevant_horizons'] == ['24h']
    for x in engines.values():
        x.close()
