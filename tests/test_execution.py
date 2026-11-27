import numpy as np
import polars as pl
import pytest

from appl.backtesting.engine import (RiskLimits, Signal, max_drawdown, portfolio_metrics, run_portfolio,
                                     settle_value)
from appl.execution_simulation.fees import fee_per_share, taker_fee
from appl.execution_simulation.fills import (CROSSED, LIMIT, MIN_SIZE, NO_BOOK, OK, SPREAD, BookStore, ExecParams,
                                             execution_table, simulate_one, walk_book)
from appl.normalization.schema import OBS_SCHEMA


def make_obs(rows):
    """rows: (t_ms, bids[(px,sz)], asks[(px,sz)])"""
    data = []
    for t, bids, asks in rows:
        bid, ask = bids[0][0], asks[0][0]
        data.append(("m", t, bid, ask, sum(s for _, s in bids), sum(s for _, s in asks), bid >= ask,
                     [p for p, _ in bids], [s for _, s in bids], [p for p, _ in asks], [s for _, s in asks]))
    cols = list(zip(*data))
    return pl.DataFrame({k: pl.Series(k, list(c), dtype=t) for (k, t), c in zip(OBS_SCHEMA.items(), cols)})


STORE_ROWS = [(1000, [(0.48, 100)], [(0.50, 100)]),          # pre-trade book of the signal at t=1000
              (4000, [(0.57, 100)], [(0.60, 30), (0.62, 100)])]  # book after the whale consumed 0.50


def test_fee_formula_matches_documented_example():
    assert taker_fee(100, 0.5, 0.07) == pytest.approx(1.75)
    assert fee_per_share(0.9, 0.05) == pytest.approx(0.0045)
    assert taker_fee(100, 0.5, 0.07, multiplier=2) == pytest.approx(3.5)
    with pytest.raises(ValueError):
        taker_fee(1, 1.2, 0.05)


def test_walk_book_respects_limit_depth_and_liquidity_factor():
    shares, cost = walk_book([0.60, 0.62, 0.70], [30, 100, 100], 100.0, 0.65, 1.0)
    assert shares == pytest.approx(130) and cost == pytest.approx(30 * .6 + 100 * .62)   # partial: limit
    shares, cost = walk_book([0.60, 0.62], [30, 100], 25.0, 0.65, 1.0)
    assert cost == pytest.approx(25.0)
    half, _ = walk_book([0.60], [30], 100.0, 0.65, 0.5)
    assert half == pytest.approx(15)
    assert walk_book([0.60], [30], 100.0, 0.55, 1.0) == (0.0, 0.0)


def test_never_fills_on_the_stale_pre_trade_book():
    """Regression for the main bias of this data: the last known book after a large order is still
    its PRE-trade book. A causal fill must use the first observation after decision time."""
    store = BookStore(make_obs(STORE_ROWS))
    p = ExecParams(latency_seconds=0.5, limit_offset=0.5)
    i = int(store.first_at_or_after("m", np.array([1500]))[0])
    status, shares, cost = simulate_one(store, "m", i, 1500, 1, 0.99, p)
    assert status == OK and cost / shares >= 0.60
    with pytest.raises(AssertionError, match="causality"):
        simulate_one(store, "m", 0, 1500, 1, 0.99, p)


def test_rejections():
    store = BookStore(make_obs(STORE_ROWS))
    p = ExecParams(latency_seconds=1)
    assert simulate_one(store, "m", 2, 9000, 1, 0.99, p)[0] == NO_BOOK
    assert simulate_one(store, "m", 1, 2000, 1, 0.55, p)[0] == LIMIT
    assert simulate_one(store, "m", 1, 2000, 1, 0.99, ExecParams(max_wait_seconds=1))[0] == NO_BOOK
    assert simulate_one(store, "m", 1, 2000, 1, 0.99, ExecParams(max_spread=0.01))[0] == SPREAD
    assert simulate_one(store, "m", 1, 2000, 1, 0.99, ExecParams(stake_usd=1.0))[0] == MIN_SIZE
    crossed = BookStore(make_obs([(5000, [(0.61, 10)], [(0.60, 10)])]))
    assert simulate_one(crossed, "m", 0, 2000, 1, 0.99, p)[0] == CROSSED


def test_buying_no_walks_the_yes_bids():
    store = BookStore(make_obs(STORE_ROWS))
    status, shares, cost = simulate_one(store, "m", 1, 2000, -1, 0.99, ExecParams(stake_usd=10))
    assert status == OK and cost / shares == pytest.approx(1 - 0.57)


