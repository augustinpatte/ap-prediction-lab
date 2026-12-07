"""Common deterministic strategy interface.

Every strategy receives the same admissible point-in-time information (PointInTimeInput) and returns a
StrategyDecision. The input type has no outcome field and no clock: a strategy is a pure function of its input
and its frozen configuration, so it cannot read an outcome, a later quote or the wall clock. The strategy does not
place orders: the shared engine (appl.em1_paper.engine.Engine) applies execution timing, recorded-depth fills,
fees, cash and portfolio rules identically for every strategy.

Layers kept apart on purpose:
  predictive model / calibration hypothesis  -> probability per side (SideAssessment.probability)
  economic acquisition rule                   -> maximum acceptable price per side (SideAssessment.ceiling)
  portfolio allocation and position rules     -> engine arms (S1/S2/S5/S10, P0/P1/P2R/P2/PC), never in a strategy
Changing position size or policy does not create independent forecasting evidence.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field

SIDES = ('A', 'B')


def canonical_hash(obj) -> str:
    """sha256 of canonical JSON (sorted keys, no NaN). The configuration identity of a strategy."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, allow_nan=False, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class QuoteView:
    bid: float
    ask: float
    bid_size: float | None = None
    ask_size: float | None = None
    received_at: float | None = None


@dataclass(frozen=True)
class PointInTimeInput:
    """All a strategy may see at the decision. Nothing here is later than decision_ts."""
    market_id: str
    event_id: str
    category: str
    horizon: str
    decision_ts: float
    reference_probability_A: float          # R1: midpoint of the first-outcome token quote in force at decision_ts
    quotes: dict = field(default_factory=dict)   # {'A': QuoteView, 'B': QuoteView}
    tokens: tuple = ()
    # Optional extra point-in-time information supplied by the caller of the engine (EM2-MF: {'history': {grid: (t, p)},
    # 'domain': str}). Every timestamp in it must be at or before decision_ts. Empty for strategies that need none.
    context: dict = field(default_factory=dict)


@dataclass(frozen=True)
class SideAssessment:
    side: str
    probability: float                      # the strategy's probability that this side pays 1
    ceiling: float | None                   # maximum acceptable acquisition price; None = never acquire this side
    rule_eligible: bool                     # the rule's own admission condition holds for this side
    note: str | None = None


@dataclass(frozen=True)
class StrategyDecision:
    strategy_id: str
    config_hash: str
    decision_ts: float
    market_id: str
    event_id: str
    reference_probability: float            # probability of the first outcome (A) used as the reference
    invoked: bool                           # False when the rule does not apply (wrong horizon, input out of range)
    predicted_probability_A: float | None = None
    se: float | None = None
    assessments: tuple = ()                 # SideAssessment for A and B when invoked
    rejection_reason: str | None = None
    required_execution: dict = field(default_factory=dict)

    @property
    def eligible_side(self):
        ok = [a for a in self.assessments if a.rule_eligible and a.ceiling is not None]
        return max(ok, key=lambda a: a.probability - (a.ceiling or 0.)).side if ok else None

    @property
    def max_acquisition_price(self):
        a = next((x for x in self.assessments if x.side == self.eligible_side), None)
        return a.ceiling if a else None

    def to_record(self) -> dict:
        return {'strategy_id': self.strategy_id, 'config_hash': self.config_hash, 'decision_ts': self.decision_ts,
                'market_id': self.market_id, 'event_id': self.event_id,
                'reference_probability': self.reference_probability, 'predicted_probability_A': self.predicted_probability_A,
                'invoked': self.invoked, 'eligible_side': self.eligible_side, 'max_acquisition_price': self.max_acquisition_price,
                'rejection_reason': self.rejection_reason, 'required_execution': dict(self.required_execution),
                'assessments': [vars(a) | {} for a in self.assessments]}


# execution conditions every strategy shares unless its registration says otherwise
STANDARD_EXECUTION = {'protocol': 'RECORDED-TOP-OF-BOOK', 'latency_seconds': [300, 600], 'max_additional_wait_seconds': 60,
                      'half_spread_gate': 0.01, 'minimum_shares': 5, 'quote_choice': 'first valid recorded row in window'}


class Strategy:
    """Base class. Subclasses set the class attributes and implement _decide."""
    strategy_id: str = ''
    family: str = ''
    evidence_class: str = ''
    horizons: tuple = ()
    label: str = ''

    def __init__(self, config: dict):
        self.config = dict(config)
        self.config.setdefault('strategy_id', self.strategy_id)
        self.config_hash = canonical_hash(self.config)

    def decide(self, inp: PointInTimeInput) -> StrategyDecision:
        if not isinstance(inp, PointInTimeInput):
            raise TypeError('a strategy accepts only a PointInTimeInput')
        if not (0 < inp.reference_probability_A < 1) or not math.isfinite(inp.reference_probability_A):
            return self._reject(inp, 'invalid_reference', invoked=False)
        if inp.horizon not in self.horizons:
            return self._reject(inp, 'horizon_not_applicable', invoked=False)
        return self._decide(inp)

    def _reject(self, inp, reason, invoked=False, **kw):
        return StrategyDecision(self.strategy_id, self.config_hash, inp.decision_ts, inp.market_id, inp.event_id,
                                inp.reference_probability_A, invoked, rejection_reason=reason,
                                required_execution=STANDARD_EXECUTION, **kw)

    def _decision(self, inp, assessments, *, predicted_A=None, se=None, reason=None):
        return StrategyDecision(self.strategy_id, self.config_hash, inp.decision_ts, inp.market_id, inp.event_id,
                                inp.reference_probability_A, True, predicted_A, se, tuple(assessments), reason,
                                STANDARD_EXECUTION)

    def _decide(self, inp):       # pragma: no cover
        raise NotImplementedError

    def describe(self) -> dict:
        return {'strategy_id': self.strategy_id, 'family': self.family, 'evidence_class': self.evidence_class,
                'horizons': list(self.horizons), 'config_hash': self.config_hash, 'config': self.config, 'label': self.label}
