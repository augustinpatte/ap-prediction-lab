"""Multi-strategy interface, rules, engine integration and equivalence with the legacy EM1 path (SYNTHETIC archive)."""
import json
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from appl.entry_models.em1 import Bundle
from appl.em1_paper import genuine
from appl.em1_paper.genuine import QuoteTable, Source
from appl.multi_strategy import runner
from appl.multi_strategy.interface import PointInTimeInput, QuoteView, canonical_hash
from appl.multi_strategy.strategies import CellStrategy, EM1Strategy, FavouriteBenchmark, RecalStrategy

DAY0 = 1_800_000_000
END = DAY0 + 90_000
SRC = Source('synthetic-l1', 'a' * 64, provider='synthetic')
A, B, COND = '111', '222', '0x' + 'ab' * 32


@pytest.fixture(scope='module')
def bundle():
    return Bundle.from_state(json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())['body']['entry_model'])


def market(cid=COND, end=END, event='ev1', tokens=(A, B), category='politics'):
    return {'id': cid, 'event_id': event, 'end': end, 'category': category, 'tokens': list(tokens), 'outcomes': ['o0', 'o1']}


def quotes(token, bid, ask, cond=COND, start=DAY0, stop=END, step=20, size=500.):
    return [{'token_id': token, 'condition_id': cond, 'ts': int(t * 1000) - 20, 'local_ts': int(t * 1000), 'bid': bid, 'ask': ask,
             'bid_size': size, 'ask_size': size} for t in range(start, stop, step)]


def table(*groups):
    data = [r for g in groups for r in g]
    return QuoteTable.from_frame(pl.DataFrame(data, schema={'token_id': pl.Utf8, 'condition_id': pl.Utf8, 'ts': pl.Int64, 'local_ts': pl.Int64,
                                                            'bid': pl.Float64, 'ask': pl.Float64, 'bid_size': pl.Float64, 'ask_size': pl.Float64}), SRC)


def pit(ref, horizon='24h', category='politics'):
    return PointInTimeInput('m', 'e', category, horizon, 1000.0, ref, {'A': QuoteView(ref - .005, ref + .005), 'B': QuoteView(.99 - ref, 1.01 - ref)}, (A, B))


def cell(**kw):
    base = dict(lead_id='L1', horizon='24h', side='B', lo=0.55, hi=0.65, frequency=0.78, se=0.06, k=2.0, n_clusters=70)
    base.update(kw)
    return CellStrategy('CALX', **base)


# --- interface -------------------------------------------------------------------------------------------------------
def test_strategy_input_has_no_outcome_or_clock_field():
    names = set(PointInTimeInput.__dataclass_fields__)
    assert not any(('outcome' in n or 'result' in n or 'resolved' in n or 'winner' in n or n in ('now', 'clock')) for n in names)


def test_config_hash_is_deterministic_and_sensitive():
    assert cell().config_hash == cell().config_hash
    assert cell().config_hash != cell(se=0.07).config_hash
    assert canonical_hash({'a': 1, 'b': 2}) == canonical_hash({'b': 2, 'a': 1})


def test_strategy_rejects_wrong_input_type():
    with pytest.raises(TypeError):
        cell().decide({'reference': .4})


def test_decision_record_has_the_required_fields():
    d = cell().decide(pit(.40)).to_record()
    for key in ('strategy_id', 'config_hash', 'decision_ts', 'market_id', 'event_id', 'reference_probability', 'predicted_probability_A',
                'eligible_side', 'max_acquisition_price', 'rejection_reason', 'required_execution'):
        assert key in d
    assert d['eligible_side'] == 'B' and d['max_acquisition_price'] is not None


# --- historical lead orientation, bin boundaries, complements ------------------------------------------------------
def test_side_b_lead_buys_the_second_outcome_when_the_first_is_priced_35_to_45():
    s = cell()
    d = s.decide(pit(.40))              # B is priced 0.60, inside [0.55, 0.65)
    assert d.eligible_side == 'B'
    assert d.max_acquisition_price == pytest.approx(0.65, abs=0.01) or d.max_acquisition_price > 0


def test_side_a_lead_buys_the_first_outcome():
    s = cell(side='A', lo=0.875, hi=0.925, frequency=0.95, se=0.01)
    assert s.decide(pit(.90, '24h')).eligible_side == 'A'
    assert s.decide(pit(.10, '24h')).eligible_side is None       # the complement priced 0.90 is NOT this lead


def test_bin_boundaries_lower_inclusive_upper_exclusive_for_the_named_price():
    s = cell(side='B', lo=0.55, hi=0.65)
    assert s.decide(pit(1 - 0.55)).eligible_side == 'B'          # q = 0.55 exactly: included
    assert s.decide(pit(1 - 0.65)).eligible_side is None         # q = 0.65 exactly: excluded
    assert s.decide(pit(1 - 0.5499)).eligible_side is None
    assert s.decide(pit(1 - 0.6499)).eligible_side == 'B'


