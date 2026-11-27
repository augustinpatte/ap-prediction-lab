"""Audit defect H: stale prices, unavailable depth, partial fills, price limits, timestamp ordering."""
import numpy as np
import pytest

from appl.execution_simulation import evidence
from appl.execution_simulation.orders import (FILLED, PARTIAL, REJECTED, OrderSpec, first_snapshot_index, simulate_buy)

SPEC = OrderSpec(decision_ts_ms=10_000, stake_usd=50.0, price_ceiling=0.62, latency_ms=2000)


def test_book_before_decision_plus_latency_is_a_causality_error_not_a_fill():
    with pytest.raises(AssertionError, match="causality"):
        simulate_buy(SPEC, 11_999, [0.5], [100], [0.55], [100])      # stamped 1 ms before decision + latency
    f = simulate_buy(SPEC, 12_000, [0.5], [100], [0.55], [100])
    assert f.status == FILLED


def test_stale_book_beyond_max_wait_is_rejected():
    f = simulate_buy(SPEC, 12_000 + 300_001, [0.5], [100], [0.55], [100])
    assert f.status == REJECTED and f.reason == "no_book_in_time"


def test_unavailable_depth_is_rejected_not_assumed():
    assert simulate_buy(SPEC, 12_000, [0.5], [100], [], []).reason == "no_depth"
    assert simulate_buy(SPEC, 12_000, [0.5], [100], [0.55], [0]).reason == "no_depth"


def test_price_ceiling_rejects_when_ask_is_above_and_never_fills_at_an_older_price():
    f = simulate_buy(SPEC, 12_000, [0.60], [100], [0.63], [1000])
    assert f.status == REJECTED and f.reason == "ask_above_ceiling" and f.shares == 0


def test_walk_stops_at_ceiling_and_fill_is_partial():
    # 40 shares at 0.60, then 0.70 which is above the ceiling: only 40 shares, cost 24 of a 50 stake
    spec = OrderSpec(decision_ts_ms=0, stake_usd=50.0, price_ceiling=0.62, latency_ms=1, min_fill_fraction=0.3)
    f = simulate_buy(spec, 1, [0.58], [10], [0.60, 0.70], [40, 500])
    assert f.status == PARTIAL and f.shares == pytest.approx(40) and f.avg_price == pytest.approx(0.60)
    assert f.avg_price <= spec.price_ceiling


def test_levels_above_the_ceiling_are_never_taken_even_if_the_average_would_stay_below_it():
    # marginal rule: a share priced above the model value has negative EV on its own
    spec = OrderSpec(decision_ts_ms=0, stake_usd=1000.0, price_ceiling=0.605, latency_ms=1, min_fill_fraction=0.0, min_shares=1)
    f = simulate_buy(spec, 1, [0.58], [10], [0.60, 0.61], [100, 10_000])
    assert f.shares == pytest.approx(100) and f.avg_price == pytest.approx(0.60) and f.status == PARTIAL


def test_thin_book_below_minimum_fill_fraction_is_rejected():
    f = simulate_buy(SPEC, 12_000, [0.5], [100], [0.55], [10])       # 10 shares = $5.5 of a $50 stake
    assert f.status == REJECTED and f.reason in ("insufficient_depth", "below_min_size")


def test_crossed_and_wide_books_are_rejected():
    assert simulate_buy(SPEC, 12_000, [0.60], [10], [0.55], [100]).reason == "crossed_book"
    assert simulate_buy(SPEC, 12_000, [0.30], [10], [0.55], [100]).reason == "spread_too_wide"


def test_unsorted_ask_ladder_is_sorted_before_walking():
    f = simulate_buy(SPEC, 12_000, [0.5], [100], [0.60, 0.55], [1000, 1000])
    assert f.best_ask == 0.55 and f.avg_price == pytest.approx(0.55)


def test_first_snapshot_ignores_input_order_and_picks_first_at_or_after():
    ts = np.array([20_000, 5_000, 12_000, 30_000])
    assert ts[first_snapshot_index(ts, SPEC)] == 12_000
    assert first_snapshot_index(np.array([5_000, 6_000]), SPEC) is None


def test_fee_is_charged_on_the_executed_average_price():
    f = simulate_buy(OrderSpec(decision_ts_ms=0, stake_usd=55.0, price_ceiling=0.9, latency_ms=1, fee_rate=0.05),
                     1, [0.5], [10], [0.55], [1000])
    assert f.fee == pytest.approx(f.shares * 0.05 * 0.55 * 0.45) and f.cost_usd == pytest.approx(55.0 + f.fee)


def test_trade_only_evidence_can_never_support_an_execution_claim():
    assert not evidence.supports_execution_claim(evidence.L2)
    assert evidence.supports_execution_claim(evidence.L3)
    assert evidence.weakest(evidence.L3, evidence.L2) == evidence.L2
