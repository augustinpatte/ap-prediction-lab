import pytest

from appl.portfolio.mtm import Ledger, Quote, liquidation_value


def test_liquidation_walks_the_bid_ladder_and_values_undisplayed_shares_at_zero():
    q = Quote([0.50, 0.45], [20, 100])
    v, sold = liquidation_value(q, 50, fee_rate=0.0)
    assert sold == 50 and v == pytest.approx(20 * 0.50 + 30 * 0.45)
    v, sold = liquidation_value(Quote([0.5], [10]), 50, 0.0)
    assert sold == 10 and v == pytest.approx(5.0)       # only displayed depth is liquid
    assert liquidation_value(None, 50, 0.0) == (0.0, 0.0)


def test_settlement_only_drawdown_misses_a_deep_mark_to_market_loss_that_later_recovers():
    """The audit defect: buy at 0.60, price collapses to 0.30, then the contract wins."""
    L = Ledger(1000.0, fee_rate=0.0)
    assert L.open(0, "p", "e", "x", shares=100.0, notional=60.0, fee=0.0)
    path = {1: 0.58, 2: 0.30, 3: 0.40}
    for t, bid in path.items():
        L.mark(t, lambda pid, ts, b=bid: Quote([b], [1000], [b + 0.02], [1000]))
    L.settle(4, "p", 1.0)
    L.mark(4, lambda pid, ts: None)
    s = L.summary()
    assert s["max_drawdown_usd_settled_equity"] == pytest.approx(0.0)
    assert s["max_drawdown_usd_executable_equity"] == pytest.approx(30.0, abs=1e-6)     # 60 paid, worth 30
    assert s["final_executable_equity"] == pytest.approx(1040.0)


def test_executable_drawdown_is_never_better_than_theoretical_when_depth_is_thin():
    L = Ledger(1000.0, fee_rate=0.0)
    L.open(0, "p", "e", "x", 100.0, 60.0, 0.0)
    L.mark(1, lambda pid, ts: Quote([0.55], [10], [0.60], [10]))        # only 10 shares of bid depth
    s = L.summary()
    assert s["max_drawdown_usd_executable_equity"] >= s["max_drawdown_usd_theoretical_equity"]


def test_no_leverage_and_missing_quotes_are_carried_forward_and_flagged():
    L = Ledger(100.0, fee_rate=0.0)
    assert not L.open(0, "big", "e", "x", 500.0, 300.0, 0.0) and L.refused_no_cash == 1
    L.open(0, "p", "e", "x", 100.0, 60.0, 0.0)
    L.mark(1, lambda pid, ts: Quote([0.50], [1000], [0.52], [1000]))
    row = L.mark(2, lambda pid, ts: None)
    assert row["stale_marks"] == 1 and row["executable_equity"] == pytest.approx(40 + 50)


def test_partial_close_realizes_pro_rata_cost_basis():
    L = Ledger(1000.0, fee_rate=0.0)
    L.open(0, "p", "e", "x", 100.0, 60.0, 0.0)
    pnl = L.close(1, "p", 50.0, proceeds_net=35.0)
    assert pnl == pytest.approx(35.0 - 30.0) and L.pos["p"].shares == pytest.approx(50.0)
