"""EM2-MF as a strategy of the shared paper engine. Same acquisition rule, execution, fees and accounting as every other
strategy; only the probability differs."""
from __future__ import annotations

import math

import numpy as np
import polars as pl

from ..entry_models.pricing import price_ceiling
from ..multi_strategy.interface import SideAssessment, Strategy, canonical_hash
from . import features as F
from .economics import K, VALID
from .model import EM2


def feature_row(history: dict, decision_ts: float) -> dict:
    """Price-dynamics features from a history that must end at or before the decision. Cross-market inputs are not available
    from quote snapshots of single markets, so they stay missing."""
    for series in history.values():
        if series is not None and len(series[0]) and series[0][-1] > decision_ts:
            raise ValueError('feature history contains an observation after the decision')
    row = F.price_features(history, decision_ts)
    row.update({n: np.nan for n in F.CROSS_ANTI})
    return row


class EM2Strategy(Strategy):
    family = 'EM2-MF'
    evidence_class = 'developmental candidate (no independent validation)'
    horizons = ('30d', '14d', '7d', '72h', '24h', '6h', '1h')

    def __init__(self, state: dict, k: float = K):
        self.model = EM2.from_state(state)
        self.strategy_id, self.k = state['name'], float(k)
        self.label = f"{state['name']} regularised correction of the recorded midpoint"
        super().__init__({'model': state['name'], 'feature_version': state['feature_version'], 'model_state_sha256': canonical_hash(state),
                          'k': self.k, 'valid_p_range': list(VALID), 'reference': 'R1 recorded midpoint of the first-outcome token'})

    def _decide(self, inp):
        from ..em1_paper.engine import RATES
        p = inp.reference_probability_A
        domain = inp.context.get('domain')
        if domain is None or not VALID[0] <= p <= VALID[1]:
            return self._reject(inp, 'no_model_or_input_outside_valid_range', invoked=False)
        row = feature_row(inp.context.get('history') or {}, inp.decision_ts)
        names = self.model.anti + self.model.sym
        frame = pl.DataFrame({'p': [p], 'horizon': [inp.horizon], 'domain': [domain], **{n: [float(row[n])] for n in names}})
        ph, se = (float(x[0]) for x in self.model.predict(frame))
        if not (math.isfinite(ph) and math.isfinite(se)):
            raise ValueError('non-finite EM2-MF prediction')
        rate = RATES[inp.category]
        out = [SideAssessment(side, prob, price_ceiling(prob, se, self.k, rate), True) for side, prob in (('A', ph), ('B', 1 - ph))]
        return self._decision(inp, out, predicted_A=ph, se=se)
