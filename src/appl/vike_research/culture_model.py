"""CULT-CAL-1: two-parameter recalibration of the market price for culture contracts, frozen before any new outcome.

    logit(p_hat) = logit(p_market) + a + b * logit(p_market),   ridge (a, b) toward 0 (the market price)

Fitted only on the pop-culture rows of the datasets already consumed by earlier studies (A2 and A, markets ending before
2026-09-29). Weights 1 / (markets of the event at the horizon). Event-cluster sandwich covariance.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..config import Config
from ..em2 import data as D
from ..em2 import features as F
from ..em2 import model as EM
from ..em2.common import STATE as EM2_STATE
from . import ROOT

FROZEN = ROOT / 'experiments/manifests/vike_culture_frozen.json'
HORIZONS = ('24h', '7d')
LAM = 1.0


def training_pool(cfg: Config) -> pl.DataFrame:
    from ..v3.a2_gate import read_outcomes_exploratory
    from ..validation import cal_outcomes
    full = pl.read_parquet(EM2_STATE / 'features.parquet').filter((pl.col('domain') == 'pop-culture') & pl.col('horizon').is_in(list(HORIZONS)))
    a = cal_outcomes.load(cfg).select('cid', 'y_first').with_columns(pl.lit('priceset').alias('dataset'))
    b = read_outcomes_exploratory(cfg, 'EXPLORATORY DEVELOPMENT of CULT-CAL-1 (owner brief 2026-12-07 section 10); never independent evidence')
    b = b.select('cid', 'y_first').with_columns(pl.lit('priceset_a2').alias('dataset'))
    j = full.join(pl.concat([a, b], how='vertical_relaxed'), on=['cid', 'dataset'], how='left')
    assert int(full['t'].max()) < D.HOLDOUT_FLOOR_TS
    return j.filter(pl.col('y_first').is_not_null()).with_columns(pl.col('y_first').cast(pl.Float64).alias('y')).sort(['t', 'cid', 'horizon'])


def fit(pool: pl.DataFrame) -> dict:
    x = F.lg(pool['p'].to_numpy().astype(float))
    Z = np.column_stack([np.ones_like(x), x])
    y, w, lam = pool['y'].to_numpy(), T.event_weights(pool), np.array([LAM, LAM])
    beta = EM.newton(Z, x, y, w, lam)
    cov = EM.sandwich(Z, x, y, w, lam, beta, pool['event_id'].to_numpy())
    return {'a': float(beta[0]), 'b': float(beta[1]), 'cov': cov.tolist(), 'lambda': LAM, 'rows': pool.height,
            'events': pool['event_id'].n_unique(), 'horizons': list(HORIZONS), 'latest_training_decision_ts': int(pool['t'].max())}


def predict(model: dict, p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    x = F.lg(np.asarray(p, float))
    Z = np.column_stack([np.ones_like(x), x])
    ph = np.clip(EM.sigmoid(x + Z @ np.array([model['a'], model['b']])), 0.001, 0.999)
    var = np.einsum('ij,jk,ik->i', Z, np.array(model['cov']), Z)
    return ph, ph * (1 - ph) * np.sqrt(np.maximum(var, 0.0))


def freeze() -> dict:
    if FROZEN.exists():
        return json.loads(FROZEN.read_text())
    model = fit(training_pool(Config(ROOT)))
    FROZEN.write_text(json.dumps(model, indent=1, sort_keys=True) + '\n')
    return model


def sha() -> str:
    return hashlib.sha256(FROZEN.read_bytes()).hexdigest()
