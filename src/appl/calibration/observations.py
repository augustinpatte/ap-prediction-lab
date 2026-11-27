"""Point-in-time observations for the calibration engine.

For every sampled market and every pre-registered horizon h the decision time is t = E - h, where E is the
scheduled end recorded in the listing. NEVER the actual resolution time: closedTime is used only to ask
"was the market still open at t", which a trader could see at t because a closed market stops trading.

The observation carries NO outcome. Outcomes are joined later through validation/cal_outcomes.py.
Every feature uses grid values at or before t. A test (tests/test_calibration_observations.py) checks that
changing any value after t changes nothing.

Series choice (amendment V2-A2): the finest series that covers t. Five-minute grid covers [E-2d, E], hourly
covers [E-14d, E], daily covers the whole life. Maximum accepted age of the grid value used at t:
five-minute 15 min, hourly 2 h, daily 36 h.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..priceset.build import processed_dir

HORIZONS = {"30d": 30 * 86400, "14d": 14 * 86400, "7d": 7 * 86400, "72h": 72 * 3600,
            "24h": 24 * 3600, "6h": 6 * 3600, "1h": 3600}
WINDOWS = {"1h": 3600, "6h": 6 * 3600, "24h": 24 * 3600, "72h": 72 * 3600, "7d": 7 * 86400}
MAX_AGE = {"m": 15 * 60, "h": 2 * 3600, "d": 36 * 3600}
STEP = {"m": 300, "h": 3600, "d": 86400}
COVER = {"m": 2 * 86400, "h": 14 * 86400, "d": None}     # window start before E (None: whole life)
MIN_HISTORY = 86400
EXTREME = 0.97


class Series:
    __slots__ = ("t", "p")

    def __init__(self, t: np.ndarray, p: np.ndarray):
        self.t, self.p = t, p


def _price_at(s: Series | None, t: float, E: float, kind: str):
    """(price, age_seconds) of the last grid value at or before t, or None."""
    if s is None or s.t.size == 0:
        return None
    if COVER[kind] is not None and t < E - COVER[kind]:
        return None
    i = int(np.searchsorted(s.t, t, side="right")) - 1
    if i < 0 or t - s.t[i] > MAX_AGE[kind]:
        return None
    return float(s.p[i]), float(t - s.t[i])


def window_stats(series: dict[str, Series | None], t: float, E: float, w: int):
    """(vol per sqrt hour, fraction of steps with a change, number of changes, n steps, kind) over (t-w, t].

    Uses the finest grid whose coverage includes t-w and whose step fits at least 2 values in the window."""
    for kind in ("m", "h", "d"):
        s = series.get(kind)
        if s is None or s.t.size < 2:
            continue
        if COVER[kind] is not None and t - w < E - COVER[kind]:
            continue
        if w < 2 * STEP[kind]:
            continue
        hi = int(np.searchsorted(s.t, t, side="right"))
        lo = int(np.searchsorted(s.t, t - w, side="right"))
        if hi - lo < 2 or (hi - lo) < 0.5 * w / STEP[kind]:
            continue
        v = s.p[max(lo - 1, 0):hi]          # include the value just before the window to get the first change
        d = np.diff(v)
        if d.size < 2:
            continue
        sd = float(np.std(d, ddof=1)) / np.sqrt(STEP[kind] / 3600)
        ch = int(np.sum(np.abs(d) > 1e-9))
        return sd, ch / d.size, ch, int(d.size), kind
    return None


def stale_and_extreme(series, t, E, p):
    """(stale24, extreme_stable). Both from the previous 24 hours only."""
    for kind in ("h", "m", "d"):
        s = series.get(kind)
        if s is None or s.t.size < 2:
            continue
        if COVER[kind] is not None and t - 86400 < E - COVER[kind]:
            continue
        hi = int(np.searchsorted(s.t, t, side="right"))
        lo = int(np.searchsorted(s.t, t - 86400, side="right"))
        if hi - lo < 2:
            continue
        v = s.p[lo:hi]
        stale = bool(np.all(np.abs(np.diff(v)) <= 1e-9))
        ext = bool((p >= EXTREME and v.min() >= EXTREME) or (p <= 1 - EXTREME and v.max() <= 1 - EXTREME))
        return stale, ext
    return None, None


def build_for_market(m: dict, series: dict[str, Series | None], horizons=HORIZONS) -> tuple[list[dict], dict]:
    """Observations for one market plus a counter of exclusion reasons (per horizon)."""
    rows, why = [], {}
    E = m["end_ts"]
    for hname, h in horizons.items():
        t = E - h
        def skip(reason):
            why[(hname, reason)] = why.get((hname, reason), 0) + 1
        if m["start_ts"] is None or m["start_ts"] > t - MIN_HISTORY:
            skip("too_young_or_no_start")
            continue
        if m["closed_ts"] is None:
            skip("no_close_time")
            continue
        if m["closed_ts"] <= t:
            skip("closed_before_t")
            continue
        got = None
        for kind in ("m", "h", "d"):
            got = _price_at(series.get(kind), t, E, kind)
            if got:
                price_kind = kind
                break
        if not got:
            skip("no_price_at_t")
            continue
        p, age = got
        row = {"cid": m["cid"], "event_id": m["event_id"], "category": m["category"], "split": m["split"],
               "calib": m["calib"], "yes_no_labels": m["yes_no_labels"], "horizon": hname, "t": int(t),
               "E": int(E), "p": p, "age_s": age, "price_kind": price_kind,
               "market_age_days": (t - m["start_ts"]) / 86400.0, "month": _month(E)}
        for wname, w in WINDOWS.items():
            ws = window_stats(series, t, E, w)
            row[f"vol_{wname}"] = ws[0] if ws else None
            row[f"actfrac_{wname}"] = ws[1] if ws else None
            row[f"nchg_{wname}"] = ws[2] if ws else None
            row[f"nsteps_{wname}"] = ws[3] if ws else None
            row[f"volkind_{wname}"] = ws[4] if ws else None
        st, ex = stale_and_extreme(series, t, E, p)
        row["stale24"], row["extreme_stable"] = st, ex
        rows.append(row)
    return rows, why


def _month(ts: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m")


def build_all(cfg, progress=print, name: str = "priceset") -> pl.DataFrame:
    d = processed_dir(cfg, name)
    mk = pl.read_parquet(d / "markets.parquet")
    raw = {k: pl.read_parquet(d / f"series_{n}.parquet").partition_by("cid", as_dict=True)
           for k, n in (("d", "daily"), ("h", "hourly"), ("m", "five"))}
    rows, why = [], {}
    for m in mk.iter_rows(named=True):
        series = {}
        for k in ("d", "h", "m"):
            part = raw[k].get((m["cid"],))
            series[k] = Series(part["t"].to_numpy(), part["p"].to_numpy()) if part is not None else None
        r, w = build_for_market(m, series)
        rows += r
        for key, v in w.items():
            why[key] = why.get(key, 0) + v
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_parquet(d / "observations.parquet")
    excl = {f"{h}|{r}": v for (h, r), v in sorted(why.items())}
    import json
    (d / "observation_exclusions.json").write_text(json.dumps(excl, indent=1))
    progress(f"observations: {df.height} rows from {mk.height} markets; exclusions in observation_exclusions.json")
    return df