def test_vectorized_table_agrees_with_single_simulation_and_is_causal():
    store = BookStore(make_obs(STORE_ROWS))
    feats = pl.DataFrame({"row": [0], "market_id": ["m"], "t_ms": [1000], "last_px": [0.58]})
    ex = execution_table(feats, store, ExecParams(latency_seconds=2))
    assert ex["exec_t"][0] == 4000 >= 1000 + 2000
    status, shares, cost = simulate_one(store, "m", 1, 3000, 1, 0.63, ExecParams(latency_seconds=2))
    assert ex["status_yes"][0] == status == OK
    assert ex["fill_yes"][0] == pytest.approx(cost / shares)


def test_yes_and_no_settlement():
    assert settle_value(10, 1, 1) == 10 and settle_value(10, 1, 0) == 0
    assert settle_value(10, -1, 0) == 10 and settle_value(10, -1, 1) == 0
    with pytest.raises(ValueError):
        settle_value(10, 0, 1)


def test_drawdown():
    assert max_drawdown([100, 120, 90, 110, 80]) == (40.0, pytest.approx(40 / 120))
    assert max_drawdown([]) == (0.0, 0.0)


def two_market_store():
    base = make_obs(STORE_ROWS)
    return BookStore(pl.concat([base, base.with_columns(pl.lit("n").alias("market_id"))]))


def sig(market, y, cluster="c1", resolved=10_000):
    return Signal(market, cluster, "sports", 1000, 1, 1, 0.99, y, resolved, 0.05)


def test_capital_accounting_reconciles():
    store = two_market_store()
    res = run_portfolio([sig("m", 1), sig("n", 0, "c2")], store, ExecParams(),
                        RiskLimits(1000, stake_fraction=0.01))
    m = portfolio_metrics(res)
    assert m["n_trades"] == 2
    manual = sum((t["shares"] if t["y"] == 1 else 0) - t["cost"] - t["fee"] for t in res.trades)
    assert res.final_equity - 1000 == pytest.approx(manual)
    assert min(res.cash) >= -1e-9
    assert m["gross_pnl_before_fees"] - m["fees"] == pytest.approx(m["net_pnl"])
    assert m["turnover_usd"] == pytest.approx(sum(t["outlay"] for t in res.trades))


def test_capital_is_locked_until_resolution_and_exposure_limits_apply():
    store = two_market_store()
    tight = RiskLimits(1000, stake_fraction=0.01, max_cluster_exposure_fraction=0.01,
                       max_total_exposure_fraction=0.5, min_stake_usd=1)
    res = run_portfolio([sig("m", 1), sig("n", 1)], store, ExecParams(), tight)
    assert len(res.trades) == 1 and res.rejects == {"exposure_or_cash_limit": 1}
    assert res.cash[1] == pytest.approx(1000 - res.trades[0]["outlay"])


def test_orders_after_resolution_are_rejected():
    res = run_portfolio([sig("m", 1, resolved=3500)], two_market_store(), ExecParams(), RiskLimits(1000))
    assert res.rejects == {"market_already_resolved": 1} and res.final_equity == 1000


def test_http_client_makes_one_attempt_even_with_zero_retries():
    """Regression: max_retries=0 sent no request at all and hid the real refusal."""
    import httpx

    from appl.ingestion.http import AccessRefused, ReadOnlyClient
    seen = []

    def handler(request):
        seen.append(request.method)
        return httpx.Response(403)

    client = ReadOnlyClient(1000, transport=httpx.MockTransport(handler), max_retries=0)
    with pytest.raises(AccessRefused):
        client.get_json("https://clob.polymarket.com/time")
    assert seen == ["GET"]


def test_net_never_beats_gross_on_the_same_filled_trade(syn):
    """Headline net can exceed headline gross only because the samples differ. Per trade it cannot."""
    from appl.validation.evaluate import make_context, per_signal

    f = syn["features"]
    splits = syn["markets"].select("market_id").with_columns(split=pl.lit("development"))
    ctx = make_context(f, splits, syn["outcomes"], {"other": 0.05})
    ex = execution_table(f, BookStore(syn["obs"]), ExecParams())
    rows = f["row"].to_numpy()
    for direction in (1, -1):
        rec = per_signal(ctx, ex, rows, np.full(rows.size, direction))
        filled = rec["filled"]
        assert filled.sum() > 100
        assert not np.isnan(rec["gross"][filled]).any()
        assert np.all(rec["net"][filled] <= rec["gross"][filled] + 1e-12)