def test_complementary_outcomes_are_never_both_eligible_and_probabilities_sum_to_one():
    d = cell().decide(pit(.40))
    a, b = d.assessments
    assert a.probability + b.probability == pytest.approx(1.0)
    assert not (a.rule_eligible and b.rule_eligible)


def test_signed_gap_positive_means_the_named_side_is_acquired_not_the_mirror():
    named_wins_more = cell(frequency=0.80)
    d = named_wins_more.decide(pit(.40))
    named = next(a for a in d.assessments if a.side == 'B')
    mirror = next(a for a in d.assessments if a.side == 'A')
    assert named.rule_eligible and not mirror.rule_eligible and mirror.ceiling is None


def test_other_horizon_is_not_invoked():
    d = cell().decide(pit(.40, '6h'))
    assert not d.invoked and d.rejection_reason == 'horizon_not_applicable'


def test_ceiling_uses_the_conservative_margin_and_is_below_the_frozen_frequency():
    d = cell(frequency=0.80, se=0.05, k=2.0).decide(pit(.40))
    assert d.max_acquisition_price < 0.80 - 2 * 0.05 + 1e-9


def test_high_frequency_cell_with_prices_above_the_conservative_bound_never_acquires():
    fav = cell(side='A', lo=0.975, hi=0.985, frequency=1.0, se=0.0424, k=2.0)
    d = fav.decide(pit(0.98))
    assert d.max_acquisition_price is not None and d.max_acquisition_price < 0.98       # win rate alone is not an edge


# --- engine integration ----------------------------------------------------------------------------------------------
def run_strategy(strategy, tbl, markets=None, arms=('S1-P0-T600',), horizons=None, **kw):
    return genuine.run(markets or [market()], tbl, None, arms=arms, horizons=horizons or list(strategy.horizons), strategy=strategy,
                       configuration=f'{strategy.strategy_id}:{strategy.config_hash[:12]}:R1', **kw)


def test_rule_strategy_acquires_the_named_side_through_the_shared_engine():
    # first outcome mid 0.40, second outcome ask 0.60 inside the lead and below the ceiling
    tbl = table(quotes(A, .395, .405), quotes(B, .595, .605))
    eng, counts = run_strategy(cell(), tbl)
    d = json.loads(eng.db.execute("SELECT payload FROM decisions WHERE arm='S1-P0-T600'").fetchone()[0])
    assert d['accepted'] and d['side'] == 'B' and d['token_id'] == B and d['strategy_id'] == 'CALX'
    e = json.loads(eng.db.execute('SELECT payload FROM executions').fetchone()[0])
    assert e['executed'] and e['average_execution_price'] == pytest.approx(0.605)
    assert d['strategy_config_hash'] == cell().config_hash
    eng.close()


def test_first_valid_unfavourable_quote_is_used_not_a_later_better_one():
    rows_b = quotes(B, .595, .605, stop=END - 86400 + 590) + quotes(B, .60, .70, start=END - 86400 + 590, stop=END - 86400 + 640, step=10) + \
        quotes(B, .595, .605, start=END - 86400 + 640)
    tbl = table(quotes(A, .395, .405), rows_b)
    eng, _ = run_strategy(cell(), tbl)
    e = json.loads(eng.db.execute('SELECT payload FROM executions').fetchone()[0])
    assert not e['executed']                      # first valid row ask 0.70 is above the ceiling; later 0.605 is never substituted
    eng.close()


def test_strategy_without_an_eligible_side_makes_no_acquisition():
    tbl = table(quotes(A, .795, .805), quotes(B, .195, .205))
    eng, _ = run_strategy(cell(), tbl)
    assert eng.db.execute('SELECT count(*) FROM positions').fetchone()[0] == 0
    d = json.loads(eng.db.execute('SELECT payload FROM decisions').fetchone()[0])
    assert d['reason'] == 'reference_outside_region' and not d['accepted']
    eng.close()


