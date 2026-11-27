import json

import polars as pl
import pytest

from appl.data_quality import checks
from appl.ingestion.storage import BudgetExceeded, Checkpoint, check_budget
from appl.markets.clusters import cluster_id
from appl.normalization import marketlens as ml
from appl.normalization import polymarket as pm
from appl.normalization.schema import ORDERS_SCHEMA, SchemaError, validate


def columns(rows):
    keys = ("event_type", "t", "price", "size", "side", "bids", "asks", "trade_id")
    return {k: [r.get(k) for r in rows] for k in keys}


def snap(t, bids, asks):
    enc = lambda lv: json.dumps([{"price": str(p), "size": str(s)} for p, s in lv])  # noqa: E731
    return {"event_type": "snapshot", "t": t, "bids": enc(bids), "asks": enc(asks)}


def trade(t, price, size, side, tid):
    return {"event_type": "trade", "t": t, "price": price, "size": size, "side": side, "trade_id": tid}


def delta(t, price, size, side):
    return {"event_type": "delta", "t": t, "price": price, "size": size, "side": side}


def test_replay_observes_book_before_each_trade_and_merges_sweeps():
    rows = [snap(1000, [(0.48, 100)], [(0.50, 40), (0.51, 60)]),
            trade(2000, 0.50, 40, "BUY", "a"), delta(2000, 0.50, 0, "SELL"), trade(2000, 0.51, 20, "BUY", "b"),
            delta(3000, 0.51, 40, "SELL"), trade(3000, 0.48, 10, "SELL", "c")]
    obs, orders = ml.replay_market("m", columns(rows))
    assert len(orders) == 2
    first = orders[0]
    assert first[3] == 1 and first[4] == 2 and first[5] == 60           # side, fills, shares
    assert first[6] == pytest.approx((40 * 0.50 + 20 * 0.51) / 60)       # vwap
    assert first[7] == 0.51
    assert (first[9], first[10]) == (0.48, 0.50)                          # pre-trade quotes
    assert orders[1][8] == pytest.approx(10 * (1 - 0.48))                 # NO-side capital at risk
    assert obs[-1][3] == 0.51                                             # the sweep shows up only later


def test_replay_rejects_backwards_timestamps():
    rows = [snap(2000, [(0.4, 1)], [(0.6, 1)]), trade(1000, 0.6, 1, "BUY", "a")]
    with pytest.raises(ValueError, match="backwards"):
        ml.replay_market("m", columns(rows))


def test_outcome_mapping_first_label_is_yes():
    assert ml.parse_outcome("Up|Down", "Up")[2:] == (1, "resolved")
    assert ml.parse_outcome("Up|Down", "Down")[2:] == (0, "resolved")
    assert ml.parse_outcome("A|B", "A: 0.5, B: 0.5")[2:] == (None, "non_binary")
    assert ml.parse_outcome("Yes|No", "")[2:] == (None, "unresolved")


def test_yes_no_winner_text_survives_csv_reading(tmp_path):
    """Regression: type-inferring CSV readers turned 'Yes'/'No' winners into booleans."""
    folder = tmp_path / "nyc-weather-x"
    folder.mkdir()
    header = ("market_id,condition_id,series,event,subtype,question,outcomes,winning_outcome,open_time,"
              "close_time,resolved_at,volume_usd,data_start,data_end,file")
    row = ("m1,c1,s,E,density,Q,Yes|No,Yes,2026-07-01T00:00:00Z,2026-07-02T00:00:00Z,2026-07-02T01:00:00Z,"
           "999,,,history-m1-compact.parquet")
    (folder / "markets.csv").write_text(header + "\n" + row + "\n")
    markets, outcomes = ml.read_markets(tmp_path)
    assert outcomes[0]["y"] == 1
    assert "volume_usd" not in markets[0]


def test_path_traversal_in_file_column_is_rejected(tmp_path):
    folder = tmp_path / "mlb-x"
    folder.mkdir()
    (folder / "markets.csv").write_text(
        "market_id,condition_id,series,event,subtype,question,outcomes,winning_outcome,open_time,close_time,"
        "resolved_at,volume_usd,data_start,data_end,file\n"
        "m,c,s,E,x,Q,Yes|No,No,2026-07-01T00:00:00Z,,2026-07-02T00:00:00Z,0,,,../../etc/passwd\n")
    with pytest.raises(ValueError, match="unsafe"):
        ml.read_markets(tmp_path)


def test_timestamps_are_utc_milliseconds():
    assert ml.parse_ms("1970-01-01T00:00:01Z") == 1000
    assert ml.parse_ms("1969-12-31T19:00:01-05:00") == 1000
    assert pm.parse_time_ms("1970-01-01 00:00:01+00") == 1000


