"""The frozen models, loaded once, called exactly as VIKE-REPLAY-1 calls them (tests/test_continuous_models.py compares the two).
Nothing is fitted here. EM2-MF-A and EM2-MF-AX need seven days of trade-price features and are not run. W1 is a diagnostic that
needs archived weather forecasts: it is not wired to this scanner.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
import polars as pl

from ..em2 import data as D
from ..em2 import model as EM
from ..em2.walkforward import frozen_em1
from ..vike_research import culture_model
from . import ROOT

MODELS = ('EM1', 'EM2-MF-0', 'C1')
FILES = ('experiments/manifests/frozen_v3_candidates.json', 'experiments/manifests/em2_frozen.json',
         'experiments/manifests/vike_culture_frozen.json')


def hashes() -> dict:
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in FILES}


class ModelSet:
    def __init__(self):
        self.em1 = frozen_em1()
        state = json.loads((ROOT / FILES[1]).read_text())['models']['EM2-MF-0']
        self.em2 = EM.EM2.from_state(state)
        self.c1 = json.loads((ROOT / FILES[2]).read_text())
        self.cache: dict = {}

    def predict(self, model: str, horizon: str, category: str, domain: str | None, p: float):
        """(probability of the first outcome, standard error), or None where the frozen model does not apply."""
        key = (model, horizon, category, domain, p)
        if key not in self.cache:
            if len(self.cache) > 200_000:
                self.cache.clear()
            self.cache[key] = self._predict(*key)
        return self.cache[key]

    def _predict(self, model, horizon, category, domain, p):
        frame = pl.DataFrame({'horizon': [horizon], 'category': [category], 'domain': [domain or ''], 'p': [float(p)]})
        if model == 'EM1':
            fitted = self.em1.models.get(horizon)
            if fitted is None or not fitted.in_range(frame)[0]:
                return None
            ph, se = fitted.predict(frame)
        elif model == 'EM2-MF-0':
            if domain not in D.DOMAINS or horizon not in EM.HORIZON_NAMES:
                return None
            ph, se = self.em2.predict(frame)
        else:
            if category != 'pop-culture' or horizon not in culture_model.HORIZONS:
                return None
            ph, se = culture_model.predict(self.c1, np.array([p]))
        ph, se = float(ph[0]), float(se[0])
        return (ph, se) if np.isfinite(ph) and np.isfinite(se) else None


def domain_of(category: str, start_ts, end_ts) -> str | None:
    """EM2's domain. Crypto is split by scheduled lifetime, so without a start date it is unknown."""
    if category == 'crypto' and start_ts is None:
        return None
    return D.domain_of(category, start_ts, end_ts)