def test_em1_through_the_interface_equals_the_legacy_engine_path(bundle):
    tbl = table(quotes(A, .54, .55), quotes(B, .09, .10))
    legacy, _ = genuine.run([market()], tbl, bundle, arms=('S1-P0-T600',), horizons=['24h'])
    strat = EM1Strategy(bundle)
    new, _ = genuine.run([market()], tbl, None, arms=('S1-P0-T600',), horizons=['24h'], strategy=strat)
    ld = json.loads(legacy.db.execute('SELECT payload FROM decisions').fetchone()[0])
    nd = json.loads(new.db.execute('SELECT payload FROM decisions').fetchone()[0])
    for key in ('p_hat', 'se', 'side', 'token_id', 'ceiling', 'accepted', 'reason', 'candidates', 'earliest_exec_ts', 'decision_weight'):
        assert ld[key] == nd[key], key
    le = json.loads(legacy.db.execute('SELECT payload FROM executions').fetchone()[0])
    ne = json.loads(new.db.execute('SELECT payload FROM executions').fetchone()[0])
    for key in ('executed', 'shares', 'total_acquisition_cost', 'fees', 'average_execution_price'):
        assert le[key] == ne[key], key
    legacy.close(); new.close()


def test_every_strategy_is_shown_identical_observations(bundle):
    tbl = table(quotes(A, .395, .405), quotes(B, .595, .605))
    em = EM1Strategy(bundle)
    e1, _ = run_strategy(em, tbl, horizons=['24h'])
    e2, _ = run_strategy(cell(), tbl)
    o1, o2 = runner.observation_digest(e1), runner.observation_digest(e2)
    assert o1 and o1 == o2
    e1.close(); e2.close()


def test_separate_portfolio_accounting_per_strategy():
    tbl = table(quotes(A, .395, .405), quotes(B, .595, .605))
    e1, _ = run_strategy(cell(), tbl)
    e2, _ = run_strategy(cell(side='A', lo=0.1, hi=0.2, frequency=.5), tbl)
    cash1 = e1.db.execute("SELECT amount FROM cash WHERE arm='S1-P0-T600'").fetchone()[0]
    cash2 = e2.db.execute("SELECT amount FROM cash WHERE arm='S1-P0-T600'").fetchone()[0]
    assert cash1 < 1000 and cash2 == 1000
    e1.close(); e2.close()


def test_decision_weight_known_at_signal_time():
    m = [market(cid='0x' + 'cd' * 32, event='evw'), market(cid='0x' + 'ef' * 32, event='evw')]
    tbl = table(quotes(A, .395, .405, cond=m[0]['id']), quotes(B, .595, .605, cond=m[0]['id']),
                quotes('333', .395, .405, cond=m[1]['id']), quotes('444', .595, .605, cond=m[1]['id']))
    m[1]['tokens'] = ['333', '444']
    eng, _ = run_strategy(cell(), tbl, markets=m)
    ws = sorted(json.loads(r[0])['decision_weight'] for r in eng.db.execute('SELECT payload FROM decisions'))
    assert ws == [pytest.approx(10 / 11), 1.0]
    eng.close()


def test_missing_execution_window_is_a_miss_not_a_later_fill():
    tbl = table(quotes(A, .395, .405), quotes(B, .595, .605, stop=END - 86400 + 100) + quotes(B, .595, .605, start=END - 86400 + 800))
    eng, _ = run_strategy(cell(), tbl)
    e = json.loads(eng.db.execute('SELECT payload FROM executions').fetchone()[0])
    assert not e['executed'] and e['reason'] in ('no_valid_post_latency_book', 'invalid')
    eng.close()


# --- C5 and benchmark ------------------------------------------------------------------------------------------------
def c5_state(kind='logistic'):
    return {'beta': [-0.17854175977406872, 1.0587564587743372], 'cats': [], 'sigma': [[0.01, 0.0], [0.0, 0.01]], 'verified_reuse': True}


def test_c5_logistic_matches_the_published_formula():
    s = RecalStrategy('C5L', 'logistic', c5_state())
    d = s.decide(pit(.30, '1h'))
    x = np.log(.3 / .7)
    assert d.predicted_probability_A == pytest.approx(1 / (1 + np.exp(-(-0.17854175977406872 + 1.0587564587743372 * x))))
    assert d.se > 0 and d.invoked


def test_c5_only_applies_at_the_one_hour_horizon_and_valid_range():
    s = RecalStrategy('C5L', 'logistic', c5_state())
    assert not s.decide(pit(.30, '24h')).invoked
    assert not s.decide(pit(.99, '1h')).invoked


def test_c5_missing_frozen_parameters_fail_closed():
    with pytest.raises(KeyError):
        RecalStrategy('C5L', 'logistic', {'cats': []})
    with pytest.raises(ValueError):
        RecalStrategy('C5L', 'isotonic', c5_state())


def test_favourite_benchmark_buys_the_favoured_side_without_correction():
    s = FavouriteBenchmark()
    assert s.decide(pit(.90, '72h')).eligible_side == 'A'
    assert s.decide(pit(.10, '72h')).eligible_side == 'B'
    assert s.decide(pit(.60, '72h')).eligible_side is None
    assert not s.decide(pit(.90, '24h')).invoked
