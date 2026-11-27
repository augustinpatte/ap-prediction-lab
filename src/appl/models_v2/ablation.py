"""Model comparison and ablation on dataset B (family F). Deterministic mathematics, no LLM anywhere.

Forecast unit: one (market, horizon) pair at t = scheduled end - horizon, horizons 7d, 72h, 24h, 6h.
Every input uses trades with timestamp STRICTLY before t. Fit on DEVELOPMENT markets, score on VALIDATION.

Blocks
  market        last trade price before t (YES terms)
  calibration   logit(price) and category (global recalibration)
  micro         trade count and price range over the previous 24 h, trades in the last hour, log hours to end
  wallet        signed notional flow (all wallets, abnormal-size wallets, skill-weighted), distinct-wallet
                agreement (share of wallets net buying), wallet coverage. Skill is point-in-time.
Models
  baseline              the market price
  calibration_only      ridge logistic on the calibration block
  wallet_only           ridge logistic on logit(price) offset + wallet block
  micro_model           ridge logistic on calibration + micro blocks
  combined_logistic     ridge logistic on calibration + micro + wallet
  nonlinear_lgbm        shallow, strongly regularised gradient boosting on every block
Rule (pre-registered): complexity is kept only if the lower bound of the validation loss reduction over the
simpler model is above zero.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..calibration.stats import ratio_summary
from ..statistics.core import benjamini_hochberg, brier, clip_p, log_loss_terms, logit, sigmoid

HORIZONS = {"7d": 7 * 86400, "72h": 72 * 3600, "24h": 24 * 3600, "6h": 6 * 3600}
SPLITS = ("development", "validation")
FEATURES = {
    "calibration": ["logit_p"],
    "micro": ["n_trades_24h", "range_24h", "n_trades_1h", "log_hours_to_end"],
    "wallet": ["flow_all_24h", "flow_abn_24h", "flow_skill_24h", "agree_wallets", "log_n_wallets_24h", "coverage"],
}


def build_observations(f: pl.DataFrame, markets_a: pl.DataFrame, size_z_cut: float, outcomes: pl.DataFrame) -> pl.DataFrame:
    f = f.sort(["market_id", "t_ms", "seq"])
    mk = markets_a.select(pl.col("cid").alias("market_id"), "end_ts", "closed_ts", "category", "split", "event_id")
    meta = {r["market_id"]: r for r in mk.iter_rows(named=True)}
    y = dict(zip(outcomes["market_id"].to_list(), outcomes["y"].to_list()))
    mid = f["market_id"].to_numpy()
    t = f["t_ms"].to_numpy() / 1000.0
    px = f["last_px"].to_numpy().astype(float)
    side = f["side"].to_numpy().astype(float)
    notl = f["notional"].to_numpy().astype(float)
    sz = np.nan_to_num(f["size_z"].to_numpy().astype(float), nan=-9)
    skill = np.nan_to_num(f["w_skill"].to_numpy().astype(float), nan=0.0)
    wal = f["wallet"].to_numpy()
    nprior = f["w_n_prior"].to_numpy().astype(float)
    rows = []
    bounds = np.flatnonzero(np.concatenate([[True], mid[1:] != mid[:-1], [True]]))
    for a, b in zip(bounds[:-1], bounds[1:]):
        m = meta.get(mid[a])
        if m is None or m["end_ts"] is None or m["closed_ts"] is None or y.get(mid[a]) is None:
            continue
        tt = t[a:b]
        for h, sec in HORIZONS.items():
            T = m["end_ts"] - sec
            if m["closed_ts"] <= T:
                continue
            hi = int(np.searchsorted(tt, T, side="left"))               # trades strictly before T
            lo7 = int(np.searchsorted(tt, T - 7 * 86400, side="left"))
            if hi - lo7 < 5:
                continue
            lo24 = int(np.searchsorted(tt, T - 86400, side="left"))
            lo1 = int(np.searchsorted(tt, T - 3600, side="left"))
            sl = slice(a + lo24, a + hi)
            p = px[a + hi - 1]
            if not (0.01 < p < 0.99):
                continue
            w24 = wal[sl]
            sg = side[sl]
            nw = len(set(w24.tolist()))
            tot = notl[sl].sum()
            if nw:
                net = {}
                for w, s_, n_ in zip(w24.tolist(), sg.tolist(), notl[sl].tolist()):
                    net[w] = net.get(w, 0.0) + s_ * n_
                agree = float(np.mean([v > 0 for v in net.values()]))
            else:
                agree = 0.5
            abn = sz[sl] >= size_z_cut
            rows.append({
                "market_id": mid[a], "event_id": m["event_id"], "category": m["category"], "split": m["split"],
                "horizon": h, "p": p, "y": float(y[mid[a]]), "logit_p": float(logit(p)),
                "n_trades_24h": float(np.log1p(hi - lo24)), "n_trades_1h": float(np.log1p(hi - lo1)),
                "range_24h": float(px[sl].max() - px[sl].min()) if hi > lo24 else 0.0,
                "log_hours_to_end": float(np.log(sec / 3600)),
                "flow_all_24h": float((sg * notl[sl]).sum() / tot) if tot > 0 else 0.0,
                "flow_abn_24h": float((sg * notl[sl] * abn).sum() / tot) if tot > 0 else 0.0,
                "flow_skill_24h": float(np.clip((sg * notl[sl] * skill[sl]).sum() / tot, -1, 1)) if tot > 0 else 0.0,
                "agree_wallets": agree - 0.5, "log_n_wallets_24h": float(np.log1p(nw)),
                "coverage": float(np.log1p(np.mean(nprior[sl]))) if hi > lo24 else 0.0})
    return pl.DataFrame(rows) if rows else pl.DataFrame()


def _design(df: pl.DataFrame, cols: list[str], cats: list[str], with_cat: bool, mu=None, sd=None):
    X = df.select(cols).to_numpy().astype(float) if cols else np.zeros((df.height, 0))
    if mu is None:
        mu, sd = X.mean(axis=0), np.where(X.std(axis=0) > 1e-9, X.std(axis=0), 1.0)
    Z = (X - mu) / sd if cols else X
    parts = [np.ones((df.height, 1)), Z]
    if with_cat:
        c = df["category"].to_numpy()
        parts.append(np.column_stack([(c == k).astype(float) for k in cats[1:]]) if len(cats) > 1 else np.zeros((df.height, 0)))
    return np.hstack(parts), mu, sd


def _ridge(X, y, w, lam, logit_col=None):
    k = X.shape[1]
    beta = np.zeros(k)
    pen = np.full(k, lam)
    pen[0] = 0.0
    prior = np.zeros(k)
    if logit_col is not None:          # shrink the logit(price) coefficient toward 1 (the market price)
        prior[logit_col] = 0.0
    for _ in range(100):
        p = sigmoid(X @ beta)
        g = X.T @ (w * (y - p)) - pen * (beta - prior)
        H = -(X.T * (w * p * (1 - p))) @ X - np.diag(pen) - 1e-9 * np.eye(k)
        step = np.linalg.solve(H, g)
        beta -= step
        if np.abs(step).max() < 1e-8:
            break
    return beta


def event_weights(df: pl.DataFrame) -> np.ndarray:
    n = df.group_by(["horizon", "event_id"]).len().rename({"len": "_n"})
    return (1.0 / df.join(n, on=["horizon", "event_id"], how="left")["_n"]).to_numpy()


class Models:
    def __init__(self, dev: pl.DataFrame, lam: float = 5.0):
        self.dev, self.lam = dev, lam
        self.cats = sorted(dev["category"].unique().to_list())
        self.w = event_weights(dev)
        self.fits = {}

    def _fit_logistic(self, name, blocks, with_cat=True, offset=True):
        cols = [c for b in blocks for c in FEATURES[b]]
        X, mu, sd = _design(self.dev, cols, self.cats, with_cat)
        y = self.dev["y"].to_numpy()
        self.fits[name] = (_ridge(X, y, self.w, self.lam), cols, mu, sd, with_cat)

    def fit(self):
        self._fit_logistic("calibration_only", ["calibration"])
        self._fit_logistic("micro_model", ["calibration", "micro"])
        self._fit_logistic("wallet_only", ["calibration", "wallet"], with_cat=False)
        self._fit_logistic("combined_logistic", ["calibration", "micro", "wallet"])
        self._fit_logistic("combined_no_wallet", ["calibration", "micro"])
        import lightgbm as lgb
        cols = [c for b in FEATURES.values() for c in b]
        X = self.dev.select(cols + ["p"]).to_numpy().astype(float)
        mdl = lgb.LGBMClassifier(n_estimators=120, learning_rate=0.05, num_leaves=4, min_child_samples=40,
                                 reg_lambda=10.0, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
                                 random_state=20261126, n_jobs=1, verbose=-1, deterministic=True, force_row_wise=True)
        mdl.fit(X, self.dev["y"].to_numpy(), sample_weight=self.w)
        self.fits["nonlinear_lgbm"] = (mdl, cols + ["p"], None, None, None)
        return self

    def predict(self, name: str, df: pl.DataFrame) -> np.ndarray:
        if name == "baseline":
            return clip_p(df["p"].to_numpy())
        beta, cols, mu, sd, with_cat = self.fits[name]
        if name == "nonlinear_lgbm":
            return clip_p(beta.predict_proba(df.select(cols).to_numpy().astype(float))[:, 1])
        X, _, _ = _design(df, [c for c in cols], self.cats, with_cat, mu, sd)
        return clip_p(sigmoid(X @ beta))


def run(cfg, features: pl.DataFrame, markets_a: pl.DataFrame, outcomes: pl.DataFrame, size_z_cut: float, B: int = 1000) -> dict:
    obs = build_observations(features, markets_a, size_z_cut, outcomes)
    if obs.height == 0:
        return {"records": [], "note": "no observations"}
    dev, val = obs.filter(pl.col("split") == "development"), obs.filter(pl.col("split") == "validation")
    out = {"n_obs": {"development": dev.height, "validation": val.height},
           "n_events": {"development": dev["event_id"].n_unique(), "validation": val["event_id"].n_unique()},
           "records": []}
    if dev.height < 100 or val.height < 50:
        out["note"] = "too few observations for the model study"
        return out
    M = Models(dev).fit()
    wv, ev, y = event_weights(val), val["event_id"].to_numpy(), val["y"].to_numpy()
    preds = {n: M.predict(n, val) for n in ["baseline", "calibration_only", "wallet_only", "micro_model",
                                           "combined_no_wallet", "combined_logistic", "nonlinear_lgbm"]}
    scores = {n: {"brier": float(np.average(brier(p, y), weights=wv)), "logloss": float(np.average(log_loss_terms(p, y), weights=wv))}
              for n, p in preds.items()}
    out["validation_scores"] = scores

    def diff(a, b, metric, seed):
        fn = brier if metric == "brier" else log_loss_terms
        r = ratio_summary(fn(preds[a], y) - fn(preds[b], y), wv, ev, B, seed)
        return r

    pairs = [("calibration_only", "baseline", "calibration vs market price"),
             ("wallet_only", "baseline", "wallet block (with price) vs market price"),
             ("micro_model", "baseline", "microstructure model vs market price"),
             ("combined_logistic", "baseline", "combined interpretable vs market price"),
             ("nonlinear_lgbm", "baseline", "regularized nonlinear vs market price"),
             ("combined_logistic", "combined_no_wallet", "ABLATION: wallet block added to calibration+micro"),
             ("combined_no_wallet", "calibration_only", "ABLATION: microstructure added to calibration"),
             ("nonlinear_lgbm", "combined_logistic", "complexity: nonlinear vs combined interpretable")]
    for k, (a, b, label) in enumerate(pairs):
        res = {}
        for metric in ("brier", "logloss"):
            r = diff(a, b, metric, 20 + k)
            res[metric] = {kk: r[kk] for kk in ("est", "lo", "hi", "p", "n_clusters")}
        out["records"].append({
            "experiment_id": f"F|{a}|vs|{b}", "family": "F_models", "hypothesis": f"{label}: lower out-of-sample loss",
            "params": {"model": a, "reference": b, "fit_on": "development", "scored_on": "validation"},
            "results": {"validation": {"diff_n_clusters": res["brier"]["n_clusters"], "diff_est": res["brier"]["est"],
                                      "diff_lo": res["brier"]["lo"], "diff_hi": res["brier"]["hi"], "diff_p": res["brier"]["p"],
                                      "brier": res["brier"], "logloss": res["logloss"], "lower_is_better": True}},
            "status": "executed" if res["brier"]["n_clusters"] >= 20 else "insufficient_clusters", "min_clusters": 20})
    ps = [r["results"]["validation"]["diff_p"] for r in out["records"] if r["status"] == "executed"]
    ids = [r["experiment_id"] for r in out["records"] if r["status"] == "executed"]
    q = dict(zip(ids, benjamini_hochberg(np.array(ps)).tolist())) if ps else {}
    for r in out["records"]:
        r["q"] = {"development": None, "validation": q.get(r["experiment_id"])}
    out["coefficients_standardised"] = {n: dict(zip(["intercept"] + M.fits[n][1], np.round(M.fits[n][0][:1 + len(M.fits[n][1])], 4).tolist()))
                                        for n in ("combined_logistic",)}
    return out
