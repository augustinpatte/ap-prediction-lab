import pytest

from appl.wallet_accounting import ledger as L


def row(w, side, tok, size, price, ts, tx="t", cond="c", role=None):
    r = {"proxy_wallet": w, "side": side, "token_id": tok, "size": size, "price": price, "timestamp": ts,
         "transaction_hash": tx, "condition_id": cond}
    if role:
        r["role"] = role
    return r


def f(side, tok, size, price, ts, role="taker"):
    return {"side": side, "token_id": tok, "size": size, "price": price, "ts": ts, "role": role, "tx": f"x{ts}", "condition_id": "c"}


def test_roles_are_recovered_by_multiset_matching_and_identical_rows_are_counted_not_merged():
    taker = [row("T", "SELL", "yes", 100.0, 0.6, 5, tx="a")]
    allr = [row("T", "SELL", "yes", 100.0, 0.6, 5, tx="a"), row("M1", "BUY", "yes", 60.0, 0.6, 5, tx="a"),
            row("M2", "BUY", "yes", 40.0, 0.6, 5, tx="a")]
    out = L.assign_roles(allr, taker)
    assert [r["role"] for r in out] == ["taker", "maker", "maker"] and out[0]["_unmatched_taker_rows"] == 0
    dup = L.assign_roles([row("T", "BUY", "y", 5.0, 0.5, 1, tx="d")] * 2, [row("T", "BUY", "y", 5.0, 0.5, 1, tx="d")])
    assert [r["role"] for r in dup] == ["taker", "maker"]


def test_transaction_balance_direct_and_complementary_matching():
    rows = L.assign_roles(
        [row("T", "SELL", "yes", 1000.0, 0.999, 1, "a"), row("M1", "BUY", "yes", 255.68, 0.999, 1, "a"), row("M2", "SELL", "no", 744.32, 0.001, 1, "a")],
        [row("T", "SELL", "yes", 1000.0, 0.999, 1, "a")])
    r = L.reconcile_transactions(rows)
    assert r["balanced"] == 1 and r["unbalanced"] == 0
    bad = L.assign_roles([row("T", "SELL", "yes", 10.0, 0.5, 1, "b"), row("M", "BUY", "yes", 3.0, 0.5, 1, "b")], [row("T", "SELL", "yes", 10.0, 0.5, 1, "b")])
    assert L.reconcile_transactions(bad)["unbalanced"] == 1


def test_volume_is_counted_once_not_twice():
    rows = L.assign_roles([row("T", "BUY", "y", 100.0, 0.5, 1, "a"), row("M", "SELL", "y", 100.0, 0.5, 1, "a")],
                          [row("T", "BUY", "y", 100.0, 0.5, 1, "a")])
    ex = L.unique_executions(rows)
    assert ex.height == 1 and ex["size"].sum() == 100.0 and L.wallet_fills(rows).height == 2


def test_average_cost_partial_close_and_settlement():
    fills = [f("BUY", "y", 100, 0.40, 1), f("BUY", "y", 100, 0.60, 2), f("SELL", "y", 50, 0.70, 3)]
    r = L.replay(fills, fee_rate=0.0)
    assert r["realized_pnl_observed"] == pytest.approx(50 * (0.70 - 0.50)) and r["positions"]["y"].shares == pytest.approx(150)
    r2 = L.replay(fills, settlements={"y": 1.0}, resolved_ts={"y": 10}, fee_rate=0.0)
    assert r2["realized_pnl_observed"] == pytest.approx(10 + 150 * 1.0 - 75.0) and r2["positions"]["y"].shares == 0


def test_selling_more_than_observed_inventory_is_flagged_not_invented():
    r = L.replay([f("BUY", "y", 10, 0.5, 1), f("SELL", "y", 30, 0.9, 2)], fee_rate=0.0)
    assert r["short_beyond_observed_shares"] == pytest.approx(20)
    assert r["realized_pnl_observed"] == pytest.approx(10 * (0.9 - 0.5))       # only the observed 10 shares count
    c = L.completeness([f("BUY", "y", 10, .5, 1)], truncated=False, replay_result=r, uses_split_merge=False)
    assert c["parts"]["inventory_consistent"] == 0.0 and c["score"] < 1.0


def test_point_in_time_replay_ignores_the_future_and_unresolved_settlements():
    fills = [f("BUY", "y", 100, 0.5, 1), f("SELL", "y", 100, 0.9, 50)]
    early = L.replay(fills, until_ts=10, fee_rate=0.0)
    assert early["realized_pnl_observed"] == 0 and early["positions"]["y"].shares == 100       # sale at ts 50 not yet seen
    pit = L.replay([f("BUY", "y", 100, 0.5, 1)], settlements={"y": 1.0}, resolved_ts={"y": 100}, until_ts=10, fee_rate=0.0)
    assert pit["realized_pnl_observed"] == 0                                                       # resolved at 100 > 10
    late = L.replay([f("BUY", "y", 100, 0.5, 1)], settlements={"y": 1.0}, resolved_ts={"y": 100}, until_ts=200, fee_rate=0.0)
    assert late["realized_pnl_observed"] == pytest.approx(50)


def test_only_taker_fills_pay_a_fee_and_makers_pay_none():
    r = L.replay([f("BUY", "y", 100, 0.5, 1, "taker"), f("BUY", "y", 100, 0.5, 2, "maker")], fee_rate=0.05)
    assert r["fees_taker"] == pytest.approx(100 * 0.05 * 0.25)
