"""Replay the Marketlens event files into canonical tables.

Timing facts verified on the data (see docs/source_audit.md):
  * Trade `side` is the TAKER side: BUY prints mostly hit the ask, SELL prints the bid.
  * Level changes between two trades are folded and stamped with the LATER trade's time.
    So the last book stamped <= (signal time + latency) is usually the PRE-TRADE book of the
    signal. Filling against it would be a look-ahead-style bias. The execution simulator
    therefore only uses the first observation stamped >= signal time + latency.

An "observation" is the book immediately before a trade row, or a snapshot row.
A taker "order" is the run of consecutive fills with the same market, millisecond and side.

`volume_usd` in markets.csv is a final total that also disagrees with the trade tape by large
factors. It is deliberately dropped and never reaches the canonical tables.
"""
from __future__ import annotations

import csv
import heapq
import json
from datetime import datetime
from pathlib import Path

import polars as pl
import pyarrow.parquet as pq

from ..markets.clusters import cluster_id
from .schema import LEVELS, MARKETS_SCHEMA, OBS_SCHEMA, ORDERS_SCHEMA, OUTCOMES_SCHEMA, validate

CATEGORY_BY_PREFIX = {
    "bitcoin": "crypto", "mlb": "sports", "world-cup": "sports", "ufc": "sports",
    "counter-strike": "esports", "nyc-weather": "weather", "apple": "finance",
}
GROUPED_CHAPTERS = ("nyc-weather", "apple")  # mutually exclusive, exhaustive bucket events


def category_of(chapter: str) -> str:
    for prefix, cat in CATEGORY_BY_PREFIX.items():
        if chapter.startswith(prefix):
            return cat
    return "other"


def parse_ms(s: str | None) -> int | None:
    if not s:
        return None
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)


def parse_outcome(outcomes: str, winner: str) -> tuple[str, str, int | None, str]:
    """Return (yes_label, no_label, y, status). First listed outcome is the YES token."""
    labels = outcomes.split("|")
    if len(labels) != 2:
        return "", "", None, "non_binary"
    yes, no = labels
    if winner == yes:
        return yes, no, 1, "resolved"
    if winner == no:
        return yes, no, 0, "resolved"
    return yes, no, None, ("unresolved" if not winner else "non_binary")


def read_markets(raw: Path) -> tuple[list[dict], list[dict]]:
    markets, outcomes = [], []
    for folder in sorted(p for p in raw.iterdir() if (p / "markets.csv").exists()):
        chapter = folder.name
        cat = category_of(chapter)
        with (folder / "markets.csv").open(newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):  # csv module keeps "Yes"/"No" as text
                yes, no, y, status = parse_outcome(r["outcomes"], r["winning_outcome"])
                open_ms = parse_ms(r["open_time"])
                name = r["file"]
                if Path(name).name != name:
                    raise ValueError(f"unsafe file name in markets.csv: {name!r}")
                markets.append({
                    "market_id": r["market_id"], "source": "marketlens", "chapter": chapter,
                    "condition_id": r["condition_id"], "series": r["series"], "category": cat,
                    "event_label": r["event"],
                    "cluster_id": cluster_id(chapter, cat, r["event"], open_ms),
                    "group_id": f"{chapter}:{r['event']}" if chapter.startswith(GROUPED_CHAPTERS) else None,
                    "question": r["question"], "yes_label": yes, "no_label": no, "open_ms": open_ms,
                    "scheduled_close_ms": parse_ms(r["close_time"]), "_file": str(folder / name),
                })
                outcomes.append({"market_id": r["market_id"], "y": y,
                                 "resolved_ms": parse_ms(r["resolved_at"]), "status": status})
    return markets, outcomes


def _levels(raw) -> dict[float, float]:
    out: dict[float, float] = {}
    if not raw:
        return out
    for lv in json.loads(raw):
        p, s = (lv["price"], lv["size"]) if isinstance(lv, dict) else (lv[0], lv[1])
        if float(s) > 0:
            out[round(float(p), 4)] = float(s)
    return out


class Book:
    def __init__(self):
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}

    def observe(self):
        bp = heapq.nlargest(LEVELS, self.bids)
        ap = heapq.nsmallest(LEVELS, self.asks)
        bid = bp[0] if bp else None
        ask = ap[0] if ap else None
        d5b = sum(s for p, s in self.bids.items() if bid is not None and p >= bid - 0.05 - 1e-9)
        d5a = sum(s for p, s in self.asks.items() if ask is not None and p <= ask + 0.05 + 1e-9)
        crossed = bid is not None and ask is not None and bid >= ask - 1e-9
        return (bid, ask, d5b, d5a, crossed, bp, [self.bids[p] for p in bp], ap, [self.asks[p] for p in ap])


