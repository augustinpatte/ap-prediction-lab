"""Dataset B wallet studies: abnormal behaviour versus matched ordinary activity (families W and R).

Definitions (config/preregistration_v2.yaml, amendment V2-A3):
  decision time      trade time + 2 s information lag (ASSUMED: the API availability delay is unverified)
  fill (proxy)       first trade in the market at or after decision time + 2 s latency, at most 300 s later
                     (trades-only data: NOT an executable book fill)
  p_before           price of the last earlier trade block, YES terms
  immediate impact   d * (last_px - p_before)            mechanical effect of the trade itself
  persistent  P(h)   d * (price(t+h) - p_before)         displacement that is still there at t+h
  drift       D(h)   d * (price(t+h) - last_px)          movement AFTER the trade's own impact
                     (-D is the temporary reversal of the immediate impact)
  edge               d * (y - fill price)                gross, before fees; y enters only here
Inference: whole event clusters, causal weights w = 10 / (10 + earlier signals in the cluster).
Association only. No causal claim, and market making, hedging, inventory rebalancing and manipulation
cannot be separated from these data.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..calibration.stats import contrast_summary, ratio_summary
from ..statistics.core import benjamini_hochberg, causal_weights
from .abnormal import MIN_SIZE_HISTORY

HORIZONS_S = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "6h": 21600, "24h": 86400}
INFO_LAG_MS, LATENCY_MS, MAX_WAIT_MS = 2000, 2000, 300_000
MID = (0.05, 0.95)
SPLITS = ("development", "validation")
FEATURE_GROUPS = ["W1_size", "W2_size_new_exposure", "W3_size_reduction", "W4_event_concentration",
                  "W5_direction_change", "W6_frequency_jump"]


def price_responses(f: pl.DataFrame) -> pl.DataFrame:
    """Adds p_before, p_fill, imm and P_*, D_* columns. Uses LATER trades of the same market on purpose:
    these are outcome measures of the event study, never inputs to a signal."""
    f = f.sort(["market_id", "t_ms", "seq"])
    n = f.height
    mk = f["market_id"].to_numpy()
    t = f["t_ms"].to_numpy()
    last = f["last_px"].to_numpy().astype(float)
    vw = f["vwap"].to_numpy().astype(float)
    d = f["side"].to_numpy().astype(float)
    pre = f["pre_bid"].to_numpy().astype(float)
    cols = {k: np.full(n, np.nan) for k in
            ["p_fill", "imm"] + [f"P_{h}" for h in HORIZONS_S] + [f"D_{h}" for h in HORIZONS_S]}
    bounds = np.flatnonzero(np.concatenate([[True], mk[1:] != mk[:-1], [True]]))
    for a, b in zip(bounds[:-1], bounds[1:]):
        tt, ll, vv = t[a:b], last[a:b], vw[a:b]
        end_t = tt[-1]
        j = np.searchsorted(tt, tt + INFO_LAG_MS + LATENCY_MS, side="left")
        ok = (j < len(tt))
        jj = np.minimum(j, len(tt) - 1)
        ok &= (tt[jj] - tt) <= MAX_WAIT_MS + INFO_LAG_MS + LATENCY_MS
        cols["p_fill"][a:b] = np.where(ok, vv[jj], np.nan)
        cols["imm"][a:b] = d[a:b] * (ll - pre[a:b])
        for h, sec in HORIZONS_S.items():
            idx = np.searchsorted(tt, tt + sec * 1000, side="right") - 1
            valid = (tt + sec * 1000) <= end_t
            px = ll[np.maximum(idx, 0)]
            cols[f"P_{h}"][a:b] = np.where(valid, d[a:b] * (px - pre[a:b]), np.nan)
            cols[f"D_{h}"][a:b] = np.where(valid, d[a:b] * (px - ll), np.nan)
    f = f.hstack([pl.Series(k, v) for k, v in cols.items()])
    f = f.with_columns(pl.col("pre_bid").alias("p_before"))
    return f


def add_outcome(f: pl.DataFrame, outcomes: pl.DataFrame) -> pl.DataFrame:
    """The ONLY place a resolution outcome touches wallet trades (the outcome table comes from the gateway)."""
    j = f.join(outcomes.select("market_id", "y"), on="market_id", how="left")
    edge = j["side"].cast(pl.Float64) * (j["y"].cast(pl.Float64) - j["p_fill"])
    return j.with_columns(edge.alias("edge"))


def strata(f: pl.DataFrame) -> pl.DataFrame:
    tte = (pl.col("secs_to_sched_close"))
    return f.with_columns(
        (pl.col("p_before") * 10).floor().clip(0, 9).cast(pl.Int8).alias("s_p"),
        pl.when(tte.is_null()).then(pl.lit(-1)).when(tte < 3600).then(pl.lit(0)).when(tte < 21600).then(pl.lit(1))
        .when(tte < 86400).then(pl.lit(2)).when(tte < 259200).then(pl.lit(3)).when(tte < 604800).then(pl.lit(4))
        .otherwise(pl.lit(5)).alias("s_tte"),
        pl.when(pl.col("nord_3600") < 1).then(pl.lit(0)).when(pl.col("nord_3600") < 5).then(pl.lit(1))
        .when(pl.col("nord_3600") < 20).then(pl.lit(2)).otherwise(pl.lit(3)).alias("s_act"),
        pl.when(pl.col("range_1800").is_null()).then(pl.lit(-1)).when(pl.col("range_1800") < 0.01).then(pl.lit(0))
        .when(pl.col("range_1800") < 0.03).then(pl.lit(1)).when(pl.col("range_1800") < 0.10).then(pl.lit(2))
        .otherwise(pl.lit(3)).alias("s_rng"),
        pl.when(pl.col("notional") < 10).then(pl.lit(0)).when(pl.col("notional") < 50).then(pl.lit(1))
        .when(pl.col("notional") < 200).then(pl.lit(2)).when(pl.col("notional") < 1000).then(pl.lit(3))
        .otherwise(pl.lit(4)).alias("s_size"),
    ).with_columns(pl.concat_str(["s_p", "category", "s_tte", "s_act", "s_rng", "s_size"], separator="|").alias("stratum"))


OUTCOMES = ["edge"] + [f"P_{h}" for h in HORIZONS_S] + [f"D_{h}" for h in HORIZONS_S]


class WalletStudy:
    def __init__(self, cfg, features: pl.DataFrame, outcomes: pl.DataFrame, splits: pl.DataFrame, B: int = 2000):
        self.cfg, self.B = cfg, B
        self.p2 = cfg.prereg_v2
        f = price_responses(features)
        f = f.join(splits.select("market_id", "split"), on="market_id", how="left")
        assert set(f["split"].drop_nulls().unique().to_list()) <= set(SPLITS), "final-period trades reached the study"
        f = add_outcome(f, outcomes)
        f = strata(f).sort(["t_ms", "market_id", "seq"])
        self.f = f
        self.records: list[dict] = []
        self.coverage = {}

    # ---- flags -------------------------------------------------------------------------------------
    def base_mask(self) -> np.ndarray:
        f = self.f
        p = f["p_before"].to_numpy()
        return (f["w_n_prior"].to_numpy() >= MIN_SIZE_HISTORY) & np.isfinite(p) & (p >= MID[0]) & (p <= MID[1])

    def thresholds(self):
        f, base = self.f, self.base_mask()
        dev = base & (f["split"].to_numpy() == "development")
        q = lambda col: float(np.nanquantile(f[col].to_numpy().astype(float)[dev & np.isfinite(f[col].to_numpy().astype(float))], 0.95))
        self.th = {"size_z_p95": q("size_z"), "conc_event_p95": q("conc_event"), "freq_ratio_p95": q("freq_ratio")}
        return self.th

    def flags(self) -> dict[str, np.ndarray]:
        f, base, th = self.f, self.base_mask(), self.thresholds()
        sz = np.nan_to_num(f["size_z"].to_numpy().astype(float), nan=-9)
        ce = np.nan_to_num(f["conc_event"].to_numpy().astype(float), nan=-9)
        fr = np.nan_to_num(f["freq_ratio"].to_numpy().astype(float), nan=-9)
        act = f["action"].to_numpy()
        big = sz >= th["size_z_p95"]
        return {"W1_size": base & big,
                "W2_size_new_exposure": base & big & np.isin(act, ("open", "add")),
                "W3_size_reduction": base & big & np.isin(act, ("reduce", "flip")),
                "W4_event_concentration": base & (ce >= th["conc_event_p95"]),
                "W5_direction_change": base & f["dir_change"].to_numpy(),
                "W6_frequency_jump": base & (fr >= th["freq_ratio_p95"])}

    # ---- matched controls ----------------------------------------------------------------------------
    def control_means(self, pool_mask: np.ndarray, split: str, flagged_idx: np.ndarray) -> np.ndarray:
        """For each flagged trade: mean of each outcome over ordinary trades in the same stratum and split,
        drawn from OTHER event clusters. Returns (n_flagged, len(OUTCOMES)); NaN if fewer than 5 controls."""
        f = self.f
        in_split = f["split"].to_numpy() == split
        pool = f.filter(pl.Series(pool_mask & in_split)).select(["stratum", "cluster_id"] + OUTCOMES)
        sums = [(pl.col(o).fill_nan(None).fill_null(0.0)).sum().alias(f"s_{o}") for o in OUTCOMES]
        cnts = [pl.col(o).fill_nan(None).is_not_null().sum().alias(f"n_{o}") for o in OUTCOMES]
        by_s = pool.group_by("stratum").agg(sums + cnts)
        by_sc = pool.group_by(["stratum", "cluster_id"]).agg(sums + cnts)
        fl = f[flagged_idx].select(["stratum", "cluster_id"]).with_row_index("_i")
        j = (fl.join(by_s, on="stratum", how="left")
             .join(by_sc, on=["stratum", "cluster_id"], how="left", suffix="_c").sort("_i"))
        out = np.full((len(flagged_idx), len(OUTCOMES)), np.nan)
        for k, o in enumerate(OUTCOMES):
            s = j[f"s_{o}"].to_numpy().astype(float) - np.nan_to_num(j[f"s_{o}_c"].to_numpy().astype(float))
            n = j[f"n_{o}"].to_numpy().astype(float) - np.nan_to_num(j[f"n_{o}_c"].to_numpy().astype(float))
            with np.errstate(invalid="ignore", divide="ignore"):
                out[:, k] = np.where(n >= 5, s / n, np.nan)
        return out

    def test_group(self, name: str, flag: np.ndarray, extra_mask: np.ndarray | None = None):
        """Returns {split: {outcome: summary}} for one registered feature group."""
        f = self.f
        base = self.base_mask()
        res = {}
        for s in SPLITS:
            sel = flag & (f["split"].to_numpy() == s)
            if extra_mask is not None:
                sel &= extra_mask
            idx = np.flatnonzero(sel)
            if len(idx) == 0:
                res[s] = {"n_flagged": 0}
                continue
            sub = f[idx]
            cl = sub["cluster_id"].to_numpy()
            w = causal_weights(cl)                       # idx is in time order: tape was sorted by t_ms
            ctrl = self.control_means(base & ~flag, s, idx)
            entry = {"n_flagged": int(len(idx)), "n_clusters": int(len(np.unique(cl)))}
            for k, o in enumerate(OUTCOMES):
                x = sub[o].to_numpy().astype(float)
                v = x - ctrl[:, k]
                r = ratio_summary(v, w, cl, self.B, 7)
                ok = np.isfinite(v)
                entry[o] = {"est": r["est"], "lo": r["lo"], "hi": r["hi"], "p": r["p"], "n_clusters": r["n_clusters"],
                            "n_matched": int(ok.sum()),
                            "flagged_mean": float(np.average(x[ok], weights=w[ok])) if ok.any() else np.nan,
                            "control_mean": float(np.average(ctrl[ok, k], weights=w[ok])) if ok.any() else np.nan}
            # net of assumed costs for the resolution edge (HYPOTHETICAL SENSITIVITY on a trades-only proxy fill)
            fee = self.p2["costs_for_sensitivity"]["fee_rate_by_category"]
            rate = np.array([fee.get(c, fee["other"]) for c in sub["category"].to_list()])
            p_fill = sub["p_fill"].to_numpy().astype(float)
            grid = {}
            for fm in self.p2["costs_for_sensitivity"]["fee_multiplier_grid"]:
                net = sub["edge"].to_numpy().astype(float) - fm * rate * p_fill * (1 - p_fill) - 0.01
                rr = ratio_summary(net, w, cl, self.B, 8)
                grid[f"fee{fm}"] = {k: rr[k] for k in ("est", "lo", "hi", "p")}
            entry["edge_net_of_fee_and_1c_slippage"] = grid
            res[s] = entry
        return res

    def w_family(self):
        flags = self.flags()
        for name in FEATURE_GROUPS:
            res = self.test_group(name, flags[name])
            for o in OUTCOMES:
                self.records.append(self._record("W_wallet", f"W|{name}|{o}", name, o, res))

    def _record(self, family, eid, name, outcome, res):
        results = {}
        for s, e in res.items():
            if e.get("n_flagged", 0) == 0 or outcome not in e:
                results[s] = {"diff_n_clusters": 0}
                continue
            r = e[outcome]
            results[s] = {"diff_n_clusters": r["n_clusters"], "diff_est": r["est"], "diff_lo": r["lo"],
                          "diff_hi": r["hi"], "diff_p": r["p"], "flagged_mean": r["flagged_mean"],
                          "control_mean": r["control_mean"], "n_flagged": e["n_flagged"], "n_matched": r["n_matched"]}
            if outcome == "edge":
                results[s]["edge_net"] = e["edge_net_of_fee_and_1c_slippage"]
        n_dev = results.get("development", {}).get("diff_n_clusters", 0) or 0
        return {"experiment_id": eid, "family": family,
                "hypothesis": f"{name}: {outcome} differs from matched ordinary trades",
                "params": {"feature_group": name, "outcome": outcome, "thresholds": self.th},
                "results": results, "status": "executed" if n_dev >= 20 else "insufficient_clusters", "min_clusters": 20}

    def r_family(self):
        """Wallet feature x regime. Volatility: trailing price-range percentile within category (point in time).
        Activity: orders in the market during the previous hour (a TURNOVER PROXY, not book liquidity)."""
        f, flags = self.f, self.flags()
        base = self.base_mask()
        pct = f["rvpct_1800"].to_numpy().astype(float) if "rvpct_1800" in f.columns else f["rvpct_3600"].to_numpy().astype(float)
        hv = pct >= 0.5
        v_ok = np.isfinite(pct)
        nord = f["nord_3600"].to_numpy().astype(float)
        dev = base & (f["split"].to_numpy() == "development")
        act_cut = float(np.nanmedian(nord[dev]))
        ha = nord >= act_cut
        self.regime_cuts = {"vol_percentile_cut": 0.5, "activity_orders_last_hour_cut": act_cut}
        quads = {"low_act_low_vol": ~ha & ~hv & v_ok, "low_act_high_vol": ~ha & hv & v_ok,
                 "high_act_low_vol": ha & ~hv & v_ok, "high_act_high_vol": ha & hv & v_ok}
        outs = ["edge", "D_1h", "P_1h"]
        for fg in ("W1_size", "W2_size_new_exposure"):
            per_quad = {q: self.test_group(fg, flags[fg], m) for q, m in quads.items()}
            for q, res in per_quad.items():
                for o in outs:
                    self.records.append(self._record("R_interaction", f"R|{fg}|{q}|{o}", fg, o, res))
            # interaction: (low-act high-vol minus low-act low-vol) minus (high-act high-vol minus high-act low-vol)
            for o in outs:
                results = {}
                for s in SPLITS:
                    parts = {}
                    for q, m in quads.items():
                        sel = np.flatnonzero(flags[fg] & m & (f["split"].to_numpy() == s))
                        if len(sel) == 0:
                            continue
                        sub = f[sel]
                        ctrl = self.control_means(base & ~flags[fg], s, sel)
                        k = OUTCOMES.index(o)
                        v = sub[o].to_numpy().astype(float) - ctrl[:, k]
                        parts[q] = (v, causal_weights(sub["cluster_id"].to_numpy()), sub["cluster_id"].to_numpy())
                    if len(parts) < 4 or any(len(np.unique(p[2])) < 5 for p in parts.values()):
                        results[s] = {"diff_n_clusters": 0}
                        continue
                    r = contrast_summary(parts, {"low_act_high_vol": 1, "low_act_low_vol": -1,
                                                 "high_act_high_vol": -1, "high_act_low_vol": 1}, self.B, 9)
                    results[s] = {"diff_n_clusters": r["n_clusters"], "diff_est": r["est"], "diff_lo": r["lo"],
                                  "diff_hi": r["hi"], "diff_p": r["p"]}
                n_dev = results.get("development", {}).get("diff_n_clusters", 0) or 0
                self.records.append({"experiment_id": f"R|{fg}|interaction|{o}", "family": "R_interaction",
                                     "hypothesis": f"{fg}: the volatility effect on {o} differs by activity level",
                                     "params": {"feature_group": fg, "outcome": o}, "results": results,
                                     "status": "executed" if n_dev >= 20 else "insufficient_clusters", "min_clusters": 20})

    def run(self) -> dict:
        self.w_family()
        self.r_family()
        for s in SPLITS:
            ids, ps = [], []
            for r in self.records:
                p = (r["results"].get(s) or {}).get("diff_p")
                if r["status"] == "executed" and p is not None and np.isfinite(p):
                    ids.append(r["experiment_id"]), ps.append(p)
            q = dict(zip(ids, benjamini_hochberg(np.array(ps)).tolist())) if ps else {}
            for r in self.records:
                r.setdefault("q", {})[s] = q.get(r["experiment_id"])
        f = self.f
        base = self.base_mask()
        return {"thresholds": self.th, "regime_cuts": self.regime_cuts, "records": self.records,
                "coverage": {"trades": f.height, "wallets": int(f["wallet"].n_unique()),
                             "trades_with_5_prior_trades": int((f["w_n_prior"] >= MIN_SIZE_HISTORY).sum()),
                             "base_trades_mid_range": int(base.sum()),
                             "median_prior_trades_of_flagged_base": float(np.median(f["w_n_prior"].to_numpy()[base])) if base.any() else None,
                             "markets": int(f["market_id"].n_unique()), "clusters": int(f["cluster_id"].n_unique())},
                "assumptions": {"info_lag_ms": INFO_LAG_MS, "latency_ms": LATENCY_MS, "max_wait_ms": MAX_WAIT_MS,
                                "book_matching": "spread and depth are NOT observable in dataset B and are not matched"}}


def wallet_skill_vs_accounting(f: pl.DataFrame, outcomes: pl.DataFrame, min_markets: int = 5) -> dict:
    """Descriptive, not a test. Skill = mean over events of d*(y - price paid), shrunk. Accounting = USD profit
    of holding every visible taker fill to resolution. Both from taker fills only (maker fills, fees and
    transfers are invisible), so wallet-level profit here is a partial view."""
    j = f.join(outcomes.select("market_id", "y"), on="market_id", how="inner")
    j = j.with_columns((pl.col("side").cast(pl.Float64) * (pl.col("y").cast(pl.Float64) - pl.col("vwap"))).alias("edge"))
    j = j.with_columns((pl.col("edge") * pl.col("shares")).alias("pnl"))
    per_ev = j.group_by(["wallet", "cluster_id"]).agg(pl.col("edge").mean().alias("edge_ev"), pl.col("pnl").sum().alias("pnl"),
                                                     pl.col("market_id").n_unique().alias("m"))
    w = per_ev.group_by("wallet").agg(pl.col("edge_ev").sum().alias("s"), pl.len().alias("events"), pl.col("pnl").sum().alias("pnl"))
    w = w.with_columns((pl.col("s") / (pl.col("events") + 10.0)).alias("skill")).filter(pl.col("events") >= min_markets)
    if w.height < 10:
        return {"wallets": int(w.height), "note": "too few wallets with enough events"}
    from scipy.stats import spearmanr
    rho, p = spearmanr(w["skill"].to_numpy(), w["pnl"].to_numpy())
    sk, pn = w["skill"].to_numpy(), w["pnl"].to_numpy()
    return {"wallets_with_min_events": int(w.height), "min_events": min_markets, "spearman_skill_vs_pnl": float(rho),
            "spearman_p": float(p), "share_positive_skill": float((sk > 0).mean()), "share_positive_pnl": float((pn > 0).mean()),
            "share_positive_pnl_but_nonpositive_skill": float(((pn > 0) & (sk <= 0)).mean()),
            "share_positive_skill_but_nonpositive_pnl": float(((sk > 0) & (pn <= 0)).mean()),
            "median_pnl_usd": float(np.median(pn)), "top_decile_pnl_share_of_positive_total":
                float(np.sort(pn[pn > 0])[::-1][:max(1, int(0.1 * (pn > 0).sum()))].sum() / pn[pn > 0].sum()) if (pn > 0).any() else None,
            "caveat": "taker fills only; no maker fills, fees or transfers; in-sample descriptive statistic, not a forecast test"}
