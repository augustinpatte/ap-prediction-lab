"""Point-in-time features, one row per taker order.

Contract (enforced by tests/test_leakage.py and appl.audit):
  * Input is market metadata, orders and book observations. NEVER outcomes.
  * Every feature of an order at time t0 uses only information stamped < t0, plus the order
    itself and its pre-trade book (both observable at t0).
  * Truncating the data after any time T leaves all features of orders at or before T unchanged.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right, insort
from collections import deque

import numpy as np
import polars as pl

VOL_WINDOWS = (60, 300, 1800, 3600, 21600)
MOMENTUM_WINDOWS = (60, 300, 1800, 3600)
OFI_WINDOWS = (60, 300, 1800)
CLUSTER_WINDOWS = (10, 60)
GRID_BUCKET_S = 600
FORBIDDEN_COLUMNS = {"y", "resolved_ms", "status", "winning_outcome", "volume_usd", "split"}


class RangeQuery:
    """Sparse table for O(1) min/max over a slice."""

    def __init__(self, x: np.ndarray):
        self.mx, self.mn = [x], [x]
        k = 1
        while 2 * k <= len(x):
            self.mx.append(np.maximum(self.mx[-1][:-k], self.mx[-1][k:]))
            self.mn.append(np.minimum(self.mn[-1][:-k], self.mn[-1][k:]))
            k *= 2

    def span(self, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
        """max - min over [lo, hi) for each pair; NaN where empty."""
        out = np.full(len(lo), np.nan)
        n = hi - lo
        ok = n > 0
        if not ok.any():
            return out
        lvl = np.floor(np.log2(n[ok])).astype(int)
        res = np.empty(ok.sum())
        l, h = lo[ok], hi[ok]
        for k in np.unique(lvl):
            m = lvl == k
            res[m] = (np.maximum(self.mx[k][l[m]], self.mx[k][h[m] - (1 << k)])
                      - np.minimum(self.mn[k][l[m]], self.mn[k][h[m] - (1 << k)]))
        out[ok] = res
        return out


def rolling_prior_stats(values: np.ndarray, window: int, min_prior: int) -> tuple[np.ndarray, np.ndarray]:
    """For each i: median of the previous `window` values and share of them strictly below values[i]."""
    n = len(values)
    med = np.full(n, np.nan)
    pct = np.full(n, np.nan)
    ordered: list[float] = []
    queue: deque = deque()
    for i, v in enumerate(values.tolist()):
        m = len(ordered)
        if m >= min_prior:
            med[i] = ordered[m // 2] if m % 2 else 0.5 * (ordered[m // 2 - 1] + ordered[m // 2])
            pct[i] = bisect_left(ordered, v) / m
        insort(ordered, v)
        queue.append(v)
        if len(queue) > window:
            del ordered[bisect_left(ordered, queue.popleft())]
    return med, pct


def trailing_percentile(times: np.ndarray, values: np.ndarray, window: int, min_ref: int = 100) -> np.ndarray:
    """Percentile of values[i] among the last `window` non-NaN values with time STRICTLY < times[i].
    `times` must be sorted ascending."""
    n = len(values)
    out = np.full(n, np.nan)
    ordered: list[float] = []
    queue: deque = deque()
    tl, vl = times.tolist(), values.tolist()
    j = 0
    for i in range(n):
        while j < n and tl[j] < tl[i]:
            v = vl[j]
            if v == v:
                insort(ordered, v)
                queue.append(v)
                if len(queue) > window:
                    del ordered[bisect_left(ordered, queue.popleft())]
            j += 1
        v = vl[i]
        if v == v and len(ordered) >= min_ref:
            # mid-rank, so that heavily tied values (e.g. zero volatility) are not forced to 0
            out[i] = 0.5 * (bisect_left(ordered, v) + bisect_right(ordered, v)) / len(ordered)
    return out


def _market_features(o: dict, ob_t: np.ndarray, ob_mid: np.ndarray, first_obs_t: int,
                     pct_window: int, min_prior: int) -> dict:
    t = o["t_ms"]
    n = len(t)
    f: dict[str, np.ndarray] = {}
    notional, side, shares = o["notional"], o["side"].astype(float), o["shares"]
    bid, ask = o["pre_bid"], o["pre_ask"]
    mid_pre = np.where(~o["pre_crossed"], (bid + ask) / 2.0, np.nan)
    f["mid_pre"] = mid_pre
    f["spread_pre"] = np.where(~o["pre_crossed"], ask - bid, np.nan)
    depth_side = np.where(side == 1, o["pre_depth5_ask"], o["pre_depth5_bid"])
    f["rel_depth"] = np.where(depth_side > 0, shares / np.maximum(depth_side, 1e-9), np.nan)
    tot = o["pre_depth5_bid"] + o["pre_depth5_ask"]
    f["book_imbalance"] = np.where(tot > 0, (o["pre_depth5_bid"] - o["pre_depth5_ask"]) / np.maximum(tot, 1e-9), np.nan)

    med, pct = rolling_prior_stats(notional, pct_window, min_prior)
    f["size_med_prior"] = med
    f["size_rel_median"] = notional / med
    f["size_pct"] = pct

    cum_notional = np.concatenate([[0.0], np.cumsum(notional)])
    cum_signed = np.concatenate([[0.0], np.cumsum(notional * side)])
    idx = np.arange(n)
    before = np.searchsorted(t, t, side="left")  # number of orders strictly earlier in time
    lo1h = np.searchsorted(t, t - 3_600_000, side="left")
    vol1h = cum_notional[before] - cum_notional[lo1h]
    f["rel_volume_1h"] = np.where(vol1h > 0, notional / np.maximum(vol1h, 1e-9), np.nan)

    # mid series strictly before t0
    valid = ~np.isnan(ob_mid)
    vt, vm = ob_t[valid], ob_mid[valid]
    d = np.diff(vm) if len(vm) > 1 else np.array([])
    cs2 = np.concatenate([[0.0], np.cumsum(d * d)])
    rq = RangeQuery(vm) if len(vm) else None
    hi = np.searchsorted(vt, t, side="left")  # observations [0, hi) are strictly before t0
    for w in VOL_WINDOWS:
        lo = np.searchsorted(vt, t - w * 1000, side="left")
        complete = (first_obs_t <= t - w * 1000) & (hi - lo >= 2)
        rv = np.full(n, np.nan)
        if len(vm):
            rv[complete] = np.sqrt(np.maximum(cs2[hi[complete] - 1] - cs2[lo[complete]], 0.0))
        rng = rq.span(lo, hi) if rq is not None else np.full(n, np.nan)
        rng[~complete] = np.nan
        lo_o = np.searchsorted(t, t - w * 1000, side="left")
        f[f"rv_{w}"] = rv
        f[f"range_{w}"] = rng
        f[f"nord_{w}"] = (before - lo_o).astype(float)

    for w in MOMENTUM_WINDOWS:
        j = np.searchsorted(vt, t - w * 1000, side="right") - 1
        past = np.full(n, np.nan)
        past[j >= 0] = vm[j[j >= 0]]
        f[f"mom_{w}"] = mid_pre - past

    for w in OFI_WINDOWS:
        lo = np.searchsorted(t, t - w * 1000, side="left")
        gross = cum_notional[idx + 1] - cum_notional[lo]
        f[f"ofi_{w}"] = np.where(gross > 0, (cum_signed[idx + 1] - cum_signed[lo]) / np.maximum(gross, 1e-9), np.nan)
        f[f"ofi_n_{w}"] = (idx + 1 - lo).astype(float)

    for w in CLUSTER_WINDOWS:
        lo = np.searchsorted(t, t - w * 1000, side="left")
        for sign, name in ((1, "buy"), (-1, "sell")):
            mask = (side == sign).astype(float)
            cc = np.concatenate([[0.0], np.cumsum(mask)])
            cn = np.concatenate([[0.0], np.cumsum(mask * notional)])
            f[f"_cc_{name}_{w}"] = cc[idx + 1] - cc[lo]
            f[f"_cn_{name}_{w}"] = cn[idx + 1] - cn[lo]
        f[f"cluster_n_{w}"] = np.where(side == 1, f.pop(f"_cc_buy_{w}"), f.pop(f"_cc_sell_{w}"))
        f[f"cluster_notional_{w}"] = np.where(side == 1, f.pop(f"_cn_buy_{w}"), f.pop(f"_cn_sell_{w}"))

    bucket = t // (GRID_BUCKET_S * 1000)
    f["is_grid"] = np.concatenate([[True], bucket[1:] != bucket[:-1]]) if n else np.array([], bool)
    return f


def build_features(markets: pl.DataFrame, orders: pl.DataFrame, obs: pl.DataFrame,
                   pct_window: int = 500, min_prior: int = 50, vol_ref_window: int = 2000) -> pl.DataFrame:
    leaked = FORBIDDEN_COLUMNS & (set(markets.columns) | set(orders.columns) | set(obs.columns))
    if leaked:
        raise ValueError(f"outcome-bearing columns passed to feature builder: {sorted(leaked)}")
    orders = orders.sort(["market_id", "t_ms", "seq"])
    obs = obs.select("market_id", "t_ms", "bid", "ask", "crossed").sort("market_id", "t_ms", maintain_order=True)
    obs = obs.with_columns(
        pl.when(~pl.col("crossed")).then((pl.col("bid") + pl.col("ask")) / 2).alias("mid"))
    obs_by = {k[0]: v for k, v in obs.partition_by("market_id", as_dict=True, maintain_order=True).items()}
    frames = []
    num = ("notional", "shares", "pre_bid", "pre_ask", "pre_depth5_bid", "pre_depth5_ask")
    for key, grp in orders.partition_by("market_id", as_dict=True, maintain_order=True).items():
        m = key[0]
        o = {c: grp[c].to_numpy().astype(float) for c in num}
        o["t_ms"] = grp["t_ms"].to_numpy()
        o["side"] = grp["side"].to_numpy()
        o["pre_crossed"] = grp["pre_crossed"].to_numpy()
        ob = obs_by.get(m)
        ob_t = ob["t_ms"].to_numpy() if ob is not None else np.array([], np.int64)
        ob_mid = ob["mid"].to_numpy().astype(float) if ob is not None else np.array([])
        first = int(ob_t[0]) if len(ob_t) else int(o["t_ms"][0])
        feats = _market_features(o, ob_t, ob_mid, first, pct_window, min_prior)
        frames.append(grp.hstack([pl.Series(k, v) for k, v in feats.items()]))
    df = pl.concat(frames)
    meta = markets.select("market_id", "category", "chapter", "cluster_id", "group_id", "scheduled_close_ms")
    df = df.join(meta, on="market_id", how="left")
    df = df.with_columns(
        ((pl.col("scheduled_close_ms") - pl.col("t_ms")) / 1000.0).alias("secs_to_sched_close"))
    # cross-market volatility percentile: same category, strictly earlier observations only
    df = df.sort(["category", "t_ms", "market_id", "seq"])
    cats = df["category"].to_numpy()
    times = df["t_ms"].to_numpy()
    new_cols = {}
    bounds = np.flatnonzero(np.concatenate([[True], cats[1:] != cats[:-1], [True]]))
    for w in VOL_WINDOWS:
        for base in ("rv", "range"):
            if base == "range" and w != 1800:
                continue
            v = df[f"{base}_{w}"].to_numpy().astype(float)
            out = np.full(len(v), np.nan)
            for a, b in zip(bounds[:-1], bounds[1:]):
                out[a:b] = trailing_percentile(times[a:b], v[a:b], vol_ref_window)
            new_cols[f"{base}pct_{w}"] = out
    df = df.hstack([pl.Series(k, v) for k, v in new_cols.items()])
    df = df.with_columns([pl.col(c).fill_nan(None) for c, t in df.schema.items() if t == pl.Float64])
    return df.sort(["t_ms", "market_id", "seq"]).with_row_index("row")
