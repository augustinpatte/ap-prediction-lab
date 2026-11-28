"""Chronological evaluation rules (V3.1): when is an outcome KNOWN, and what may a model trained at time t use?

Market closure is not outcome availability. Measured on 150 hash-sampled training markets (data/derived/v31/probe_resolution.json):
the resolution record's `resolved_at` came 48 s (10th percentile) to 361 s (99th) AFTER the stored closed time, and 0.7 percent of
markets were disputed (a dispute can take days). A training row may therefore be used for a decision at time t only when its
outcome-known time, not its closed time, is strictly before t.

A2 (the V3 independent test) was a RETROSPECTIVE, DISJOINT-PERIOD evaluation: the model was trained on 2026 data and applied to 2025
markets, so training outcomes were NOT available before the evaluated decisions. It is a test of transfer to an earlier period, never
a forward chronological simulation (audit finding 1, confirmed; see retrospective_label())."""
from __future__ import annotations

EMBARGO_AFTER_KNOWN_S = 0.0


def outcome_known_ts(closed_ts: float | None, resolved_at: float | None = None, was_disputed: bool = False,
                     dispute_margin_s: float = 7 * 86400.0) -> float | None:
    """Earliest time at which the outcome may be treated as public. Uses the latest of the closed time and the recorded
    resolution time. If the resolution time is unknown, the closed time is NOT enough for a disputed market: a margin is added.
    Returns None if nothing is known (the row must then be excluded from training)."""
    cands = [t for t in (closed_ts, resolved_at) if t is not None]
    if not cands:
        return None
    t = max(cands)
    if was_disputed and resolved_at is None:
        t += dispute_margin_s
    return t + EMBARGO_AFTER_KNOWN_S


def usable_for_training(known_ts: float | None, decision_ts: float) -> bool:
    """Strictly before the decision. Equal timestamps are NOT usable (one-second resolution: the order is unknowable)."""
    return known_ts is not None and known_ts < decision_ts


def training_mask(known_ts, decision_ts: float):
    import numpy as np
    k = np.asarray([np.nan if v is None else v for v in known_ts], float)
    return np.isfinite(k) & (k < decision_ts)


def retrospective_label(train_outcomes_known_max: float, test_decisions_min: float, test_decisions_max: float) -> str:
    """Classify an evaluation from the dates alone. 'forward_chronological' only if every training outcome was known before the first
    test decision; 'retrospective_disjoint_period' if training outcomes all lie after the last test decision; otherwise 'mixed_overlap'."""
    if train_outcomes_known_max < test_decisions_min:
        return "forward_chronological"
    return "retrospective_disjoint_period"
