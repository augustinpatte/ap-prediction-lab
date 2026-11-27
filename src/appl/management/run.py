"""Position-management comparison (family P). Identical entries under every policy; SIMULATION ONLY.

E1  dataset A: every calibration-subset market at 72 hours before scheduled end, buy the favorite side.
    A hypothetical, non-informative entry so that management effects are not mixed with entry skill.
    Management trigger: contract price falls 0.10 below the entry price.
E2  dataset B: follow every W2 trade (large, opens or adds to a visible position) in its direction.
    Management trigger: a later large trade (size_z at or above its development 95th percentile) in the same
    market against our direction.
Costs: HYPOTHETICAL half-spread plus fee formula. No quotes exist for either dataset (actual execution
evidence: none). Statistics are event-clustered.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..calibration.stats import ratio_summary
from ..statistics.core import benjamini_hochberg
from .sim import POLICIES, Costs, expected_shortfall, max_drawdown, simulate

STAKE = 10.0
SPLITS = ("development", "validation")
LATENCY_S = 60.0          # hourly grid: the next grid value is the earliest entry or exit
TRIGGER_DROP = 0.10


def _stats(rows: list[dict], policy: str, base="hold"):
    """Per-position arrays for a policy: pnl per share, usd, close time, event."""
    pnl = np.array([r["res"][policy]["pnl"] for r in rows])
    c0 = np.array([r["res"]["_c0"] for r in rows])
    return pnl, STAKE * pnl / c0


def compare(rows: list[dict], policy: str, B: int, seed: int) -> dict:
    ev = np.array([r["event"] for r in rows])
    w = np.array([r["w"] for r in rows])
    pnl_p, usd_p = _stats(rows, policy)
    pnl_h, usd_h = _stats(rows, "hold")
    close = np.array([r["close_t"] for r in rows], float)
    d = ratio_summary(pnl_p - pnl_h, w, ev, B, seed)
    out = {"n_positions": len(rows), "n_clusters": d["n_clusters"],
           "d_ev_per_share": {k: d[k] for k in ("est", "lo", "hi", "p")},
           "ev_policy": float(np.average(pnl_p, weights=w)), "ev_hold": float(np.average(pnl_h, weights=w)),
           "es5_policy_usd": expected_shortfall(usd_p), "es5_hold_usd": expected_shortfall(usd_h),
           "maxdd_policy_usd": max_drawdown(usd_p, close), "maxdd_hold_usd": max_drawdown(usd_h, close)}
    traded = np.array([r["res"][policy]["traded"] for r in rows])
    failed = np.array([bool(r["res"][policy].get("exit_failed")) for r in rows])
    out["turnover_share"] = float(traded.mean())
    out["exit_failed_share"] = float(failed.mean())
    out["profit_given_up_per_share"] = float(np.mean(np.maximum(0, pnl_h - pnl_p)[traded])) if traded.any() else 0.0
    out["mean_extra_capital_per_share"] = float(np.mean([r["res"][policy]["extra_capital"] for r in rows]))
    gaps = [r["res"][policy]["gap"] for r in rows if "gap" in r["res"][policy]]
    out["mean_gap_below_stop_level"] = float(np.mean(gaps)) if gaps else None
    # event bootstrap for expected shortfall and drawdown differences
    ids = np.unique(ev)
    groups = {e: np.flatnonzero(ev == e) for e in ids}
    rng = np.random.default_rng(seed)
    d_es, d_dd = [], []
    for _ in range(B):
        pick = rng.choice(ids, len(ids))
        idx = np.concatenate([groups[e] for e in pick])
        d_es.append(expected_shortfall(usd_p[idx]) - expected_shortfall(usd_h[idx]))
        d_dd.append(max_drawdown(usd_p[idx], close[idx]) - max_drawdown(usd_h[idx], close[idx]))
    for name, draws, est in (("d_es5_usd", d_es, out["es5_policy_usd"] - out["es5_hold_usd"]),
                             ("d_maxdd_usd", d_dd, out["maxdd_policy_usd"] - out["maxdd_hold_usd"])):
        a = np.array(draws)
        p = min(1.0, 2 * min((a <= 0).mean(), (a >= 0).mean()) + 1.0 / (B + 1))
        out[name] = {"est": est, "lo": float(np.quantile(a, 0.025)), "hi": float(np.quantile(a, 0.975)), "p": p}
    return out


def _event_weights(rows):
    from collections import Counter
    n = Counter(r["event"] for r in rows)
    for r in rows:
        r["w"] = 1.0 / n[r["event"]]


def build_e1(cfg, costs_cfg: dict, exit_mult: float = 1.0) -> dict[str, list[dict]]:
    from ..priceset.build import processed_dir
    from ..validation.cal_outcomes import join_outcomes
    d = processed_dir(cfg)
    obs = pl.read_parquet(d / "observations.parquet").filter((pl.col("horizon") == "72h") & pl.col("calib"))
    obs, _ = join_outcomes(cfg, obs)
    hourly = pl.read_parquet(d / "series_hourly.parquet").partition_by("cid", as_dict=True)
    fee = costs_cfg["fee_rate_by_category"]
    out = {s: [] for s in SPLITS}
    for r in obs.iter_rows(named=True):
        part = hourly.get((r["cid"],))
        if part is None:
            continue
        t, p = part["t"].to_numpy(), part["p"].to_numpy()
        i0 = int(np.searchsorted(t, r["t"] + LATENCY_S, side="right"))
        if i0 >= len(t) - 1:
            continue
        fav_a = p[max(i0 - 1, 0)] >= 0.5          # side chosen from the price known at decision time
        q = p if fav_a else 1 - p
        z = r["y"] if fav_a else 1 - r["y"]
        c = Costs(costs_cfg["base_half_spread"], fee.get(r["category"], fee["other"]), 1.0, exit_mult)
        k = None
        below = np.flatnonzero(q[i0 + 1:] <= q[i0] - TRIGGER_DROP)
        if below.size:
            k = i0 + 1 + int(below[0])
        res = simulate(t, q, i0, z, None if k is None else float(t[k]), c, LATENCY_S)
        out[r["split"]].append({"event": r["event_id"], "res": res, "close_t": float(r["E"]), "triggered": k is not None,
                                "entry_t": float(t[i0]), "cat": r["category"], "age_s": r["age_s"],
                                "missing_feature": r["vol_72h"] is None, "activity": r["nchg_72h"],
                                "month": r["month"]})
    for s in out:
        _event_weights(out[s])
    return out


def build_e2(cfg, wallet_study, costs_cfg: dict, exit_mult: float = 1.0) -> dict[str, list[dict]]:
    f = wallet_study.f
    flags = wallet_study.flags()
    big = flags["W1_size"]
    entry = flags["W2_size_new_exposure"]
    mk = f["market_id"].to_numpy()
    t = f["t_ms"].to_numpy()
    side = f["side"].to_numpy()
    last = f["last_px"].to_numpy().astype(float)
    y = f["y"].to_numpy().astype(float)
    fill = f["p_fill"].to_numpy().astype(float)
    split = f["split"].to_numpy()
    ev = f["cluster_id"].to_numpy()
    cat = f["category"].to_numpy()
    fee = costs_cfg["fee_rate_by_category"]
    order = np.lexsort((t, mk))
    out = {s: [] for s in SPLITS}
    starts = {}
    bounds = np.flatnonzero(np.concatenate([[True], mk[order][1:] != mk[order][:-1], [True]]))
    for a, b in zip(bounds[:-1], bounds[1:]):
        idx = order[a:b]
        tt = t[idx] / 1000.0
        bm, sm, lm = big[idx], side[idx], last[idx]
        for pos, k in enumerate(idx):
            if not entry[k] or not np.isfinite(fill[k]) or np.isnan(y[k]) or split[k] not in SPLITS:
                continue
            # path in contract terms for the side we follow
            d = side[k]
            q_all = lm if d == 1 else 1 - lm
            j0 = int(np.searchsorted(tt, tt[pos] + 4.0, side="left"))      # entry = first trade >= t + 4 s
            if j0 >= len(idx) - 1:
                continue
            tp, qp = tt[j0:], q_all[j0:]
            against = np.flatnonzero(bm[j0:] & (sm[j0:] == -d))
            trig = float(tp[against[0]] + 2.0) if against.size else None   # information lag 2 s
            z = y[k] if d == 1 else 1 - y[k]
            c = Costs(costs_cfg["base_half_spread"], fee.get(cat[k], fee["other"]), 1.0, exit_mult)
            res = simulate(tp, qp, 0, z, trig, c, 2.0)
            out[split[k]].append({"event": ev[k], "res": res, "close_t": float(tt[-1]), "triggered": trig is not None})
    for s in out:
        _event_weights(out[s])
    return out


def run(cfg, wallet_study=None, B: int = 300) -> dict:
    costs_cfg = cfg.prereg_v2["costs_for_sensitivity"]
    sets = {"E1": build_e1(cfg, costs_cfg)}
    if wallet_study is not None:
        sets["E2"] = build_e2(cfg, wallet_study, costs_cfg)
    records, stress = [], {}
    for name, per_split in sets.items():
        for pol in POLICIES[1:]:
            res = {s: compare(per_split[s], pol, B, 11) for s in SPLITS if len(per_split[s]) >= 30}
            for metric, key in (("EV", "d_ev_per_share"), ("ES5", "d_es5_usd"), ("MAXDD", "d_maxdd_usd")):
                results = {s: {"diff_n_clusters": r["n_clusters"], "diff_est": r[key]["est"], "diff_lo": r[key]["lo"],
                               "diff_hi": r[key]["hi"], "diff_p": r[key]["p"], **{k: v for k, v in r.items() if not isinstance(v, dict)}}
                           for s, r in res.items()}
                n_dev = (results.get("development") or {}).get("diff_n_clusters", 0)
                records.append({"experiment_id": f"P|{name}|{pol}|{metric}", "family": "P_management",
                                "hypothesis": f"{name}: policy {pol} changes {metric} relative to hold on identical entries",
                                "params": {"entry_set": name, "policy": pol, "metric": metric}, "results": results,
                                "status": "executed" if n_dev >= 30 else "insufficient_clusters", "min_clusters": 30})
    # stress: exits cost 1x, 2x, 4x the entry half-spread (E1 only, development)
    for m in (1.0, 2.0, 4.0):
        rows = build_e1(cfg, costs_cfg, m)["development"]
        if len(rows) >= 30:
            stress[f"exit_spread_x{m}"] = {p: compare(rows, p, 100, 3)["d_ev_per_share"] for p in ("full_exit", "stop_loss", "hedge_full")}
    for s in SPLITS:
        ids, ps = [], []
        for r in records:
            p = (r["results"].get(s) or {}).get("diff_p")
            if r["status"] == "executed" and p is not None and np.isfinite(p):
                ids.append(r["experiment_id"]), ps.append(p)
        q = dict(zip(ids, benjamini_hochberg(np.array(ps)).tolist())) if ps else {}
        for r in records:
            r.setdefault("q", {})[s] = q.get(r["experiment_id"])
    return {"records": records, "stress_exit_spread_E1_development": stress,
            "n_positions": {n: {s: len(v[s]) for s in SPLITS} for n, v in sets.items()},
            "assumptions": {"stake_usd": STAKE, "latency_s_E1": LATENCY_S, "trigger_drop": TRIGGER_DROP,
                            "drawdown": "sequential by close time, no concurrency model: a lower bound",
                            "actual_execution_evidence": "none"}}
