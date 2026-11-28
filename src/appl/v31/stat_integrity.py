"""Statistical-integrity measurements (V3.1). No new model is trained for any trading purpose and no protected outcome is opened.

1. structure_of_journal: how many INDEPENDENT units a journal really holds (repeated observations, several horizons of one market,
   complementary or related contracts of one event). Reads only identifier, side and timing columns, never an outcome.
2. se_gap: compares the model's own standard error of p_hat (inverse Hessian of a weighted ridge logistic fit, delta method) with an
   event-cluster bootstrap of the same p_hat, on DEVELOPMENT data that were already used for training. The inverse-Hessian figure
   is parameter uncertainty under a correctly specified model with independent weighted rows; it is not predictive uncertainty
   and it does not see event clustering, misspecification or temporal dependence (audit section 10).
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..config import Config
from ..entry_models.em1 import EM1
from ..v3 import pipeline as P


def structure_of_journal(path) -> dict:
    cols = ["accepted", "market_id", "event_id", "horizon", "side", "split", "reason"]
    df = pl.read_ndjson(path, infer_schema_length=None).select(cols)
    acc = df.filter(pl.col("accepted"))
    out = {"journal": str(path).split("/")[-1], "observations": df.height, "observation_distinct_markets": df["market_id"].n_unique(),
           "observation_distinct_events": df["event_id"].n_unique(),
           "observations_per_market_median": float(df.group_by("market_id").len()["len"].median()),
           "horizons": sorted(df["horizon"].unique().to_list())}
    if acc.height:
        per_ev = acc.group_by("event_id").agg(pl.len().alias("n"), pl.col("market_id").n_unique().alias("markets"))
        per_mk = acc.group_by("market_id").agg(pl.len().alias("n"), pl.col("side").n_unique().alias("sides"), pl.col("horizon").n_unique().alias("horizons"))
        w_event = np.ones(per_ev.height)                         # one unit per event after the V3 event weighting (1/n_event per position)
        out["accepted"] = {"positions": acc.height, "distinct_markets": acc["market_id"].n_unique(), "distinct_events": acc["event_id"].n_unique(),
                           "positions_per_event": {"median": float(per_ev["n"].median()), "max": int(per_ev["n"].max()), "p90": float(per_ev["n"].quantile(0.9))},
                           "events_with_more_than_one_market": int((per_ev["markets"] > 1).sum()),
                           "markets_with_positions_at_several_horizons": int((per_mk["horizons"] > 1).sum()),
                           "markets_with_both_sides_held": int((per_mk["sides"] > 1).sum()),
                           "share_of_positions_that_are_not_the_first_in_their_event": float(1 - per_ev.height / acc.height),
                           "kish_effective_events_after_event_weighting": float(w_event.sum() ** 2 / np.sum(w_event ** 2)),
                           "inflation_if_positions_were_treated_as_independent": float(acc.height / per_ev.height)}
    return out


def se_gap(cfg: Config, horizons=("24h", "72h", "7d"), B: int = 40, seed: int = 0, query_p=(0.3, 0.6, 0.9)) -> dict:
    """Event-cluster bootstrap SE of p_hat versus the model's delta-method SE, at a few reference prices (category: most common).
    Fit uses the V3 weighting (T.event_weights). Development and validation outcomes only (already used for training)."""
    pool = P.load_pool(cfg)
    rng = np.random.default_rng(seed)
    res = {}
    for h in horizons:
        d = pool.filter(pl.col("horizon") == h)
        if d.height < 200:
            continue
        cat = d["category"].mode().to_list()[0]
        events = d["event_id"].to_numpy()
        ue = np.unique(events)
        full = EM1().fit(d, T.event_weights(d))
        q = pl.DataFrame({"p": list(query_p), "category": [cat] * len(query_p), "event_id": ["q"] * len(query_p), "vol_72h": [0.1] * len(query_p), "actfrac_72h": [0.3] * len(query_p)})
        p0, se0 = full.predict(q)
        draws = []
        idx_by_event = {e: np.flatnonzero(events == e) for e in ue}
        for _ in range(B):
            pick = rng.choice(ue, size=len(ue), replace=True)
            idx = np.concatenate([idx_by_event[e] for e in pick])
            sub = d[idx.tolist()].with_columns(pl.Series("event_id", [f"{e}_{k}" for k, e in enumerate(np.repeat(pick, [len(idx_by_event[e]) for e in pick]))]))
            m = EM1().fit(sub, T.event_weights(sub))
            draws.append(m.predict(q)[0])
        sd = np.std(np.array(draws), axis=0, ddof=1)
        res[h] = {"n_rows": d.height, "n_events": int(len(ue)), "category": cat,
                  "points": [{"p": float(p), "p_hat": float(a), "model_se": float(b), "event_bootstrap_sd": float(c), "ratio_bootstrap_over_model": float(c / b) if b > 0 else None}
                             for p, a, b, c in zip(query_p, p0, se0, sd)]}
    ratios = [pt["ratio_bootstrap_over_model"] for v in res.values() for pt in v["points"] if pt["ratio_bootstrap_over_model"]]
    return {"horizons": res, "ratio_median": float(np.median(ratios)) if ratios else None, "ratio_min": float(min(ratios)) if ratios else None,
            "bootstrap_draws": B,
            "reading": "ratio above 1 means the model's SE understates event-clustered sampling variability of p_hat",
            "not_covered_by_either_number": ["Bernoulli outcome noise (an outcome is 0 or 1, not p_hat)", "model misspecification", "temporal dependence across weeks",
                                              "rare adverse outcomes (a high-priced contract losing: the downside is 1 minus the price)", "unequal weighting effects on the Hessian (weights are not frequency weights)"]}
