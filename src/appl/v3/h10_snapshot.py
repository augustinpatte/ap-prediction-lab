"""H10: synchronized-quote check of complete-set (negative-risk) baskets on LIVE books. Evidence: a point-in-time
snapshot of order books of every outcome of an event, read a few seconds apart. It is an observation of live quotes,
NOT a historical result and NOT a strategy: nothing is bought. A basket of mutually exclusive, exhaustive outcomes
pays exactly 1. The cost of buying one YES of every outcome is the sum of best asks plus fees; selling all YES yields
the sum of best bids minus fees. Settlement compatibility is NOT assumed: events flagged as augmented or with an 'other'
outcome are not exhaustive for their listed members and are reported separately."""
from __future__ import annotations

import json
import time

import numpy as np

from ..collectors.book_poller import parse_book
from ..ingestion.http import ReadOnlyClient

GAMMA, CLOB = "https://gamma-api.polymarket.com", "https://clob.polymarket.com"


def pick_events(client: ReadOnlyClient, seed: int, n_events: int = 20, min_markets: int = 3, max_markets: int = 8) -> list[dict]:
    from ..ingestion.priceset import rank
    pool = {}
    for off in range(0, 400, 100):
        rows = client.get_json(f"{GAMMA}/events", {"closed": "false", "active": "true", "limit": 100, "offset": off})
        for e in rows if isinstance(rows, list) else rows.get("events", []):
            ms = [m for m in e.get("markets", []) if m.get("enableOrderBook") and m.get("acceptingOrders") and not m.get("closed")]
            if e.get("negRisk") and min_markets <= len(ms) <= max_markets:
                pool[str(e["id"])] = {"id": str(e["id"]), "title": e.get("title", ""), "augmented": bool(e.get("negRiskAugmented") or e.get("enableNegRisk") is False),
                                      "markets": [{"cid": m["conditionId"], "token": json.loads(m["clobTokenIds"])[0] if isinstance(m["clobTokenIds"], str) else m["clobTokenIds"][0],
                                                   "other": bool(m.get("negRiskOther")), "fee_type": m.get("feeType")} for m in ms]}
    return sorted(pool.values(), key=lambda e: rank(seed, e["id"]))[:n_events]


def run(client: ReadOnlyClient, seed: int, fee_rate: float = 0.01) -> dict:
    events = pick_events(client, seed)
    out = []
    for e in events:
        t0 = time.time()
        bb, ba, dep = [], [], []
        for m in e["markets"]:
            b = parse_book(client.get_json(f"{CLOB}/book", {"token_id": m["token"]}))
            bb.append(b["best_bid"]), ba.append(b["best_ask"]), dep.append(min(b["ask_depth_2c"], 1e12))
        span = time.time() - t0
        complete = all(x is not None for x in ba)
        asks = np.array([x for x in ba if x is not None])
        bids = np.array([x for x in bb if x is not None])
        fee_buy = float(np.sum(fee_rate * asks * (1 - asks))) if complete else None
        row = {"event": e["id"], "n_outcomes": len(e["markets"]), "has_other_outcome": any(m["other"] for m in e["markets"]), "augmented": e["augmented"],
               "all_outcomes_have_ask": complete, "sum_best_asks": float(asks.sum()) if complete else None,
               "sum_best_bids": float(bids.sum()) if len(bids) == len(e["markets"]) else None, "read_span_s": span,
               "min_ask_depth_2c_shares": float(min(dep)) if complete else None,
               "buy_all_net_per_set": (1.0 - float(asks.sum()) - fee_buy) if complete else None}
        out.append(row)
    ok = [r for r in out if r["all_outcomes_have_ask"]]
    return {"kind": "v3_h10_live_snapshot", "classification": "observation of live quotes; nothing bought; not a historical result; not a strategy",
            "events": len(out), "events_complete_books": len(ok), "rows": out,
            "events_buy_all_below_1_after_fee": int(sum(1 for r in ok if r["buy_all_net_per_set"] > 0)),
            "events_exhaustive_candidates_without_other": int(sum(1 for r in ok if not r["has_other_outcome"] and not r["augmented"])),
            "median_sum_best_asks": float(np.median([r["sum_best_asks"] for r in ok])) if ok else None,
            "fee_rate_assumed": fee_rate, "fee_note": "ASSUMPTION: politics and similar category rate 0.01; each leg pays a taker fee"}
