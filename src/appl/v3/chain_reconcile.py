"""Reconcile Data API rows with Polygon receipts (Channel A versus the Data API). Pure core + a bounded runner.

For one transaction we compare, using ONLY what the two sources state:
  * the block timestamp against the API `timestamp` (the API has 1 s resolution)
  * the taker: OrdersMatched(taker, side, tokenId, amounts) against the API taker row (wallet, token, size, price)
  * the number of makers: OrderFilled logs whose maker differs from the taker against the API maker rows
Nothing is inferred beyond that. A mismatch is reported, never forced to agree."""
from __future__ import annotations

from ..ingestion import rpc


def reconcile_tx(api_rows: list[dict], receipt: dict, block_ts: int) -> dict:
    logs = [l for l in receipt["logs"] if l["address"].lower() == rpc.EXCHANGE_ADDRESS]
    t_om, t_of = rpc.topic0(rpc.ORDERS_MATCHED_V2_SIG), rpc.topic0(rpc.ORDER_FILLED_V2_SIG)
    om = [rpc.decode_orders_matched(l) for l in logs if l["topics"][0] == t_om]
    of = [rpc.decode_order_filled(l) for l in logs if l["topics"][0] == t_of]
    out = {"tx": receipt["transactionHash"], "status_ok": receipt["status"] == "0x1", "exchange_logs": len(logs),
           "orders_matched": len(om), "order_filled": len(of), "timestamp_equal": all(int(r["timestamp"]) == block_ts for r in api_rows)}
    taker_rows = [r for r in api_rows if r.get("role") == "taker"]
    out["api_rows"], out["api_taker_rows"] = len(api_rows), len(taker_rows)
    if len(om) == 1 and len(taker_rows) == 1:
        m, a = om[0], taker_rows[0]
        shares = (m["taker_amount"] if m["side"] == 0 else m["maker_amount"]) / 1e6
        usd = (m["maker_amount"] if m["side"] == 0 else m["taker_amount"]) / 1e6
        out["taker_wallet_equal"] = m["taker"].lower() == a["proxy_wallet"].lower()
        out["taker_token_equal"] = str(m["token_id"]) == str(a["token_id"])
        out["taker_side_equal"] = (m["side"] == 0) == (a["side"] == "BUY")
        out["taker_size_rel_err"] = abs(shares - float(a["size"])) / max(float(a["size"]), 1e-9)
        out["taker_price_abs_err"] = abs((usd / shares if shares else 0.0) - float(a["price"]))
        mk_chain = [x for x in of if x["maker"] != m["taker"]]
        out["maker_logs_chain"] = len(mk_chain)
        out["maker_rows_api"] = len(api_rows) - 1
        out["maker_count_equal"] = len(mk_chain) == len(api_rows) - 1
    return out


def summarize(results: list[dict]) -> dict:
    def share(key):
        v = [r[key] for r in results if key in r]
        return {"n": len(v), "share_true": (sum(bool(x) for x in v) / len(v)) if v else None}
    cmp_ = [r for r in results if "taker_wallet_equal" in r]
    return {"transactions_checked": len(results), "comparable_one_taker_one_orders_matched": len(cmp_),
            "status_ok": share("status_ok"), "timestamp_equal": share("timestamp_equal"),
            "taker_wallet_equal": share("taker_wallet_equal"), "taker_token_equal": share("taker_token_equal"),
            "taker_side_equal": share("taker_side_equal"), "maker_count_equal": share("maker_count_equal"),
            "worst_taker_size_rel_err": max((r["taker_size_rel_err"] for r in cmp_), default=None),
            "worst_taker_price_abs_err": max((r["taker_price_abs_err"] for r in cmp_), default=None)}
