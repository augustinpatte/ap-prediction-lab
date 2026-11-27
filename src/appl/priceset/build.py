"""Turn raw dataset A files into parquet tables.

Reads ONLY data/raw/priceset (research and validation events). Events of the sealed final period live under
data/protected/ and are never opened here. Outcomes are written to their own file, and the only module
allowed to read that file is validation/cal_outcomes.py (tested).

Outcome parsing is explicit: outcomePrices is parsed as JSON strings, then floats, then compared to exactly
[1, 0] or [0, 1]. No type-guessing reader ever sees an outcome column.
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np
import polars as pl

from ..config import Config
from ..normalization.polymarket import parse_time_ms

OUTCOME_FILE = "outcomes_research.parquet"


def processed_dir(cfg: Config, name: str = "priceset") -> Path:
    return cfg.path("data", "processed", name)


def parse_outcome(raw_prices, closed) -> tuple[int | None, str]:
    """(1 if the FIRST outcome won, 0 if the second won, None otherwise) plus the reason."""
    if not closed:
        return None, "not_closed"
    try:
        v = json.loads(raw_prices) if isinstance(raw_prices, str) else list(raw_prices or [])
        v = [float(x) for x in v]
    except (ValueError, TypeError):
        return None, "unparseable"
    if len(v) != 2:
        return None, "not_two_outcomes"
    if v == [1.0, 0.0]:
        return 1, "ok"
    if v == [0.0, 1.0]:
        return 0, "ok"
    return None, "ambiguous_or_split"


def load_raw_events(cfg: Config, name: str = "priceset") -> list[dict]:
    f = cfg.path("data", "raw", name, "events.jsonl")
    return [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.exists() else []


def build(cfg: Config, progress=print, name: str = "priceset") -> dict:
    out = processed_dir(cfg, name)
    out.mkdir(parents=True, exist_ok=True)
    events = load_raw_events(cfg, name)
    assert all(e["split"] != "final" for e in events), "protected events leaked into the research directory"
    ev_rows, mk_rows, oc_rows = [], [], []
    ser = {"d": [], "h": [], "m": []}
    stats = {"events": len(events), "markets": 0, "no_series_file": 0, "no_token": 0, "series_error": 0,
             "outcome_reasons": {}}
    series_dir = cfg.path("data", "raw", name, "series")
    for e in events:
        ev_rows.append({"event_id": e["id"], "category": e["category"], "split": e["split"],
                        "end_ts": (parse_time_ms(e.get("endDate")) or 0) // 1000, "partial": bool(e["partial"]),
                        "n_markets_listed": e["n_markets_listed"], "neg_risk": bool(e.get("negRisk")),
                        "listing_tag": e["listing_tag"], "title": e.get("title", "")})
        for m in e["markets"]:
            cid = m["conditionId"]
            stats["markets"] += 1
            f = series_dir / f"{cid}.json.gz"
            doc = json.loads(gzip.open(f, "rt").read()) if f.exists() else None
            has = {"d": False, "h": False, "m": False}
            if doc is None:
                stats["no_series_file"] += 1
            elif doc.get("no_token"):
                stats["no_token"] += 1
            else:
                for kind, key in (("d", "daily"), ("h", "hourly"), ("m", "five")):
                    blk = doc.get(key)
                    if blk is None:
                        continue
                    if blk.get("error"):
                        stats["series_error"] += 1
                    pts = blk.get("pts") or []
                    if pts:
                        has[kind] = True
                        ser[kind].append(pl.DataFrame({"cid": [cid] * len(pts), "t": [p[0] for p in pts],
                                                       "p": [p[1] for p in pts]},
                                                      schema={"cid": pl.Utf8, "t": pl.Int64, "p": pl.Float64}))
            closed_ts = parse_time_ms(m.get("closedTime"))
            start_ts = parse_time_ms(m.get("startDate") or m.get("createdAt"))
            end_ts = parse_time_ms(m.get("endDate")) or parse_time_ms(e.get("endDate"))
            mk_rows.append({"cid": cid, "event_id": e["id"], "category": e["category"], "split": e["split"],
                            "calib": bool(m.get("calib")), "yes_no_labels": bool(m.get("yes_no_labels")),
                            "start_ts": None if start_ts is None else start_ts // 1000,
                            "end_ts": None if end_ts is None else end_ts // 1000,
                            "closed_ts": None if closed_ts is None else closed_ts // 1000,
                            "group_title": m.get("groupItemTitle") or "", "question": m.get("question") or "",
                            "fees_enabled": m.get("feesEnabled"), "has_daily": has["d"],
                            "has_hourly": has["h"], "has_five": has["m"]})
            y, why = parse_outcome(m.get("outcomePrices"), m.get("closed"))
            stats["outcome_reasons"][why] = stats["outcome_reasons"].get(why, 0) + 1
            oc_rows.append({"cid": cid, "y_first": y, "status": why})
    pl.DataFrame(ev_rows).write_parquet(out / "events.parquet")
    pl.DataFrame(mk_rows, schema_overrides={"fees_enabled": pl.Boolean}).write_parquet(out / "markets.parquet")
    pl.DataFrame(oc_rows, schema={"cid": pl.Utf8, "y_first": pl.Int64, "status": pl.Utf8}).write_parquet(out / OUTCOME_FILE)
    for kind, name in (("d", "series_daily"), ("h", "series_hourly"), ("m", "series_five")):
        df = pl.concat(ser[kind]) if ser[kind] else pl.DataFrame(schema={"cid": pl.Utf8, "t": pl.Int64, "p": pl.Float64})
        df.sort(["cid", "t"]).write_parquet(out / f"{name}.parquet")
        stats[name + "_rows"] = df.height
    (out / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True))
    progress(f"priceset built: {stats}")
    return stats