def test_related_markets_share_one_cluster():
    a = cluster_id("mlb-1", "sports", "New York Mets vs. Atlanta Braves - Player Props", 0)
    b = cluster_id("mlb-1", "sports", "New York Mets vs. Atlanta Braves", 0)
    c = cluster_id("wc", "sports", "Spain vs. Argentina - Total Corners", 0)
    d = cluster_id("wc", "sports", "Spain vs. Argentina - Exact Score", 0)
    assert a == b and c == d and a != c
    cs = cluster_id("cs", "esports", "Counter-Strike: A vs B (BO3) - Cup Group A", 0)
    assert cs == cluster_id("cs", "esports", "Counter-Strike: A vs B - More Markets", 0)
    assert cluster_id("btc", "crypto", "x", 0) == cluster_id("btc", "crypto", "y", 1000)


def api_trade(tx, wallet, side, price, size, ts, idx=0, token="T0"):
    return {"transaction_hash": tx, "proxy_wallet": wallet, "side": side, "price": price, "size": size,
            "timestamp": ts, "outcome_index": idx, "token_id": token, "condition_id": "c"}


def test_api_normalization_dedup_no_token_mapping_and_wallets():
    trades = [api_trade("0x1", "0xAA", "BUY", 0.6, 10, 100),
              api_trade("0x1", "0xAA", "BUY", 0.6, 10, 100),                 # exact duplicate
              api_trade("0x1", "0xAA", "BUY", 0.62, 5, 100),                 # second fill, same order
              api_trade("0x2", "0xBB", "BUY", 0.30, 20, 101, idx=1, token="T1"),
              api_trade("0x3", "0xCC", "SELL", 0.5, 1, 102, idx=999, token="??")]
    orders, stats = pm.normalize_trades("c", ["T0", "T1"], trades)
    assert stats["exact_duplicates"] == 1 and stats["unmappable_outcome"] == 1
    assert len(orders) == 2
    buy, no_buy = orders
    assert buy[4] == 2 and buy[5] == 15 and buy[14] == "0xaa"
    assert no_buy[3] == -1 and no_buy[6] == pytest.approx(0.70)           # buying NO at 0.30 = YES at 0.70
    assert no_buy[8] == pytest.approx(20 * 0.30)
    assert buy[9] is None and no_buy[9] == pytest.approx(0.62)            # previous price is strictly earlier


def test_api_resolution_excludes_ambiguous_markets():
    base = {"closed": True, "outcomePrices": '["1", "0"]'}
    assert pm.resolve(base) == (1, "resolved")
    assert pm.resolve({**base, "outcomePrices": '["0", "1"]'}) == (0, "resolved")
    assert pm.resolve({**base, "outcomePrices": '["0.5", "0.5"]'})[0] is None
    assert pm.resolve({**base, "umaResolutionStatus": "disputed"})[0] is None
    assert pm.resolve({**base, "closed": False})[0] is None


def test_schema_validation_catches_bad_types():
    df = pl.DataFrame({k: pl.Series(k, [], dtype=t) for k, t in ORDERS_SCHEMA.items()})
    validate(df, ORDERS_SCHEMA, "orders")
    with pytest.raises(SchemaError):
        validate(df.with_columns(pl.col("t_ms").cast(pl.Float64)), ORDERS_SCHEMA, "orders")
    with pytest.raises(SchemaError):
        validate(df.drop("side"), ORDERS_SCHEMA, "orders")


def test_storage_budget_and_checkpoint(tmp_path):
    (tmp_path / "f").write_bytes(b"x" * 2000)
    with pytest.raises(BudgetExceeded):
        check_budget(tmp_path, 1e-6)
    ck = Checkpoint(tmp_path / "ck.json")
    ck.mark("a")
    assert Checkpoint(tmp_path / "ck.json").done("a")
    assert hasattr(checks, "run")


def test_side_consistency_is_order_weighted_and_ignores_one_sided_books(tmp_path):
    """Regression: an unweighted per-market mean that counted one-sided books reported 29%."""
    from appl.normalization.schema import MARKETS_SCHEMA

    def order(m, seq, side, px, bid, ask):
        return (m, 1000 + seq, seq, side, 1, 10.0, px, px, 5.0, bid, ask, 1.0, 1.0, False, None, None)

    rows = [order("big", i, 1, 0.52, 0.50, 0.52) for i in range(99)]       # all consistent buys at the ask
    rows += [order("small", 0, 1, 0.50, 0.50, 0.52)]                       # one inconsistent
    rows += [order("onesided", i, 1, 0.99, None, 0.99) for i in range(5)]  # not testable
    cols = list(zip(*rows))
    pl.DataFrame({n: pl.Series(n, list(c), dtype=t) for (n, t), c in zip(ORDERS_SCHEMA.items(), cols)}
                 ).write_parquet(tmp_path / "orders_x.parquet")
    base = {k: None for k in MARKETS_SCHEMA}
    pl.DataFrame([{**base, "market_id": m, "chapter": "x"} for m in ("big", "small", "onesided")],
                 schema=MARKETS_SCHEMA).write_parquet(tmp_path / "markets.parquet")
    pl.DataFrame({"market_id": ["big"], "t_ms": [1000]}).write_parquet(tmp_path / "obs_x.parquet")
    q = checks.market_quality(tmp_path)
    assert q["n_side_consistent"].sum() / q["n_two_sided"].sum() == pytest.approx(0.99)
