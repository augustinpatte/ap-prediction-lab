"""The frozen models of CONTINUOUS-4: fitted once on development data, written once, loaded by hash.

S0 and CT-A..CT-D are the CONTINUOUS-3 specifications fitted on every eligible development observation (datasets A and A2,
non-sport, scheduled end before 2026-09-29). CT-E is the registered predictive challenger. EM1, EM2-MF-0 and C1 are the
campaign's own frozen files, referenced by hash and never refitted. W1 has no coefficient: it is code.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
from datetime import datetime, timezone

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..config import Config
from ..em2 import features as F
from ..em2 import model as EM
from ..horizon import model as M
from . import ROOT

FROZEN = ROOT / 'experiments/manifests/continuous4_frozen.json'
BOOSTER = ROOT / 'experiments/manifests/continuous4_ct_e.txt'
FITTED = ('S0',) + M.CANDIDATES
CAMPAIGN_ARTIFACTS = {'EM1': 'experiments/manifests/frozen_v3_candidates.json', 'EM2-MF-0': 'experiments/manifests/em2_frozen.json',
                      'C1': 'experiments/manifests/vike_culture_frozen.json', 'W1': 'src/appl/vike_research/weather.py'}


def sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def training_data(cfg: Config) -> pl.DataFrame:
    """The development observations of CONTINUOUS-3 with their settled outcomes (model training: markets already resolved)."""
    from ..v3.a2_gate import read_outcomes_exploratory
    from ..validation import cal_outcomes
    full = pl.read_parquet(cfg.path('data', 'horizon', 'observations.parquet'))
    a = cal_outcomes.load(cfg).select('cid', 'y_first').with_columns(pl.lit('priceset').alias('dataset'))
    b = read_outcomes_exploratory(cfg, 'EXPLORATORY DEVELOPMENT: freeze of the CONTINUOUS-4 models (owner brief 2026-12-23)')
    b = b.select('cid', 'y_first').with_columns(pl.lit('priceset_a2').alias('dataset'))
    j = full.join(pl.concat([a, b], how='vertical_relaxed'), on=['cid', 'dataset'], how='left')
    return j.filter(pl.col('y_first').is_not_null()).with_columns(pl.col('y_first').cast(pl.Float64).alias('y')).sort(
        ['t', 'cid', 'horizon', 'draw'])


def state_of(m: M.Horizon) -> dict:
    return {'lam': [m.lam_s, m.lam_c, m.lam_f], 'beta': m.beta.tolist(), 'sigma': m.sigma.tolist(),
            'rms': np.asarray(m.rms).tolist(), 'mean': np.asarray(m.mean).tolist(), 'sd': np.asarray(m.sd).tolist()}


def horizon_from(name: str, st: dict) -> M.Horizon:
    m = M.Horizon(name)
    m.lam_s, m.lam_c, m.lam_f = st['lam']
    m.beta, m.sigma = np.array(st['beta']), np.array(st['sigma'])
    m.rms, m.mean, m.sd = np.array(st['rms']), np.array(st['mean']), np.array(st['sd'])
    return m


class Booster(M.Challenger):
    def __init__(self, text: str):
        import lightgbm as lgb
        self.booster = lgb.Booster(model_str=text)


def freeze(cfg: Config | None = None, progress=print) -> dict:
    """Fit and write. Refuses to replace an existing artifact: a new fit needs a new dated amendment and a new file name."""
    cfg = cfg or Config(ROOT)
    if FROZEN.exists() or BOOSTER.exists():
        raise FileExistsError('CONTINUOUS-4 models are already frozen')
    train = training_data(cfg)
    w = T.event_weights(train)
    models = {}
    for name in FITTED:
        models[name] = state_of(M.Horizon(name).fit(train, w, select=True))
        progress(f'{name} fitted')
    booster = M.Challenger().fit(train, w).booster.model_to_string()
    BOOSTER.write_text(booster)
    cells = json.loads((ROOT / 'reports/continuous_3/dataset_feasibility.json').read_text())['coverage']['supported_cells']
    out = {'id': 'CONTINUOUS-4 frozen models', 'frozen_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
           'training': {'source': 'data/horizon/observations.parquet joined to development settlements',
                        'observations_sha256': sha(cfg.path('data', 'horizon', 'observations.parquet')),
                        'rows': train.height, 'events': train['event_id'].n_unique(), 'markets': train['cid'].n_unique(),
                        'first_decision_utc': datetime.fromtimestamp(int(train['t'].min()), timezone.utc).isoformat(),
                        'latest_close_utc': datetime.fromtimestamp(int(train['closed_ts'].max()), timezone.utc).isoformat(),
                        'price_input': 'last trade-derived history value (NOT a book midpoint)'},
           'supported_cells': cells, 'models': models,
           'ct_e': {'file': str(BOOSTER.relative_to(ROOT)), 'sha256': sha(BOOSTER), 'role': 'predictive only'},
           'campaign_artifacts': {k: {'file': v, 'sha256': sha(ROOT / v)} for k, v in CAMPAIGN_ARTIFACTS.items()},
           'libraries': {n: importlib.metadata.version(n) for n in ('numpy', 'polars', 'lightgbm')},
           'code': {p: sha(ROOT / p) for p in ('src/appl/horizon/model.py', 'src/appl/horizon/data.py', 'src/appl/em2/model.py',
                                              'src/appl/em2/features.py', 'src/appl/continuous4/artifacts.py')}}
    FROZEN.write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    return out


class Models:
    """Every CONTINUOUS-4 model loaded from the artifacts, hashes checked."""

    def __init__(self, path=None):
        self.meta = json.loads((path or FROZEN).read_text())
        if sha(BOOSTER) != self.meta['ct_e']['sha256']:
            raise ValueError('the CT-E model file differs from the frozen one')
        for name, ref in self.meta['campaign_artifacts'].items():
            if sha(ROOT / ref['file']) != ref['sha256']:
                raise ValueError(f'the {name} artifact differs from the one recorded at the freeze')
        self.fitted = {n: horizon_from(n, s) for n, s in self.meta['models'].items()}
        self.challenger = Booster(BOOSTER.read_text())
        self.cells = self.meta['supported_cells']

    def predict(self, frame: pl.DataFrame) -> dict:
        """name -> (p_hat, se). `frame`: p, u, category and the CT-D features. Unsupported (category, bin) cells: the market
        price and se NaN, so no signal. CT-E has no standard error."""
        if not frame.height:
            return {}
        out = {n: m.predict(frame, self.cells) for n, m in self.fitted.items()}
        out['CT-E'] = (self.challenger.predict(frame, self.cells), np.full(frame.height, np.nan))
        return out



