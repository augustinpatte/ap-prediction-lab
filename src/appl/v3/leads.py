"""Explanations for the five exploratory V2 leads (section 6 of the V3 brief). All on V2 development + validation
data that was already seen, so NOTHING here is independent evidence; it decides which hypotheses are worth freezing."""
from __future__ import annotations

import json

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..config import Config
from ..priceset.build import processed_dir
from ..validation.cal_outcomes import join_outcomes

LEADS = {"L1_sideB_60_30d": ("30d", "B", 0.55, 0.65), "L2_sideB_70_24h": ("24h", "B", 0.65, 0.75),
         "L3_sideB_70_6h": ("6h", "B", 0.65, 0.75), "L4_sideA_90_72h": ("72h", "A", 0.875, 0.925),
         "L5_sideA_98_72h": ("72h", "A", 0.975, 0.985)}


def cell(df: pl.DataFrame, h: str, side: str, lo: float, hi: float, costs, B=1500, seed=0) -> dict:
    r = T.region_table(df, h, side, lo, hi, costs, B, seed)
    keep = ("n_obs", "diff_n_clusters", "diff_est", "diff_lo", "diff_hi", "diff_p", "n_eff_events", "mean_q", "freq")
    return {k: r.get(k) for k in keep}


def run(cfg: Config) -> dict:
    obs = pl.read_parquet(processed_dir(cfg) / "observations.parquet").filter(pl.col("calib"))
    obs, _ = join_outcomes(cfg, obs)
    costs = cfg.prereg_v2["costs_for_sensitivity"]
    out = {"kind": "v3_lead_explanations", "is_independent_evidence": False, "leads": {}}
    for name, (h, side, lo, hi) in LEADS.items():
        r = {"pooled_dev_val": cell(obs, h, side, lo, hi, costs)}
        for s in ("development", "validation"):
            r[s] = cell(obs.filter(pl.col("split") == s), h, side, lo, hi, costs)
        # composition of the cell
        d = obs.filter(pl.col("horizon") == h)
        v = T.contract_view(d, side)
        sub = v.filter(pl.Series(T.region_mask(v["q"].to_numpy(), lo, hi)))
        r["composition"] = {"category_share": {c: round(n / sub.height, 3) for c, n in sub.group_by("category").len().iter_rows()} if sub.height else {},
                            "yes_no_labelled_share": float(sub["yes_no_labels"].mean()) if sub.height else None,
                            "series_used_share": {k: round(n / sub.height, 3) for k, n in sub.group_by("price_kind").len().iter_rows()} if sub.height else {},
                            "stale24_share": float(sub["stale24"].fill_null(False).mean()) if sub.height else None,
                            "extreme_stable_share": float(sub["extreme_stable"].fill_null(False).mean()) if sub.height else None}
        # explanation tests
        e = {}
        e["yes_no_labels_only"] = cell(obs.filter(pl.col("yes_no_labels")), h, side, lo, hi, costs)
        e["named_outcomes_only(sports_style)"] = cell(obs.filter(~pl.col("yes_no_labels")), h, side, lo, hi, costs)
        for c in sorted(obs["category"].unique().to_list()):
            x = cell(obs.filter(pl.col("category") == c), h, side, lo, hi, costs, B=500)
            if (x["diff_n_clusters"] or 0) >= 10:
                e[f"category={c}"] = x
        e["excluding_stale_or_extreme"] = cell(obs.filter(~pl.col("stale24").fill_null(False) & ~pl.col("extreme_stable").fill_null(False)), h, side, lo, hi, costs)
        e["excluding_sports"] = cell(obs.filter(pl.col("category") != "sports"), h, side, lo, hi, costs)
        r["explanations"] = e
        # the mirror cell is the same observations seen from the other side: identical estimate with the opposite sign
        mir_side = "A" if side == "B" else "B"
        r["mirror"] = {"side": mir_side, "level_band": [round(1 - hi, 4), round(1 - lo, 4)],
                       "result": cell(obs, h, mir_side, 1 - hi, 1 - lo, costs, B=500)}
        out["leads"][name] = r
    out["counted_discoveries_after_mirror_merge"] = {
        "note": "B near 60 to 70 percent and A near 30 to 40 percent are one market seen from two sides, with OPPOSITE signs of the gap. L1 to L3 (side B priced 55 to 75 percent): the observed frequency was ABOVE the price, so the mirror contract (first-listed A, priced 25 to 45 percent) won LESS often than priced. L4 and L5 (side A priced 87.5 to 98.5 percent): the observed frequency was ABOVE the price (heavy favourites won slightly MORE often than priced; mirror gaps are negative). V3 text had both statements reversed (corrected in V3.1, see reports/v3_1_quality/v3_report_annotations.md). Signs are read from diff_est of each cell (outcome frequency minus price of the side named in the lead). At most TWO independent patterns, each seen at several horizons of the SAME events."}
    return out
