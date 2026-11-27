"""Raw official-API files -> canonical tables.

No historical order books exist in this source, so "pre-trade quotes" are the previous trade price
(spread unknown, recorded as zero) and every result is a PRELIMINARY SIGNAL STUDY.
Timestamps are block times in whole seconds.
"""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from .schema import MARKETS_SCHEMA, ORDERS_SCHEMA, OUTCOMES_SCHEMA, validate

CATEGORY_TAGS = (("crypto", "crypto"), ("esports", "esports"), ("sports", "sports"), ("politic", "politics"),
                 ("election", "politics"), ("geopolit", "geopolitics"), ("econom", "economics"),
                 ("finance", "finance"), ("business", "finance"), ("tech", "tech"), ("science", "tech"),
                 ("weather", "weather"), ("culture", "culture"))


def parse_time_ms(s) -> int | None:
    if not s:
        return None
    s = str(s).strip().replace("Z", "+00:00").replace(" ", "T")
    if len(s) >= 3 and s[-3] in "+-":
        s += ":00"
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp() * 1000)


def _json_list(v) -> list:
    return json.loads(v) if isinstance(v, str) else list(v or [])


def resolve(m: dict) -> tuple[int | None, str]:
    """y = 1 if the first outcome token paid. Anything not cleanly binary is excluded."""
    if not m.get("closed"):
        return None, "unresolved"
    uma = (m.get("umaResolutionStatus") or "").lower()
    if uma and uma != "resolved":
        return None, "disputed_or_pending"
    try:
        prices = [float(x) for x in _json_list(m.get("outcomePrices"))]
    except (ValueError, TypeError, json.JSONDecodeError):
        return None, "non_binary"
    if prices == [1.0, 0.0]:
        return 1, "resolved"
    if prices == [0.0, 1.0]:
        return 0, "resolved"
    return None, "non_binary"


def category(m: dict) -> str:
    labels = " ".join(str(t.get("slug") or t.get("label") or "") for t in (m.get("tags") or [])).lower()
    labels += " " + str(m.get("category") or "").lower()
    for needle, cat in CATEGORY_TAGS:
        if needle in labels:
            return cat
    return "other"


def normalize_trades(market_id: str, token_ids: list[str], trades: list[dict]) -> tuple[list[tuple], dict]:
    """One canonical taker order per (transaction, wallet, direction)."""
    stats = {"raw": len(trades), "exact_duplicates": 0, "unmappable_outcome": 0, "invalid": 0,
             "outcome_index_disagrees_with_token": 0, "outcome_index_unreliable": 0}
    seen, fills = set(), []
    for t in trades:
        key = tuple(t.get(k) for k in ("transaction_hash", "proxy_wallet", "token_id", "side", "price", "size",
                                       "timestamp"))
        if key in seen:
            stats["exact_duplicates"] += 1
            continue
        seen.add(key)
        # The token id, matched against the market's own clobTokenIds, is the ONLY authority for which
        # outcome a trade is on. The feed's outcome_index is 999 in the live global feed and is never trusted.
        idx = token_ids.index(t["token_id"]) if t.get("token_id") in token_ids else None
        if idx is None:
            stats["unmappable_outcome"] += 1
            continue
        reported = t.get("outcome_index")
        if reported not in (0, 1):
            stats["outcome_index_unreliable"] += 1
        elif reported != idx:
            stats["outcome_index_disagrees_with_token"] += 1
        price, size = float(t["price"]), float(t["size"])
        if not (0 < price < 1) or size <= 0 or t.get("side") not in ("BUY", "SELL"):
            stats["invalid"] += 1
            continue
        direction = 1 if t["side"] == "BUY" else -1
        if idx == 1:
            price, direction = 1.0 - price, -direction
        fills.append((int(t["timestamp"]) * 1000, str(t["transaction_hash"]), str(t["proxy_wallet"]).lower(),
                      direction, price, size))
    grouped: dict[tuple, list] = {}
    for t_ms, tx, wallet, direction, price, size in sorted(fills):
        g = grouped.setdefault((t_ms, tx, wallet, direction), [0, 0.0, 0.0, price, 0.0])
        g[0] += 1
        g[1] += size
        g[2] += size * price
        # last price = the worst price reached in the taker's direction
        g[3] = max(g[3], price) if direction == 1 else min(g[3], price)
        g[4] += size * (price if direction == 1 else 1 - price)
    orders, prev = [], None
    pending_t, pending_px = None, None
    for seq, ((t_ms, tx, wallet, direction), (n, shares, pxsum, last, risk)) in enumerate(
            sorted(grouped.items())):
        if pending_t is not None and t_ms > pending_t:
            prev = pending_px  # only a strictly earlier block counts as "previous price"
        orders.append((market_id, t_ms, seq, direction, n, shares, pxsum / shares, last, risk, prev, prev,
                       None, None, False, wallet, tx))
        pending_t, pending_px = t_ms, last
    return orders, stats


