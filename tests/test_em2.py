"""EM2-MF: point-in-time features, the market-prior model, purged training, the economic rule, the strategy and the guards.
All data here is SYNTHETIC: it checks software behaviour and says nothing about any market."""
import copy
import json
import re
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from appl.em2 import data as D
from appl.em2 import economics as EC
from appl.em2 import features as F
from appl.em2 import model as EM
from appl.em2 import registration as R
from appl.em2 import replay as RP
from appl.em2 import walkforward as W
from appl.em2.strategy import EM2Strategy, feature_row
from appl.entry_models.pricing import price_ceiling
from appl.multi_strategy.interface import PointInTimeInput, QuoteView
from appl.v3 import a2_gate as G

ROOT = Path(__file__).resolve().parents[1]
T = 1_780_000_200          # on a five-minute boundary


def grid(n, step, end=T, seed=1, start_p=0.4):
    rng = np.random.default_rng(seed)
    t = np.arange(end - (n - 1) * step, end + 1, step)
    p = np.clip(start_p + np.cumsum(rng.normal(0, 0.008, len(t))), 0.05, 0.95)
    return t, p


def series():
    return {'m': grid(600, 300), 'h': grid(400, 3600, seed=2), 'd': grid(60, 86400, seed=3)}


def same(a: dict, b: dict):
    for k in a:
        assert (np.isnan(a[k]) and np.isnan(b[k])) or abs(a[k] - b[k]) < 1e-12, k


# --- features ----------------------------------------------------------------------------------------------------------
def test_nothing_after_the_decision_can_change_a_feature():
    s = series()
    t = T - 5 * 86400
    before = F.price_features(s, t)
    s2 = copy.deepcopy(s)
    for k, (ts, p) in s2.items():
        p[ts > t] = 0.987
    same(before, F.price_features(s2, t))


def test_swapping_the_outcomes_negates_antisymmetric_and_keeps_symmetric_features():
    s = series()
    flipped = {k: (t, 1 - p) for k, (t, p) in s.items()}
    a, b = F.price_features(s, T), F.price_features(flipped, T)
    assert any(abs(a[n]) > 1e-6 for n in F.PRICE_ANTI if np.isfinite(a[n]))
    for n in F.PRICE_ANTI:
        assert np.isnan(a[n]) == np.isnan(b[n]), n
        if np.isfinite(a[n]):
            assert a[n] == pytest.approx(-b[n], abs=1e-9), n
    for n in F.PRICE_SYM:
        if np.isfinite(a[n]):
            assert a[n] == pytest.approx(b[n], abs=1e-9), n


def test_a_missing_stretch_gives_no_feature_instead_of_an_interpolation():
    t = np.array([T - 7200, T - 7100, T])
    s = {'m': (t, np.array([0.2, 0.2, 0.6]))}
    assert np.isnan(F.momentum(s, T, 300))             # the point 5 minutes earlier was not observed
    assert np.isnan(F.momentum(s, T, 3600))            # nor one hour earlier within the age limit
    assert np.isnan(F.price_features(s, T)['vol_24h'])
    assert F.price_features(s, T)['no_24h_window'] == 1.0


def test_one_stale_point_is_not_a_zero_move():
    s = {'m': (np.array([T - 800]), np.array([0.5]))}
    assert np.isnan(F.momentum(s, T, 300))


