"""Run the real pipeline on synthetic markets: false-positive rate under the null, detection
rate with planted effects."""
from __future__ import annotations

import json

import numpy as np
import polars as pl

from ..config import Config
from ..execution_simulation.fills import BookStore, ExecParams, execution_table
from ..features.build import build_features
from ..strategies.registry import Columns, apply_variant, build_variants
from ..validation.evaluate import make_context, per_signal, score
from ..validation.splits import assign_splits
from ..wallets.history import add_wallet_features
from .generator import generate

RULES = ("S03-PRIMARY", "S02-pct99", "S01-abs1000", "S11-L300-7c", "S16-w300-60")
WALLET_RULES = ("S06-skill5-ev10", "S08-consensus2-w3600")


def run_one(cfg: Config, seed: int, whale_q: float, skill_q: float, rules) -> dict:
    markets, orders, obs, outcomes = generate(seed, whale_q=whale_q, skill_q=skill_q)
    F = build_features(markets, orders, obs)
    if any(r.startswith(("S06", "S08")) for r in rules):
        F = add_wallet_features(F, outcomes)
    clusters = assign_splits(markets, outcomes, {"development": 1.0, "validation": 0.0, "final": 0.0})
    splits = markets.join(clusters.select("cluster_id", "split"), on="cluster_id").select(
        "market_id", "split")
    ctx = make_context(F, splits, outcomes, {"other": 0.05})
    ex = execution_table(F, BookStore(obs), ExecParams(latency_seconds=2.0))
    cols = Columns(F)
    out = {}
    by_id = {v.experiment_id: v for v in build_variants()}
    for r in rules:
        rows, d = apply_variant(by_id[r], cols)
        s = score(per_signal(ctx, ex, rows, d), None, B=500, P=1000, seed=seed)
        out[r] = {"gross": s["gross"]["mean"], "p_gross": s["gross"]["p"], "net": s["net"]["mean"],
                  "p_net": s["net"]["p"], "n": s["n_signals"]}
    return out


def summarize(runs: list[dict], rules) -> dict:
    out = {}
    for r in rules:
        pg = np.array([x[r]["p_gross"] for x in runs if x[r]["p_gross"] is not None])
        pn = np.array([x[r]["p_net"] for x in runs if x[r]["p_net"] is not None])
        gm = [x[r]["gross"] for x in runs if x[r]["gross"] is not None]
        nm = [x[r]["net"] for x in runs if x[r]["net"] is not None]
        out[r] = {"seeds": len(runs), "evaluable": int(pg.size),
                  "mean_gross": float(np.mean(gm)) if gm else None,
                  "mean_net": float(np.mean(nm)) if nm else None,
                  "share_p_gross_below_05": float(np.mean(pg < 0.05)) if pg.size else None,
                  "share_p_net_below_05": float(np.mean(pn < 0.05)) if pn.size else None}
    return out


def run(cfg: Config, null_seeds: int = 40, effect_seeds: int = 10, progress=print) -> dict:
    out = {"label": "SYNTHETIC DATA - instrument calibration only, not market results"}
    scenarios = (("null", null_seeds, 0.0, 0.0, RULES + WALLET_RULES),
                 ("planted_informed_whales_q0.35", effect_seeds, 0.35, 0.0, RULES),
                 ("planted_skilled_wallets_q0.35", effect_seeds, 0.0, 0.35, WALLET_RULES))
    for name, n, wq, sq, rules in scenarios:
        runs = [run_one(cfg, 1000 + i, wq, sq, rules) for i in range(n)]
        out[name] = summarize(runs, rules)
        progress(f"  synthetic {name}: done ({n} seeds)")
    path = cfg.path("reports", "synthetic_calibration.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2))
    return out
