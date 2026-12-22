"""CONTINUOUS-3: continuous-horizon models. Synthetic data only: these tests need none of the development sets."""
import math
from pathlib import Path

import numpy as np
import polars as pl
import yaml

from appl.em2 import data as D
from appl.horizon import audit, economics, model as M, walkforward
from appl.horizon import data as H

ROOT = Path(__file__).resolve().parents[1]
REG = yaml.safe_load((ROOT / 'config/preregistration_continuous_3.yaml').read_text())
ALL = {c: H.BINS for c in M.CATEGORIES}
DAY = 86_400


def series_of(end, step=300, days=40, value=0.4, seed=0):
    t = np.arange(end - days * DAY, end + 1, step)
    p = np.clip(value + np.random.default_rng(seed).normal(0, 0.01, t.size), 0.02, 0.98)
    return {'m': (t[t >= end - 2 * DAY], p[t >= end - 2 * DAY]), 'h': (t[(t % 3600 == 0) & (t >= end - 14 * DAY)],
            p[(t % 3600 == 0) & (t >= end - 14 * DAY)]), 'd': (t[t % DAY == 0], p[t % DAY == 0])}


def market(end=1_750_000_000 // DAY * DAY, cid='0x' + 'a' * 4):
    return {'cid': cid, 'event_id': 'e1', 'family': 'f', 'category': 'crypto', 'domain': 'crypto_long', 'dataset': 'priceset',
            'start_ts': end - 40 * DAY, 'end_ts': end, 'closed_ts': end + 3600}


def test_draws_stay_inside_their_bin_and_are_deterministic():
    for i in range(len(H.BINS)):
        for k in range(H.DRAWS):
            u = H.draw_hours('abc', i, k)
            assert H.BIN_EDGES_H[i] <= u <= H.BIN_EDGES_H[i + 1]
            assert u == H.draw_hours('abc', i, k)
    assert len({H.draw_hours(str(n), 0, 0) for n in range(50)}) == 50


def test_nothing_after_the_instant_reaches_the_observation():
    m = market()
    series = series_of(m['end_ts'])
    rows, _ = H.observations_for(m, series)
    assert rows
    for r in rows:
        cut = {k: (t, np.where(t > r['t'], 0.99, p)) for k, (t, p) in series.items()}
        again, _ = H.observations_for(m, cut)
        same = [a for a in again if a['t'] == r['t']]
        assert same and same[0]['p'] == r['p']


def test_lagged_price_also_lags_the_features(monkeypatch):
    m = market()
    series = series_of(m['end_ts'])
    base = {(r['horizon'], r['draw']): r for r in H.observations_for(m, series)[0]}
    lagged = H.observations_for(m, series, lag_steps=1)[0]
    assert lagged
    for r in lagged:
        step = {'m': 300, 'h': 3600, 'd': DAY}[r['price_kind']]
        assert r['feature_t'] == r['t'] - step
        assert r['age_s'] <= base[(r['horizon'], r['draw'])]['age_s'] + step


def test_family_ignores_numbers_and_dates():
    assert H.family_of('Highest temperature in NYC on March 5?') == H.family_of('Highest temperature in NYC on April 17?')
    assert H.family_of('Bitcoin above 100 on May 2') != H.family_of('Ethereum above 100 on May 2')


def test_spline_is_linear_outside_the_outer_knots():
    for u in (np.array([0.05, 0.1, 0.2, 0.4, 0.8]), np.array([800.0, 1600.0, 3200.0, 6400.0])):
        s = M.scaled_log_hours(u)
        values = M.spline_terms(u)
        slopes = np.diff(values, axis=0) / np.diff(s)[:, None]
        assert np.allclose(np.diff(slopes, axis=0), 0, atol=1e-9)


def test_training_rows_exclude_unavailable_outcomes_events_and_families():
    pool = pl.DataFrame({'closed_ts': [100, 100 + 3 * DAY, 100, 100], 'event_id': ['a', 'b', 'c', 'd'],
                         'family': ['x', 'y', 'z', 'w']})
    start = 100 + 2 * DAY + 1
    assert walkforward.training_rows(pool, start, [], [], 2)['event_id'].to_list() == ['a', 'c', 'd']
    assert walkforward.training_rows(pool, start, ['c'], ['w'], 2)['event_id'].to_list() == ['a']
    assert walkforward.training_rows(pool, start, [], [], 7).height == 0


def synthetic_pool(n_events=320, seed=1) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    first = walkforward.W2.FIRST_BLOCK - 200 * DAY
    for e in range(n_events):
        end = first + int(rng.integers(0, 230)) * DAY
        for k in range(3):
            u = float(np.exp(rng.uniform(0, math.log(700))))
            p = float(rng.uniform(0.05, 0.95))
            t = int(end - u * 3600)
            rows.append({'cid': f'c{e}', 'event_id': f'e{e}', 'family': f'f{e % 40}', 'category': 'politics', 'domain': 'politics',
                         'dataset': 'priceset', 'horizon': H.BINS[int(M.bin_index([u])[0])], 'draw': k, 't': t, 'E': end, 'u': u,
                         'closed_ts': end, 'p': p, 'age_s': 0.0, 'is_sport': False, 'y': float(rng.random() < p)})
    frame = pl.DataFrame(rows)
    return frame.with_columns([pl.lit(np.nan).alias(n) for n in H.FEATURE_NAMES]).sort(['t', 'cid'])


def test_walk_forward_never_trains_on_the_block_it_predicts():
    pool = synthetic_pool()
    pred, _, info = walkforward.walk(pool, None, ALL, embargo_days=2, family_excluded=False, challenger=False, progress=lambda *_: None)
    assert info['blocks']
    for b in info['blocks']:
        assert b['latest_training_close_plus_embargo'] < b['start']
        assert b['events_shared_with_training'] == 0
    last = info['blocks'][-1]['start']
    flipped = pool.with_columns(pl.when(pl.col('t') >= last).then(1.0 - pl.col('y')).otherwise(pl.col('y')).alias('y'))
    again, _, _ = walkforward.walk(flipped, None, ALL, embargo_days=2, family_excluded=False, challenger=False, progress=lambda *_: None)
    for name in M.CANDIDATES:
        a = pred.filter(pl.col('block_start') == last)[f'p:{name}'].to_numpy()
        b = again.filter(pl.col('block_start') == last)[f'p:{name}'].to_numpy()
        assert np.array_equal(a, b), name


def test_no_information_means_the_market_price_and_unsupported_cells_give_no_signal():
    frame = synthetic_pool(40)
    m = M.Horizon('CT-C')
    k = m.design(frame)[0].shape[1]
    m.beta, m.sigma = np.zeros(k), np.zeros((k, k))
    assert np.allclose(m.predict(frame)[0], frame['p'].to_numpy())
    m.beta = np.full(k, 0.3)
    p, se = m.predict(frame, {'politics': ('1-3h',)})
    inside = (M.bin_index(frame['u'].to_numpy()) == 0)
    assert np.allclose(p[~inside], frame['p'].to_numpy()[~inside]) and np.isnan(se[~inside]).all()
    assert not np.allclose(p[inside], frame['p'].to_numpy()[inside])


def test_monotonicity_check_sees_a_falling_prediction():
    m = M.Horizon('CT-A')
    m.beta = np.zeros(4)
    assert M.monotone_violations(m, ALL) == 0.0
    m.beta = np.array([0.0, -1.5, 0.0, 0.0])           # total slope 1 - 1.5 < 0
    assert M.monotone_violations(m, ALL) == 1.0


def test_accounts_free_capital_only_after_settlement_and_hold_one_position_per_market():
    rows = [{'cid': f'c{i}', 'event_id': f'e{i}', 'E': 0, 't': i, 'ask': 0.5, 'z': 1.0, 'closed_ts': 10_000_000} for i in range(300)]
    pos = pl.DataFrame(rows).with_columns(E=pl.col('t') * DAY)
    cats = {f'c{i}': 'politics' for i in range(300)}
    taken, _ = economics.simulate(pos, cats, 1.0, 1000, 'reference')
    assert sum(p['cost'] for p in taken) <= economics.CAPITAL + 1e-9 and len(taken) < 300
    later = pos.with_columns(closed_ts=pl.col('t') + 1)
    spread = later.with_columns(t=pl.col('t') * 3 * DAY).with_columns(closed_ts=pl.col('t') + 1)
    assert len(economics.simulate(spread, cats, 1.0, 1000, 'reference')[0]) == 300
    decisions = pl.DataFrame({'cid': ['a', 'a', 'b'], 'horizon': ['1-3h'] * 3, 't': [5, 3, 4],
                              'reason': ['accepted', 'accepted', 'fee_absorbs_edge']})
    first = economics.first_positions(decisions)
    assert first['cid'].to_list() == ['a'] and first['t'].to_list() == [3]


def test_group_exposure_is_capped():
    pos = pl.DataFrame([{'cid': f'c{i}', 'event_id': f'e{i}', 'E': 0, 't': i, 'ask': 0.5, 'z': 0.0, 'closed_ts': 10**9}
                        for i in range(100)])
    taken, _ = economics.simulate(pos, {f'c{i}': 'weather' for i in range(100)}, 1.0, 1000, 'reference')
    assert sum(p['cost'] for p in taken) <= economics.GROUP_CAP * economics.CAPITAL + 1e-9


def test_code_and_registration_agree():
    assert [int(x) for x in H.BIN_EDGES_H] == [1, 3, 9, 27, 81, 243, 720]
    assert '20261222' in REG['data']['instants'] and H.SEED == 20261222 and H.DRAWS == 2
    assert [int(x) for x in M.KNOTS_H] == [1, 6, 24, 168, 720]
    assert audit.SUPPORT_MIN_EVENTS == 50
    for name, s in REG['economics']['scenarios'].items():
        half, fee, latency, shares = economics.SCENARIOS[name]
        assert (fee, latency, shares) == (s['fee'], s['latency_s'], s['max_shares'])
        assert s['half_spread'] == ('measured' if isinstance(half, tuple) else half)
    assert set(economics.SCENARIOS) == set(REG['economics']['scenarios'])
    assert economics.GROUP_CAP == 0.10 and economics.SETTLEMENT_LAG_S == 2 * DAY
    assert D.HOLDOUT_FLOOR_TS == 1790640000


def test_horizon_package_reaches_no_network_and_no_campaign_or_protected_data():
    text = ''.join(p.read_text() for p in (ROOT / 'src/appl/horizon').glob('*.py'))
    for banned in ('ingestion', 'urllib', 'requests', 'websocket', "'protected'", 'vike_expanded', 'multi_strategy'):
        assert banned not in text.replace('data/protected', ''), banned


def test_an_account_line_with_a_single_event_has_no_interval_and_still_prints():
    from appl.horizon import report
    line = report.acct({'positions': 1, 'net_per_dollar_deployed': -1.0, 'net_per_dollar_interval': [None, None]})
    assert line == '-100.0% [no interval]'
    assert report.acct({'positions': 0}) == 'no position'
