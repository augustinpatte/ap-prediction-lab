"""S19 (interpretable models) and S20 (tree ensembles).

All inputs are observable at the order time t0. The market baseline is `mid_pre`, the pre-trade
mid at t0. Development predictions are out-of-sample (expanding chronological folds of whole
clusters). Validation predictions come from a model trained on development rows whose outcome was
already known before the first validation decision.
"""
from __future__ import annotations

import warnings

import lightgbm as lgb
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from ..statistics import core as st

PRICE = ("logit_mid",)
FLOW = PRICE + ("ofi_300", "mom_300", "signed_size_pct")
MICRO = PRICE + ("book_imbalance", "spread_pre", "rvpct_1800")
ALL = PRICE + ("ofi_300", "mom_300", "signed_size_pct", "book_imbalance", "spread_pre", "rvpct_1800", "mom_1800")

SPECS = []
for _name, _cols in (("price-only", PRICE), ("flow", FLOW), ("micro", MICRO), ("all", ALL)):
    for _c in (0.1, 1.0):
        SPECS.append(("S19", f"logit-{_name}-C{_c:g}", "logistic", _cols, {"C": _c}))
SPECS += [
    ("S20", "tree-depth2", "tree", ALL, {"max_depth": 2}),
    ("S20", "tree-depth3", "tree", ALL, {"max_depth": 3}),
    ("S20", "forest-depth4", "forest", ALL, {"max_depth": 4, "n_estimators": 200}),
    ("S20", "lgbm-small", "lgbm", ALL, {"num_leaves": 7, "n_estimators": 100}),
    ("S20", "lgbm-slow", "lgbm", ALL, {"num_leaves": 15, "n_estimators": 100, "learning_rate": 0.01}),
    ("S20", "lgbm-offset", "lgbm_offset", ALL, {"num_leaves": 7, "n_estimators": 60}),
]
N_THREADS = 2  # overwritten from budgets.max_workers by the campaign runner
EDGE_THRESHOLD = 0.03


def design_matrix(F) -> dict[str, np.ndarray]:
    mid = F["mid_pre"]
    cols = {"logit_mid": st.logit(np.nan_to_num(mid, nan=0.5)),
            "signed_size_pct": F["side"] * (np.nan_to_num(F["size_pct"], nan=0.5))}
    for c, fill in (("ofi_300", 0.0), ("mom_300", 0.0), ("mom_1800", 0.0), ("book_imbalance", 0.0),
                    ("spread_pre", 0.05), ("rvpct_1800", 0.5)):
        cols[c] = np.nan_to_num(F[c], nan=fill)
    return cols


def fit_predict(kind: str, params: dict, Xtr, ytr, wtr, ptr, Xte, pte, seed: int) -> np.ndarray:
    w = wtr / wtr.mean()
    if kind == "logistic":
        sc = StandardScaler().fit(Xtr, sample_weight=w)
        m = LogisticRegression(C=params["C"], max_iter=2000).fit(sc.transform(Xtr), ytr, sample_weight=w)
        return m.predict_proba(sc.transform(Xte))[:, 1]
    if kind == "tree":
        m = DecisionTreeClassifier(max_depth=params["max_depth"], min_weight_fraction_leaf=0.05, random_state=seed)
        return m.fit(Xtr, ytr, sample_weight=w).predict_proba(Xte)[:, 1]
    if kind == "forest":
        m = RandomForestClassifier(min_weight_fraction_leaf=0.02, random_state=seed, n_jobs=N_THREADS, **params)
        return m.fit(Xtr, ytr, sample_weight=w).predict_proba(Xte)[:, 1]
    base = {"objective": "binary", "verbosity": -1, "seed": seed, "deterministic": True,
            "force_row_wise": True, "num_threads": N_THREADS, "min_data_in_leaf": 200, "lambda_l2": 5.0,
            "num_leaves": params["num_leaves"], "learning_rate": params.get("learning_rate", 0.03)}
    init = st.logit(ptr) if kind == "lgbm_offset" else None
    booster = lgb.train(base, lgb.Dataset(Xtr, label=ytr, weight=w, init_score=init),
                        num_boost_round=params["n_estimators"])
    raw = booster.predict(Xte, raw_score=True)
    if kind == "lgbm_offset":
        raw = raw + st.logit(pte)
    return st.sigmoid(raw)


def out_of_sample_predictions(kind, params, cols, X: dict, ctx, grid: np.ndarray, seed: int, folds: int = 5):
    """Return p_hat aligned on `grid` rows (NaN where no leakage-free prediction exists)."""
    M = np.column_stack([X[c][grid] for c in cols])
    y, resolved, t, cl, split = (a[grid] for a in (ctx.y, ctx.resolved, ctx.t, ctx.cluster, ctx.split))
    mid = ctx.mid_pre[grid]
    pred = np.full(len(grid), np.nan)
    labelled = ~np.isnan(y)

    def run(train_mask, test_mask):
        if test_mask.sum() == 0 or train_mask.sum() < 500 or len(np.unique(y[train_mask])) < 2:
            return
        w = st.inverse_cluster_weights(cl[train_mask])
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="X does not have valid feature names")
            pred[test_mask] = fit_predict(kind, params, M[train_mask], y[train_mask], w, mid[train_mask],
                                          M[test_mask], mid[test_mask], seed)

    dev = split == "development"
    last = {}
    for c, r in zip(cl[dev & labelled], resolved[dev & labelled]):
        last[c] = max(last.get(c, 0), r)
    ordered = sorted(last, key=lambda c: (last[c], c))
    chunks = np.array_split(np.array(ordered, dtype=object), folds + 1)
    for i in range(1, folds + 1):
        test = dev & np.isin(cl, list(chunks[i]))
        if not test.any():
            continue
        earlier = [c for ch in chunks[:i] for c in ch]
        train = dev & labelled & np.isin(cl, earlier) & (resolved < t[test].min())  # purge
        run(train, test)
    val = split == "validation"
    if val.any():
        run(dev & labelled & (resolved < t[val].min()), val)
    return pred
