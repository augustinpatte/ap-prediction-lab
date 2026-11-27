"""Execution-quality statistics from Dataset D (live order-book snapshots). Evidence level for what is measured here:
descriptive facts about live books at the time of collection (prospective, L3-type quotes), NOT evidence about any
past period and NOT a candidate evaluation. Used to anchor the half-spread assumption of the L2 simulations, via an
amendment written BEFORE any A2 outcome is read."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np

FOLDED = [(0.0, 0.10), (0.10, 0.25), (0.25, 0.40), (0.40, 0.5000001)]


def load(seg: Path) -> tuple[list[dict], dict]:
    rows, meta = [], {}
    for line in gzip.open(seg, "rt"):
        r = json.loads(line)
        if r["kind"] == "book":
            rows.append(r)
        elif r["kind"] in ("run_start", "run_end"):
            meta[r["kind"]] = r
    return rows, meta


def expand_unchanged(rows: list[dict]) -> list[dict]:
    """Unchanged rows carry no levels: copy the quote fields from the last changed row of the same token."""
    last, out = {}, []
    keys = ("best_bid", "best_ask", "bids", "asks", "bid_depth_1c", "ask_depth_1c", "bid_depth_2c", "ask_depth_2c",
            "bid_depth_5c", "ask_depth_5c", "n_bid_levels", "n_ask_levels", "crossed", "tick_size", "min_order_size")
    for r in rows:
        if r.get("unchanged") and r["token"] in last:
            r = {**r, **{k: last[r["token"]][k] for k in keys}}
        elif "best_bid" in r:
            last[r["token"]] = r
        out.append(r)
    return out


def fold(p: float) -> float:
    return min(p, 1.0 - p)


def summarize(rows: list[dict], meta: dict) -> dict:
    rows = expand_unchanged(rows)
    two = [r for r in rows if r.get("best_bid") is not None and r.get("best_ask") is not None and not r.get("crossed")]
    out = {"n_snapshots": len(rows), "n_two_sided": len(two), "tokens": len({r["token"] for r in rows}),
           "one_sided_share": float(np.mean([r.get("best_bid") is None or r.get("best_ask") is None for r in rows])) if rows else None,
           "crossed_share": float(np.mean([bool(r.get("crossed")) for r in rows])) if rows else None,
           "unchanged_share": float(np.mean([bool(r.get("unchanged")) for r in rows])) if rows else None,
           "gap_flags": int(sum(bool(r.get("gap_flag")) for r in rows)), "clock": {k: meta.get(k, {}).get("clock") for k in meta}}
    age = [r["local_recv_ms"] - r["srv_book_ts_ms"] for r in rows if r.get("srv_book_ts_ms")]
    if age:
        out["book_timestamp_age_ms_vs_local_receipt"] = {"p10": float(np.percentile(age, 10)), "median": float(np.median(age)),
                                                         "p90": float(np.percentile(age, 90)), "p99": float(np.percentile(age, 99))}
    by = {}
    for lo, hi in FOLDED:
        sel = [r for r in two if lo <= fold((r["best_bid"] + r["best_ask"]) / 2) < hi]
        if not sel:
            continue
        sp = np.array([r["best_ask"] - r["best_bid"] for r in sel])
        d1 = np.array([min(r["ask_depth_1c"], r["bid_depth_1c"]) for r in sel])
        by[f"{lo:.2f}-{min(hi, 0.5):.2f}"] = {
            "n": len(sel), "tokens": len({r["token"] for r in sel}), "half_spread_median": float(np.median(sp) / 2),
            "half_spread_p25": float(np.percentile(sp, 25) / 2), "half_spread_p75": float(np.percentile(sp, 75) / 2),
            "half_spread_p90": float(np.percentile(sp, 90) / 2), "ask_depth_1c_median_shares": float(np.median([r["ask_depth_1c"] for r in sel])),
            "ask_depth_5c_median_shares": float(np.median([r["ask_depth_5c"] for r in sel])),
            "ask_depth_1c_p10_shares": float(np.percentile([r["ask_depth_1c"] for r in sel], 10)),
            "share_depth_1c_below_100_shares": float(np.mean([r["ask_depth_1c"] < 100 for r in sel]))}
    out["by_folded_price_band"] = by
    return out


def bands_from_summary(s: dict, floor: float = 0.0) -> list[tuple[float, float, float]]:
    """Unfolded (lo, hi, half_spread) bands on the price of the side bought, from the folded medians."""
    out = []
    for (lo, hi) in FOLDED:
        key = f"{lo:.2f}-{min(hi, 0.5):.2f}"
        if key not in s["by_folded_price_band"]:
            continue
        hs = max(s["by_folded_price_band"][key]["half_spread_median"], floor)
        hi_c = min(hi, 0.5)
        out.append((lo, hi_c, hs))
        out.append((1.0 - hi_c, 1.0 - lo, hs))
    return sorted(set(out))