def normalize(raw: Path, out: Path, progress=print) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    sample = json.loads((raw / "markets.json").read_text())
    ck = json.loads((raw / "checkpoint.json").read_text())
    markets, outcomes, rows = [], [], []
    total = {"markets": 0, "raw": 0, "exact_duplicates": 0, "unmappable_outcome": 0, "invalid": 0,
             "outcome_index_disagrees_with_token": 0, "outcome_index_unreliable": 0,
             "excluded_truncated": 0, "excluded_not_two_outcomes": 0, "excluded_no_trades": 0}
    for m in sample:
        cid = m["conditionId"]
        meta = ck.get(cid)
        if meta is None:
            continue
        if meta["truncated"]:
            total["excluded_truncated"] += 1
            continue
        labels, tokens = _json_list(m.get("outcomes")), _json_list(m.get("clobTokenIds"))
        if len(labels) != 2:
            total["excluded_not_two_outcomes"] += 1
            continue
        with gzip.open(raw / "trades" / f"{cid}.jsonl.gz", "rt") as f:
            trades = [json.loads(x) for x in f]
        orders, stats = normalize_trades(cid, tokens, trades)
        for k, v in stats.items():
            total[k] += v
        if not orders:
            total["excluded_no_trades"] += 1
            continue
        rows.extend(orders)
        event = (m.get("events") or [{}])[0]
        event_id = str(event.get("id") or event.get("slug") or cid)
        y, status = resolve(m)
        resolved = max(x for x in (parse_time_ms(m.get("closedTime")), parse_time_ms(m.get("umaEndDate")),
                                   orders[-1][1]) if x is not None)
        cat = category(m)
        markets.append({"market_id": cid, "source": "polymarket", "chapter": "polymarket", "condition_id": cid,
                        "series": str(event.get("seriesSlug") or ""), "category": cat,
                        "event_label": str(event.get("title") or m.get("question")),
                        "cluster_id": f"event:{event_id}",
                        "group_id": f"event:{event_id}" if m.get("negRisk") else None,
                        "question": str(m.get("question")), "yes_label": str(labels[0]),
                        "no_label": str(labels[1]),
                        "open_ms": parse_time_ms(m.get("startDate") or m.get("createdAt")) or orders[0][1],
                        "scheduled_close_ms": parse_time_ms(m.get("endDate"))})
        outcomes.append({"market_id": cid, "y": y, "resolved_ms": resolved, "status": status})
        total["markets"] += 1
    if not rows:
        raise ValueError("no usable trades")
    cols = list(zip(*rows))
    orders_df = pl.DataFrame({n: pl.Series(n, list(c), dtype=t) for (n, t), c in zip(ORDERS_SCHEMA.items(), cols)})
    validate(orders_df, ORDERS_SCHEMA, "orders").write_parquet(out / "orders_polymarket.parquet")
    pl.DataFrame(markets, schema=MARKETS_SCHEMA).write_parquet(out / "markets.parquet")
    pl.DataFrame(outcomes, schema=OUTCOMES_SCHEMA).write_parquet(out / "outcomes_all.parquet")
    (out / "normalize_stats.json").write_text(json.dumps(total, indent=2))
    progress(f"  normalized: {total}")
    return total
