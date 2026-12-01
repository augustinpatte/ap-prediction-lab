"""The registered strategies. All are pure functions of a PointInTimeInput and frozen parameters.

EM1            frozen V3 continuous recalibration (identical mathematics to the legacy engine path)
CellStrategy   a historical calibration lead (CAL*) or favourite lead (FAV*): ONE named side in ONE probability
               region at ONE horizon. Probability = frozen training-pool outcome frequency of that cell, with a
               conservative uncertainty margin k * se. This is an EXPLORATORY ECONOMIC RULE built on a calibration
               hypothesis: the original studies froze no acquisition price.
RecalStrategy  C5 recalibration (logistic or hierarchical, 1h): original V2 architecture and preserved parameters,
               plus a delta-method uncertainty margin that the original did not have.
FavouriteBenchmark  B1: buy the favoured outcome in the original favourite regions with NO statistical correction.
               A benchmark, not an established positive-EV strategy.
"""
from __future__ import annotations

import math

import numpy as np

from appl.calibration.tables import region_mask
from appl.entry_models.pricing import price_ceiling
from appl.multi_strategy.interface import SideAssessment, Strategy

EPS = 1e-9


def _rate(category):
    from appl.em1_paper.engine import RATES
    return RATES[category]


def _logit(p):
    return math.log(p / (1 - p))


def _sigmoid(z):
    return 1.0 / (1.0 + math.exp(-z))


class EM1Strategy(Strategy):
    strategy_id = 'EM1'
    family = 'EM1'
    evidence_class = 'primary candidate (frozen V3 model, recorded-midpoint reference R1)'
    horizons = ('30d', '14d', '7d', '72h', '24h', '6h', '1h')
    label = 'EM1 frozen continuous recalibration'

    def __init__(self, bundle, k=1.0, manifest_sha256=None):
        self.bundle, self.k = bundle, float(k)
        super().__init__({'model': 'EM1 frozen coefficients', 'manifest_sha256': manifest_sha256, 'k': self.k,
                          'reference': 'R1 recorded midpoint of the first-outcome token'})

    def _decide(self, inp):
        import polars as pl
        model = self.bundle.models.get(inp.horizon)
        d = pl.DataFrame({'p': [inp.reference_probability_A], 'category': [inp.category]})
        if model is None or not model.in_range(d)[0]:
            return self._reject(inp, 'no_model_or_input_outside_valid_range', invoked=False)
        ph, se = (float(x[0]) for x in model.predict(d))
        rate = _rate(inp.category)
        out = [SideAssessment(side, prob, price_ceiling(prob, se, self.k, rate), True)
               for side, prob in (('A', ph), ('B', 1 - ph))]
        return self._decision(inp, out, predicted_A=ph, se=se)


class CellStrategy(Strategy):
    """One historical cell. `side` is the NAMED contract: a positive frozen gap benefits acquiring that contract."""
    family = 'CAL'

    def __init__(self, strategy_id, *, lead_id, horizon, side, lo, hi, frequency, se, k, n_clusters, family='CAL',
                 evidence_class='exploratory economic rule derived from a calibration lead', frozen_from=None):
        if side not in ('A', 'B') or not (0 <= lo < hi <= 1):
            raise ValueError('invalid cell definition')
        if not (0 < frequency <= 1) or se < 0 or k < 0:
            raise ValueError('invalid frozen cell estimate')
        self.strategy_id, self.family, self.evidence_class = strategy_id, family, evidence_class
        self.horizons, self.side, self.lo, self.hi = (horizon,), side, float(lo), float(hi)
        self.frequency, self.se, self.k = float(frequency), float(se), float(k)
        self.label = f'{strategy_id}: buy side {side} priced [{lo}, {hi}) at {horizon}'
        super().__init__({'lead_id': lead_id, 'horizon': horizon, 'side': side, 'lo': lo, 'hi': hi, 'frequency': frequency,
                          'se': se, 'k': k, 'n_clusters': n_clusters, 'frozen_from': frozen_from,
                          'region_rule': 'lo <= q < hi, q = price of the named contract, rounded to 1e-9'})

    def named_price(self, reference_probability_A):
        q = reference_probability_A if self.side == 'A' else 1.0 - reference_probability_A
        return round(q, 9)

    def _decide(self, inp):
        q = self.named_price(inp.reference_probability_A)
        in_region = bool(region_mask(np.array([q]), self.lo, self.hi)[0])
        ceiling = price_ceiling(self.frequency, self.se, self.k, _rate(inp.category))
        named = SideAssessment(self.side, self.frequency, ceiling, in_region and ceiling is not None,
                               None if in_region else 'reference price outside the registered region')
        other = 'B' if self.side == 'A' else 'A'
        rest = SideAssessment(other, 1.0 - self.frequency, None, False, 'not the named contract of this cell')
        both = sorted((named, rest), key=lambda a: a.side)
        pa = next(a.probability for a in both if a.side == 'A')
        reason = None if named.rule_eligible else ('reference_outside_region' if not in_region else 'no_positive_ceiling')
        return self._decision(inp, both, predicted_A=pa, se=self.se, reason=reason)