def replay_market(market_id: str, columns: dict) -> tuple[list[tuple], list[list]]:
    """Return (observations, orders) for one market. Rows must be in chronological order."""
    et, ts = columns["event_type"], columns["t"]
    price, size, side = columns["price"], columns["size"], columns["side"]
    bids_raw, asks_raw = columns["bids"], columns["asks"]
    book = Book()
    ready = False
    observations: list[tuple] = []
    orders: list[list] = []
    last_t = -1
    open_order_key = None
    for i in range(len(et)):
        t = ts[i]
        if t < last_t:
            raise ValueError(f"{market_id}: timestamps go backwards at row {i}")
        last_t = t
        kind = et[i]
        if kind == "delta":
            levels = book.bids if side[i] == "BUY" else book.asks
            key = round(price[i], 4)
            if size[i] <= 0:
                levels.pop(key, None)
            else:
                levels[key] = size[i]
        elif kind == "snapshot":
            book.bids, book.asks = _levels(bids_raw[i]), _levels(asks_raw[i])
            ready = True
            observations.append((market_id, t) + book.observe())
        elif kind == "trade":
            if not ready:
                continue
            direction = 1 if side[i] == "BUY" else -1 if side[i] == "SELL" else 0
            if direction == 0 or not (0.0 < price[i] < 1.0) or size[i] <= 0:
                continue
            state = book.observe()
            observations.append((market_id, t) + state)
            risk = size[i] * (price[i] if direction == 1 else 1.0 - price[i])
            key = (t, direction)
            if key == open_order_key:
                o = orders[-1]
                o[5] += size[i]
                o[6] += size[i] * price[i]
                o[7] = price[i]
                o[8] += risk
                o[4] += 1
            else:
                bid, ask, d5b, d5a, crossed = state[:5]
                orders.append([market_id, t, len(orders), direction, 1, size[i], size[i] * price[i],
                               price[i], risk, bid, ask, d5b, d5a, crossed, None, None])
                open_order_key = key
        else:
            raise ValueError(f"unknown event_type {kind!r}")
    for o in orders:
        o[6] = o[6] / o[5]  # vwap
    return observations, orders


def _frame(rows: list, schema: dict) -> pl.DataFrame:
    cols = list(zip(*rows)) if rows else [[] for _ in schema]
    return pl.DataFrame({name: pl.Series(name, list(col), dtype=dtype)
                         for (name, dtype), col in zip(schema.items(), cols)})


def normalize(raw: Path, out: Path, market_ids: set[str] | None = None, progress=print) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    markets, outcomes = read_markets(raw)
    if market_ids is not None:
        markets = [m for m in markets if m["market_id"] in market_ids]
        outcomes = [o for o in outcomes if o["market_id"] in market_ids]
    ids = [m["market_id"] for m in markets]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate market_id")
    stats = {"markets": len(markets), "trade_rows": 0, "orders": 0, "observations": 0,
             "duplicate_trade_ids": 0}
    by_chapter: dict[str, list[dict]] = {}
    for m in markets:
        by_chapter.setdefault(m["chapter"], []).append(m)
    for chapter, ms in by_chapter.items():
        marker = out / f"orders_{chapter}.parquet"
        stat_file = out / f"stats_{chapter}.json"
        if marker.exists() and stat_file.exists():  # checkpoint: chapter already done
            part = json.loads(stat_file.read_text())
        else:
            obs_frames, order_frames = [], []
            part = {"trade_rows": 0, "orders": 0, "observations": 0, "duplicate_trade_ids": 0}
            for m in ms:
                table = pq.read_table(m["_file"])
                cols = {c: table.column(c).to_pylist() for c in
                        ("event_type", "t", "price", "size", "side", "bids", "asks", "trade_id")}
                tids = [x for x, k in zip(cols["trade_id"], cols["event_type"]) if k == "trade" and x]
                part["duplicate_trade_ids"] += len(tids) - len(set(tids))
                part["trade_rows"] += sum(1 for k in cols["event_type"] if k == "trade")
                observations, orders = replay_market(m["market_id"], cols)
                if observations:
                    obs_frames.append(_frame(observations, OBS_SCHEMA))
                if orders:
                    order_frames.append(_frame(orders, ORDERS_SCHEMA))
                part["orders"] += len(orders)
                part["observations"] += len(observations)
            obs = pl.concat(obs_frames) if obs_frames else _frame([], OBS_SCHEMA)
            ords = pl.concat(order_frames) if order_frames else _frame([], ORDERS_SCHEMA)
            validate(obs, OBS_SCHEMA, "observations").write_parquet(out / f"obs_{chapter}.parquet", compression="zstd")
            validate(ords, ORDERS_SCHEMA, "orders").write_parquet(marker, compression="zstd")
            stat_file.write_text(json.dumps(part))
            progress(f"  normalized {chapter}: {part}")
        for k, v in part.items():
            stats[k] += v
    mdf = pl.DataFrame([{k: m[k] for k in MARKETS_SCHEMA} for m in markets], schema=MARKETS_SCHEMA)
    odf = pl.DataFrame(outcomes, schema=OUTCOMES_SCHEMA)
    validate(mdf, MARKETS_SCHEMA, "markets").write_parquet(out / "markets.parquet")
    validate(odf, OUTCOMES_SCHEMA, "outcomes").write_parquet(out / "outcomes_all.parquet")
    (out / "normalize_stats.json").write_text(json.dumps(stats, indent=2))
    return stats


def load_orders(processed: Path) -> pl.DataFrame:
    return pl.concat([pl.read_parquet(p) for p in sorted(processed.glob("orders_*.parquet"))])


def load_obs(processed: Path) -> pl.DataFrame:
    return pl.concat([pl.read_parquet(p) for p in sorted(processed.glob("obs_*.parquet"))])
