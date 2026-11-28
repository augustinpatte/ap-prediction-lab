"""V3.1 regression tests for wallet accounting (audit findings 6, 7, 8 and the maker/taker, duplicate and ordering requirements)."""
import numpy as np
import pytest

from appl.v31 import wallet_metrics as W
from appl.wallet_accounting import ledger as L


def row(w, side, tok, size, price, ts, tx="t", cond="c"):
    return {"proxy_wallet": w, "side": side, "token_id": tok, "size": size, "price": price, "timestamp": ts, "transaction_hash": tx, "condition_id": cond}


def f(side, tok, size, price, ts, tx="x", role="taker"):
    return {"side": side, "token_id": tok, "size": size, "price": price, "ts": ts, "role": role, "tx": tx, "condition_id": "c"}


def test_signed_median_hides_errors_that_the_absolute_metric_exposes():
    """Audit finding 6. Two wallets are 50 percent too high and 50 percent too low: V3's metric reported 0."""
    ref = [100.0, 100.0, 100.0]
    rep = [150.0, 50.0, 100.0]
    m = W.error_metrics(rep, ref)["relative_error"]
    assert m["median_signed"] == pytest.approx(0.0)                    # what V3 reported
    assert m["mean_absolute"] == pytest.approx(1 / 3) and m["max_absolute"] == pytest.approx(0.5)
    two = W.error_metrics([150.0, 50.0], [100.0, 100.0])["relative_error"]
    assert two["median_signed"] == pytest.approx(0.0) and two["median_absolute"] == pytest.approx(0.5)


def test_hand_calculated_metrics():
    ref = [100.0, 200.0, 50.0, 400.0]
    rep = [101.0, 190.0, 50.0, 480.0]           # errors +1 %, -5 %, 0, +20 %
    m = W.error_metrics(rep, ref)
    r = m["relative_error"]
    assert r["median_absolute"] == pytest.approx(0.03) and r["mean_absolute"] == pytest.approx((0.01 + 0.05 + 0 + 0.20) / 4)
    assert r["p90_absolute"] == pytest.approx(np.quantile([0.01, 0.05, 0.0, 0.20], 0.9))
    assert m["share_within"]["1pct_or_1usd"] == pytest.approx(2 / 4)       # only the +1 % and the exact account (hand count)
    assert m["share_within"]["5pct_or_1usd"] == pytest.approx(3 / 4)       # the -5 % account joins at the 5 % tolerance
    assert m["absolute_dollar_difference"]["max"] == pytest.approx(80.0) and m["absolute_dollar_difference"]["sum_signed"] == pytest.approx(1 - 10 + 0 + 80)


def test_near_zero_references_are_reported_separately_and_never_enter_the_relative_metric():
    m = W.error_metrics([0.7, 105.0], [0.2, 100.0])           # 250 % on a 20 cent reference would dominate
    assert m["n_relative"] == 1 and m["n_near_zero_reference"] == 1
    assert m["relative_error"]["max_absolute"] == pytest.approx(0.05)
    assert m["near_zero_reference_accounts"]["max_abs_diff_usd"] == pytest.approx(0.5)


def test_all_near_zero_gives_no_relative_metric_instead_of_a_misleading_one():
    m = W.error_metrics([0.5], [0.1])
    assert m["relative_error"] is None and m["near_zero_reference_accounts"]["share_within_1usd"] == 1.0


def test_roles_are_labelled_as_inferred_and_identical_twins_are_flagged_ambiguous():
    taker = [row("T", "BUY", "y", 5.0, 0.5, 1, tx="d")]
    allr = [row("T", "BUY", "y", 5.0, 0.5, 1, tx="d")] * 2 + [row("M", "SELL", "y", 3.0, 0.5, 1, tx="d")]
    out = L.assign_roles(allr, taker)
    assert all(r["role_source"].startswith("inferred") for r in out)
    assert [r["role_ambiguous"] for r in out] == [True, True, False]       # which twin is the taker cannot be known
    assert [r["role"] for r in out].count("taker") == 1                    # but there is exactly one: rows are counted, never merged