class RecalStrategy(Strategy):
    """C5 logistic or hierarchical recalibration. state: beta, cats, sigma (inverse penalized Hessian)."""
    family = 'C5'
    horizons = ('1h',)

    def __init__(self, strategy_id, kind, state, k=1.0, evidence_class='recalibration model with a new economic acquisition rule'):
        if kind not in ('logistic', 'hierarchical'):
            raise ValueError('unknown C5 model')
        self.strategy_id, self.kind, self.state, self.k = strategy_id, kind, state, float(k)
        self.evidence_class, self.label = evidence_class, f'{strategy_id}: V2 C5 {kind} recalibration at 1h'
        self.beta = np.array(state['beta'], float)
        self.sigma = np.array(state['sigma'], float)
        self.cats = list(state.get('cats', []))
        super().__init__({'kind': kind, 'k': self.k, 'beta': state['beta'], 'cats': self.cats, 'sigma_sha': state.get('sigma_sha256'),
                          'training': state.get('training'), 'valid_p_range': [0.02, 0.98], 'original_object_reused': state.get('verified_reuse')})

    def _row(self, p, category):
        x = _logit(p)
        if self.kind == 'logistic':
            return np.array([1.0, x])
        K = len(self.cats)
        row = np.zeros(2 + 2 * K)
        row[0], row[1] = 1.0, x
        if category in self.cats:      # an unseen category falls back to the global pair, as in the original
            j = self.cats.index(category)
            row[2 + j], row[2 + K + j] = 1.0, x
        return row

    def _decide(self, inp):
        p = inp.reference_probability_A
        if not (0.02 <= p <= 0.98):
            return self._reject(inp, 'no_model_or_input_outside_valid_range', invoked=False)
        row = self._row(p, inp.category)
        ph = min(max(_sigmoid(float(row @ self.beta)), 0.001), 0.999)
        se = ph * (1 - ph) * math.sqrt(max(float(row @ self.sigma @ row), 0.0))
        rate = _rate(inp.category)
        out = [SideAssessment(side, prob, price_ceiling(prob, se, self.k, rate), True)
               for side, prob in (('A', ph), ('B', 1 - ph))]
        return self._decision(inp, out, predicted_A=ph, se=se)


class FavouriteBenchmark(Strategy):
    """B1. Buys the favoured outcome when its reference price lies in the original registered favourite regions
    (V2 coarse regions 'favorite' [0.85, 0.95) and 'heavy_favorite' [0.95, 1.0)) at the registered 72h horizon.
    No probability correction: the 'probability' is the market-implied one and the maximum price is a fixed ceiling,
    so this measures what buying favourites at the quoted ask returns, not an edge."""
    strategy_id, family = 'B1-FAV-BENCH', 'CONTROL'
    evidence_class = 'benchmark (no statistical correction); not an established positive-EV strategy'
    horizons = ('72h',)
    label = 'B1 buy-and-hold favourite benchmark'

    def __init__(self, lo=0.85, hi=1.0, max_price=0.99):
        self.lo, self.hi, self.max_price = lo, hi, max_price
        super().__init__({'regions': [[0.85, 0.95], [0.95, 1.0]], 'lo': lo, 'hi': hi, 'max_price': max_price,
                          'side_rule': 'outcome with reference price >= 0.5'})

    def _decide(self, inp):
        ref = inp.reference_probability_A
        fav = 'A' if ref >= 0.5 else 'B'
        q = round(ref if fav == 'A' else 1 - ref, 9)
        ok = bool(region_mask(np.array([q]), self.lo, self.hi)[0])
        sides = []
        for side in ('A', 'B'):
            prob = ref if side == 'A' else 1 - ref
            sides.append(SideAssessment(side, prob, self.max_price if (side == fav and ok) else None, side == fav and ok))
        return self._decision(inp, sides, predicted_A=ref, se=0.0, reason=None if ok else 'reference_outside_region')