def test_cross_market_uses_one_synchronous_sample_and_refuses_an_unobserved_sibling():
    days = np.arange(T // 86400 - 3, T // 86400 + 3) * 86400 + 8
    mk = lambda v: {'daily': (days, np.full(len(days), v)), 'start_ts': days[0], 'closed_ts': None}
    sib = {'a': mk(0.5), 'b': mk(0.4), 'c': mk(0.3)}
    out = F.cross_features('a', sib, T)
    assert out['_group_sum'] == pytest.approx(1.2) and out['group_logadj'] < 0       # over-round: own probability adjusted down
    future = copy.deepcopy(sib)
    future['b']['daily'][1][days > T] = 0.99
    assert F.cross_features('a', future, T)['_group_sum'] == pytest.approx(1.2)
    sib['b']['daily'] = (days[:1], np.array([0.4]))
    assert np.isnan(F.cross_features('a', sib, T)['group_logadj'])


def test_flow_ignores_trades_inside_the_publication_delay_and_after_the_decision():
    tape = {'t': np.array([T - 4000.0, T - 100.0, T - 30.0, T + 10.0]), 'side': np.array([1.0, 1.0, -1.0, -1.0]),
            'notional': np.array([10.0, 30.0, 1000.0, 1000.0])}
    out = F.flow_features(tape, T)
    assert out['ofi_1h'] == pytest.approx(1.0) and out['ofi_24h'] == pytest.approx(1.0)


# --- model ---------------------------------------------------------------------------------------------------------------
def synthetic_rows(n=4000, effect=0.0, seed=0):
    rng = np.random.default_rng(seed)
    p = rng.uniform(0.1, 0.9, n)
    mom = rng.normal(0, 1, n)
    q = EM.sigmoid(np.log(p / (1 - p)) + effect * mom)
    cols = {n_: np.full(n, np.nan) for n_ in F.PRICE_ANTI + F.PRICE_SYM + F.CROSS_ANTI}
    cols['mom_1h'] = mom
    return pl.DataFrame({'p': p, 'horizon': ['24h'] * n, 'domain': ['politics'] * n, 'event_id': [f'e{i}' for i in range(n)],
                         'y': (rng.uniform(size=n) < q).astype(float), **cols})


def test_without_information_the_model_stays_at_the_market_price():
    d = synthetic_rows(effect=0.0)
    m = EM.EM2.variant('EM2-MF-AX').fit(d, np.ones(d.height))
    ph, se = m.predict(d)
    assert np.median(np.abs(ph - d['p'].to_numpy())) < 0.015 and np.all(se >= 0)


def test_a_planted_momentum_effect_is_recovered_and_the_state_round_trips():
    d = synthetic_rows(effect=0.6)
    m = EM.EM2.variant('EM2-MF-A').fit(d, np.ones(d.height))
    coef = dict(zip(m.names(), m.beta))
    assert coef['mom_1h'] > 0.4
    again = EM.EM2.from_state(json.loads(json.dumps(m.state())))
    assert np.array_equal(again.predict(d)[0], m.predict(d)[0])


def test_training_excludes_late_outcomes_and_the_events_being_predicted():
    pool = pl.DataFrame({'event_id': ['a', 'b', 'c'], 'closed_ts': [1000, 1000, 10 * 86400], 't': [0, 0, 0]})
    got = W.training_rows(pool, 5 * 86400, ['b'], 2)
    assert got['event_id'].to_list() == ['a']


def test_crypto_is_split_by_scheduled_lifetime():
    assert D.domain_of('crypto', 0, 7 * 86400) == 'crypto_short'
    assert D.domain_of('crypto', 0, 30 * 86400) == 'crypto_long'
    assert RP.domain_of({'category': 'crypto', 'slug': 'will-x-reach-1-in-november-2026', 'end': RP.DAY0 + 3600}) == 'crypto_long'
    assert RP.domain_of({'category': 'crypto', 'slug': 'x-above-1-on-november-16-2026', 'end': RP.DAY0 + 3600}) == 'crypto_short'


# --- economics -------------------------------------------------------------------------------------------------------------
def test_closed_form_ceiling_equals_the_registered_bisection():
    rng = np.random.default_rng(3)
    for _ in range(300):
        p, se, rate, mult = rng.random(), rng.random() * 0.1, float(rng.choice([0.0, 0.01, 0.05])), float(rng.choice([1, 2]))
        a, b = price_ceiling(p, se, 1.0, rate, mult), float(EC.ceiling(p, se, rate, mult))
        assert (a is None and np.isnan(b)) or a == pytest.approx(b, abs=1e-9)


def l2_rows(y):
    return pl.DataFrame({'p': [0.8, 0.5], 'category': ['politics', 'politics'], 'horizon': ['24h', '24h'], 'p:M': [0.9, 0.5], 'se:M': [0.01, 0.01],
                         'y': y, 'cid': ['a', 'b'], 'event_id': ['a', 'b'], 'domain': ['politics'] * 2, 'period': ['P1'] * 2, 't': [0, 0],
                         'closed_ts': [9, 9], 'E': [9, 9]})


def test_the_l2_decision_never_depends_on_the_outcome():
    entry = np.array([0.8, 0.5])
    a = EC.decide(l2_rows([1.0, 0.0]), 'M', entry, 0.01, 1.0)
    b = EC.decide(l2_rows([0.0, 1.0]), 'M', entry, 0.01, 1.0)
    assert a['reason'].to_list() == b['reason'].to_list() == ['accepted', 'correction_smaller_than_half_spread']
    assert a['net'][0] > 0 > b['net'][0]


def test_l2_refuses_when_the_price_ran_past_the_ceiling_or_never_printed():
    rows = l2_rows([1.0, 1.0])
    assert EC.decide(rows, 'M', np.array([0.95, 0.5]), 0.01, 1.0)['reason'][0] == 'ask_above_ceiling_after_latency'
    assert EC.decide(rows, 'M', np.array([np.nan, 0.5]), 0.01, 1.0)['reason'][0] == 'no_price_after_latency'


# --- strategy and replay inputs -----------------------------------------------------------------------------------------
def fitted_state():
    d = synthetic_rows(n=800, effect=0.5)
    return EM.EM2.variant('EM2-MF-A').fit(d, np.ones(d.height)).state()


def pit(p, context):
    return PointInTimeInput('m', 'e', 'politics', '24h', float(T), p, {'A': QuoteView(p - 0.005, p + 0.005), 'B': QuoteView(0.99 - p, 1.01 - p)},
                            ('1', '2'), context)


def test_strategy_uses_history_and_refuses_the_future_and_the_unusable():
    s = EM2Strategy(fitted_state())
    history = {'m': grid(100, 300), 'h': grid(10, 3600), 'd': None}
    d = s.decide(pit(0.4, {'domain': 'politics', 'history': history}))
    assert d.invoked and 0 < d.predicted_probability_A < 1 and d.se > 0
    assert not s.decide(pit(0.99, {'domain': 'politics', 'history': history})).invoked
    assert not s.decide(pit(0.4, {})).invoked
    with pytest.raises(ValueError, match='after the decision'):
        feature_row({'m': grid(10, 300, end=T + 300)}, T)


def test_quote_grid_keeps_only_fresh_two_sided_quotes_known_at_the_sample():
    day_ms = RP.DAY0 * 1000
    rows = pl.DataFrame({'token_id': ['x'] * 3, 'ts': [day_ms, day_ms + 100_000, day_ms + 4_000_000], 'local_ts': [day_ms, day_ms + 100_000, day_ms + 4_000_000],
                         'bid': ['0.40', '0.50', '0'], 'ask': ['0.42', '0.52', '0.60'], 'bid_size': ['10', '10', '10'], 'ask_size': ['10', '10', '10']})
    g = RP.grid_from_rows(rows, ['x'])
    taus = (g['tau'].to_numpy() - RP.DAY0).tolist()
    assert taus == [0, 300, 600, 900]                                                    # the 100 s quote ages out after 900 s
    assert g.filter(pl.col('tau') == RP.DAY0)['bid'][0] == pytest.approx(0.40)           # the row received at +100 s is unknown at +0
    assert not g.filter(pl.col('tau') >= RP.DAY0 + 4200).height                          # a one-sided row removes the sample


def test_history_ends_at_the_decision():
    t = np.array([RP.DAY0 + k * 300 for k in range(30)])
    h = RP.history_at((t, np.linspace(0.3, 0.6, 30)), RP.DAY0 + 3000)
    assert h['m'][0].max() <= RP.DAY0 + 3000 and h['h'][0].max() <= RP.DAY0 + 3000 and h['d'] is None


# --- guards ----------------------------------------------------------------------------------------------------------------
def test_consumed_a2_reuse_is_explicit_ledgered_and_does_not_reopen_the_gate(tmp_cfg):
    d = tmp_cfg.path('data', 'processed', 'priceset_a2')
    d.mkdir(parents=True)
    pl.DataFrame({'cid': ['a'], 'y_first': [1], 'status': ['ok']}).write_parquet(d / 'outcomes_research.parquet')
    good = 'EXPLORATORY DEVELOPMENT test'
    with pytest.raises(G.A2Locked):                      # a fresh dataset cannot be spent this way
        G.read_outcomes_exploratory(tmp_cfg, good)
    G.consumed_path(tmp_cfg).parent.mkdir(parents=True, exist_ok=True)
    G.consumed_path(tmp_cfg).write_text('{}')
    with pytest.raises(G.A2Locked):
        G.read_outcomes_exploratory(tmp_cfg, 'confirmation')
    out = G.read_outcomes_exploratory(tmp_cfg, good)
    assert out['evidence_class'].to_list() == ['consumed_exploratory']
    assert len(G.exploratory_ledger_path(tmp_cfg).read_text().splitlines()) == 1
    with pytest.raises(G.A2Consumed):
        G.read_outcomes(tmp_cfg)


def test_editing_the_registered_body_is_refused(tmp_path):
    (tmp_path / 'config').mkdir()
    (tmp_path / 'experiments/manifests').mkdir(parents=True)
    text = (ROOT / R.FILE).read_text()
    (tmp_path / R.FILE).write_text(text)
    R.record(tmp_path)
    R.verify(tmp_path)
    (tmp_path / R.FILE).write_text(text.replace('feature_grid: [10, 30, 100, 300, 1000]', 'feature_grid: [1, 30, 100, 300, 1000]'))
    with pytest.raises(SystemExit):
        R.verify(tmp_path)


def test_the_committed_registration_matches_its_record():
    R.verify(ROOT)


def test_holdout_floor_is_two_days_before_the_sealed_window():
    from datetime import datetime, timezone
    assert D.HOLDOUT_FLOOR_TS == datetime(2026, 9, 29, tzinfo=timezone.utc).timestamp()
    for name in ('data.py', 'evaluate.py', 'economics.py', 'replay.py'):
        assert 'protected/priceset' not in (ROOT / 'src/appl/em2' / name).read_text().replace('data/protected/priceset is never read', '').replace(
            'nothing is read from data/protected/priceset', '')


def test_em2_makes_no_network_request():
    for path in (ROOT / 'src/appl/em2').glob('*.py'):
        text = path.read_text()
        assert not re.search(r'^\s*(from|import)\s+.*\b(httpx|requests|urllib|websockets)\b|ingestion\.(http|rpc|ws|vike)\b|ReadOnlyClient', text, re.M), path.name


def test_published_em2_reports_hold_no_market_or_token_identifier():
    """The repository is public and the quote provider licence forbids passing rows on."""
    for path in (ROOT / 'reports/em2').glob('*'):
        if path.suffix in ('.json', '.md', '.yaml'):
            text = path.read_text()
            assert not re.search(r'0x[0-9a-f]{40,}|\b\d{40,}\b', text), path.name
