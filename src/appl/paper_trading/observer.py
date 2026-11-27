"""Paper observation. Two modes:

replay  (`paper --dry-run`)  pushes recorded DEVELOPMENT data through the live logic. It is a
        software check. It is NOT prospective evidence.
live    (`paper --live`)     polls public read-only endpoints in the foreground. Never tested
        against the real service from the build environment (blocked by its network policy).

No candidate passed the historical gates, so the observed rule is the pre-registered primary
hypothesis, kept as a reference that FAILED historically.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import polars as pl

from ..config import Config
from ..features.build import build_features
from ..ingestion.http import ReadOnlyClient
from ..normalization.polymarket import category, normalize_trades, resolve, _json_list
from ..normalization.schema import ORDERS_SCHEMA
from ..strategies.registry import Columns, apply_variant, build_variants
from ..validation.dataset import Dataset, exec_params
from .executor import SimulatedExecutor
from .ledger import Ledger

REFERENCE_RULE = "S03-PRIMARY"


def reference_variant():
    return next(v for v in build_variants() if v.experiment_id == REFERENCE_RULE)


def replay(cfg: Config, ds: Dataset, ledger_path: Path, n_markets: int = 3, progress=print) -> dict:
    dev = ds.splits.filter(pl.col("split") == "development")["market_id"]
    F_all = ds.features.filter(pl.col("market_id").is_in(dev.implode()))
    rows, d = apply_variant(reference_variant(), Columns(F_all))
    sig = F_all[rows].with_columns(pl.Series("direction", d))
    chosen = (sig.group_by("market_id").len().sort(["len", "market_id"], descending=[True, False])
              .head(n_markets)["market_id"].to_list())
    sig = sig.filter(pl.col("market_id").is_in(chosen)).sort(["t_ms", "market_id"])
    if ledger_path.exists():
        ledger_path.unlink()  # a replay is a repeatable software test, not a decision record
    ledger = Ledger(ledger_path)
    ledger.append("session_start", {"mode": "REPLAY_NOT_PROSPECTIVE", "rule": REFERENCE_RULE,
                                    "historical_status": "FAILED", "markets": chosen})
    p = exec_params(cfg)
    ex = SimulatedExecutor(p)
    outcomes = {r["market_id"]: r for r in ds.outcomes.iter_rows(named=True)}
    positions, counts = [], {"decisions": 0, "filled": 0, "rejected": 0, "resolved": 0}
    for row in sig.iter_rows(named=True):
        m, direction = row["market_id"], int(row["direction"])
        token_last = row["last_px"] if direction == 1 else 1 - row["last_px"]
        decision = {"market_id": m, "signal_ms": row["t_ms"], "decision_ms": row["t_ms"],
                    "direction": direction, "limit_price": round(token_last + cfg.execution.base.limit_offset, 6),
                    "fee_rate": cfg.execution.fee_rates.get(row["category"], 0.05),
                    "model_output": {"size_percentile": row["size_pct"], "vol_percentile": row["rvpct_1800"]}}
        ledger.append("decision", decision)  # recorded BEFORE any later book is looked at
        counts["decisions"] += 1
        b = ds.store.m[m]
        i = int(np.searchsorted(b["t"], row["t_ms"] + int(p.latency_seconds * 1000), side="left"))
        if i >= len(b["t"]):
            result = {"simulated": True, "status": "rejected", "reason": "no_book_in_time"}
        else:
            book = {"t_ms": int(b["t"][i]),
                    "bids": [(float(px), float(sz)) for px, sz in zip(b["bid_px"][i], b["bid_sz"][i])],
                    "asks": [(float(px), float(sz)) for px, sz in zip(b["ask_px"][i], b["ask_sz"][i])]}
            result = ex.execute(decision, book)
        ledger.append("execution", {"market_id": m, "signal_ms": row["t_ms"], **result})
        if result["status"] == "filled":
            counts["filled"] += 1
            positions.append({"market_id": m, "direction": direction, **result})
        else:
            counts["rejected"] += 1
    pnl = 0.0
    for pos in sorted(positions, key=lambda x: outcomes[x["market_id"]]["resolved_ms"]):
        o = outcomes[pos["market_id"]]
        if o["y"] is None:
            continue
        payout = pos["shares"] if (o["y"] == 1) == (pos["direction"] == 1) else 0.0
        net = payout - pos["cost"] - pos["fee"]
        pnl += net
        counts["resolved"] += 1
        ledger.append("resolution", {"market_id": pos["market_id"], "resolved_ms": o["resolved_ms"],
                                     "payout": payout, "net_pnl": net, "simulated": True})
    summary = {**counts, "open_positions": counts["filled"] - counts["resolved"], "simulated_net_pnl": pnl,
               "ledger": str(ledger_path), "ledger_head": ledger.head,
               "note": "replay of development data: a software check, not evidence"}
    ledger.append("session_end", {k: v for k, v in summary.items() if k != "ledger"})
    summary["ledger_head"] = ledger.head
    ledger.verify()
    progress(json.dumps(summary, indent=2))
    return summary


def live(cfg: Config, ledger_path: Path, minutes: float, n_markets: int, poll_seconds: float,
         client: ReadOnlyClient | None = None, clock=time.time, sleep=time.sleep, progress=print) -> dict:
    """Foreground only. Stops after `minutes`, on Ctrl+C, or when a file named STOP appears next to
    the ledger. Decisions use only trades and books already received."""
    spec = cfg.sources["polymarket_public"]
    client = client or ReadOnlyClient(spec["requests_per_second"])
    gamma, data, clob = spec["gamma"], spec["data"], spec["clob"]
    stop_file = ledger_path.parent / "STOP"
    if stop_file.exists():
        stop_file.unlink()
    ledger = Ledger(ledger_path)
    page = client.get_json(f"{gamma}/markets/keyset", {"closed": "false", "limit": 100, "include_tag": "true"})
    listed = [m for m in page.get("markets", page.get("data", [])) if len(_json_list(m.get("clobTokenIds"))) == 2]
    markets = {m["conditionId"]: m for m in listed[:n_markets]}
    ledger.append("session_start", {"mode": "LIVE_OBSERVATION", "rule": REFERENCE_RULE,
                                    "historical_status": "FAILED", "started_ms": int(clock() * 1000),
                                    "markets": sorted(markets)})
    p = exec_params(cfg)
    executor = SimulatedExecutor(p)
    variant = reference_variant()
    books: dict[str, list] = {c: [] for c in markets}
    pending: list[dict] = []
    open_pos: list[dict] = []
    seen: set = set()
    started = clock()
    counts = {"decisions": 0, "filled": 0, "rejected": 0, "resolved": 0, "errors": 0}
    try:
        while clock() - started < minutes * 60 and not stop_file.exists():
            for cid, meta in markets.items():
                try:
                    token = _json_list(meta["clobTokenIds"])[0]
                    raw = client.get_json(f"{clob}/book", {"token_id": token})
                    now = int(clock() * 1000)
                    side = lambda k, rev: sorted(((float(x["price"]), float(x["size"])) for x in raw.get(k, [])),  # noqa: E731
                                                 reverse=rev)[:10]
                    book = {"t_ms": now, "bids": side("bids", True), "asks": side("asks", False)}
                    for dec in [x for x in pending if x["market_id"] == cid]:
                        if now >= dec["decision_ms"] + p.latency_seconds * 1000:
                            result = executor.execute(dec, book)
                            ledger.append("execution", {"market_id": cid, "signal_ms": dec["signal_ms"], **result})
                            counts["filled" if result["status"] == "filled" else "rejected"] += 1
                            if result["status"] == "filled":
                                open_pos.append({"market_id": cid, "direction": dec["direction"], **result})
                            pending.remove(dec)
                    if book["bids"] and book["asks"]:
                        books[cid].append(book)
                    trades = client.get_json(f"{data}/v2/trades",
                                             {"condition": cid, "limit": 1000, "taker_only": "true"})["data"]
                    tokens = _json_list(meta["clobTokenIds"])
                    orders, _ = normalize_trades(cid, tokens, trades)
                    if not orders or not books[cid]:
                        continue
                    frame = pl.DataFrame({n: pl.Series(n, [o[i] for o in orders], dtype=t)
                                          for i, (n, t) in enumerate(ORDERS_SCHEMA.items())})
                    obs = pl.DataFrame({"market_id": [cid] * len(books[cid]),
                                        "t_ms": [b["t_ms"] for b in books[cid]],
                                        "bid": [b["bids"][0][0] for b in books[cid]],
                                        "ask": [b["asks"][0][0] for b in books[cid]],
                                        "crossed": [b["bids"][0][0] >= b["asks"][0][0] for b in books[cid]]})
                    mk = pl.DataFrame({"market_id": [cid], "category": [category(meta)], "chapter": ["live"],
                                       "cluster_id": [cid], "group_id": [None], "scheduled_close_ms": [None]},
                                      schema_overrides={"group_id": pl.Utf8, "scheduled_close_ms": pl.Int64})
                    feats = build_features(mk, frame, obs)
                    rows, d = apply_variant(variant, Columns(feats))
                    for r, direction in zip(rows.tolist(), d.tolist()):
                        row = feats.row(r, named=True)
                        key = (cid, row["t_ms"], row["seq"])
                        if key in seen or row["t_ms"] < started * 1000:
                            continue  # never act on activity older than this session
                        seen.add(key)
                        token_last = row["last_px"] if direction == 1 else 1 - row["last_px"]
                        dec = {"market_id": cid, "signal_ms": row["t_ms"], "decision_ms": now,
                               "direction": int(direction),
                               "limit_price": round(token_last + cfg.execution.base.limit_offset, 6),
                               "fee_rate": cfg.execution.fee_rates.get(category(meta), 0.05),
                               "model_output": {"size_percentile": row["size_pct"],
                                                "vol_percentile": row["rvpct_1800"]}}
                        ledger.append("decision", dec)
                        pending.append(dec)
                        counts["decisions"] += 1
                except (KeyError, ValueError) as e:
                    counts["errors"] += 1
                    ledger.append("error", {"market_id": cid, "error": f"{type(e).__name__}: {e}"[:300]})
            for pos in list(open_pos):
                # `condition_ids` is the assumed Gamma filter name; verify on first live run.
                found = client.get_json(f"{gamma}/markets/keyset",
                                        {"condition_ids": pos["market_id"], "closed": "true", "limit": 1})
                items = [m for m in found.get("markets", found.get("data", []))
                         if m.get("conditionId") == pos["market_id"]]
                if not items:
                    continue
                y, _status = resolve(items[0])
                if y is None:
                    continue
                payout = pos["shares"] if (y == 1) == (pos["direction"] == 1) else 0.0
                ledger.append("resolution", {"market_id": pos["market_id"], "payout": payout,
                                             "net_pnl": payout - pos["cost"] - pos["fee"], "simulated": True})
                counts["resolved"] += 1
                open_pos.remove(pos)
            sleep(poll_seconds)
    except KeyboardInterrupt:
        progress("stopped by user")
    summary = {**counts, "open_positions": len(open_pos), "pending": len(pending)}
    ledger.append("session_end", summary)
    summary["ledger_head"] = ledger.head
    progress(json.dumps(summary, indent=2))
    return summary