def test_two_identical_fills_in_one_transaction_stay_two_fills():
    rows = L.assign_roles([row("T", "BUY", "y", 5.0, 0.5, 1, tx="d")] * 2, [row("T", "BUY", "y", 5.0, 0.5, 1, tx="d"), row("T", "BUY", "y", 5.0, 0.5, 1, tx="d")])
    assert len(rows) == 2 and L.unique_executions(rows).height == 2        # two real executions, not one deduplicated row


def test_same_second_buy_and_sell_make_the_result_an_interval_not_a_number():
    # one second resolution: a BUY and a SELL of the same token in the same second, order unknowable
    fills = [f("BUY", "y", 10, 0.40, 5, "a"), f("SELL", "y", 10, 0.60, 5, "b")]
    sells_first = L.replay(fills, fee_rate=0.0, tie_order="sells_first")
    buys_first = L.replay(fills, fee_rate=0.0, tie_order="buys_first")
    assert sells_first["short_beyond_observed_shares"] == pytest.approx(10)    # the sell looks like a short sale of unobserved inventory
    assert buys_first["short_beyond_observed_shares"] == pytest.approx(0) and buys_first["realized_pnl_observed"] == pytest.approx(2.0)
    b = L.replay_bounds(fills, fee_rate=0.0)
    assert b["ambiguous_token_second_groups"] == 1 and b["width"] == pytest.approx(2.0)
    assert b["realized_low"] == pytest.approx(0.0) and b["realized_high"] == pytest.approx(2.0)


def test_unambiguous_history_has_zero_width():
    fills = [f("BUY", "y", 10, 0.40, 1), f("SELL", "y", 10, 0.60, 2)]
    assert L.replay_bounds(fills, fee_rate=0.0)["width"] == 0 and L.replay_bounds(fills, fee_rate=0.0)["ambiguous_token_second_groups"] == 0


def test_missing_initial_inventory_is_flagged_and_excluded_not_invented():
    r = L.replay([f("SELL", "y", 20, 0.9, 1)], fee_rate=0.0)               # wallet sells shares it never bought in the window
    assert r["short_beyond_observed_shares"] == pytest.approx(20) and r["realized_pnl_observed"] == 0.0


def test_truncated_history_is_never_labelled_complete():
    doc = {"trades_all": [{"timestamp": 100, "condition_id": "c1"}], "trades_taker": [], "activity": [], "positions_closed": [],
           "truncated": {"trades_all": True, "trades_taker": False, "positions": False, "activity": False}}
    h = W.history_coverage(doc)
    assert h["history_complete"] is False and h["starting_inventory_status"].startswith("UNKNOWN")
    ok = dict(doc, truncated={"trades_all": False, "trades_taker": False, "positions": False, "activity": False})
    assert W.history_coverage(ok)["history_complete"] is True
    assert "not_observable" in h["transfer_coverage"]


def test_token_level_reconciliation_counts_positions_that_began_before_the_window():
    class P:
        def __init__(self, c, r): self.bought_cost, self.realized = c, r
    pos = {"a": P(10.0, 2.0), "b": P(20.0, -1.0)}
    api = [{"token_id": "a", "first_entry_at": 200, "entry_cost_usdc": 10.0, "realized_pnl": 2.0},
           {"token_id": "b", "first_entry_at": 50, "entry_cost_usdc": 99.0, "realized_pnl": 5.0},   # started before the window start 100
           {"token_id": "z", "first_entry_at": 300, "entry_cost_usdc": 1.0, "realized_pnl": 0.0}]    # no replay token
    r = W.token_position_reconciliation(pos, api, min_window_start=100)
    assert r["positions_compared"] == 1 and r["positions_started_before_window_not_comparable"] == 1 and r["api_positions_with_no_replay_token"] == 1
