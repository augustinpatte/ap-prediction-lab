"""Statistical power for event-level economic edges. The unit is the event cluster, never the trade."""
from __future__ import annotations

import numpy as np
from scipy import stats as sps


def n_required(sd: float, delta: float, alpha: float = 0.05, power: float = 0.80) -> float:
    """Independent events needed to detect a mean net edge `delta` per dollar when the per-event SD is `sd`
    (two-sided z test): n = ((z_{1-a/2} + z_{power}) * sd / delta)^2."""
    if delta <= 0 or sd <= 0:
        return float("inf")
    return float(((sps.norm.isf(alpha / 2) + sps.norm.ppf(power)) * sd / delta) ** 2)


def power_at(n: float, sd: float, delta: float, alpha: float = 0.05) -> float:
    if n <= 0 or sd <= 0:
        return 0.0
    se = sd / np.sqrt(n)
    z = sps.norm.isf(alpha / 2)
    return float(sps.norm.sf(z - delta / se) + sps.norm.cdf(-z - delta / se))


def event_sd(values, events) -> float:
    """SD of the event-mean of `values` (each event contributes one number: the mean of its positions)."""
    v, e = np.asarray(values, float), np.asarray(events)
    u, inv = np.unique(e, return_inverse=True)
    means = np.bincount(inv, weights=v) / np.bincount(inv)
    return float(np.std(means, ddof=1)) if len(means) > 1 else float("nan")


def effective_events(weights, events) -> float:
    """Kish effective number of events from per-event total weights."""
    w, e = np.asarray(weights, float), np.asarray(events)
    u, inv = np.unique(e, return_inverse=True)
    W = np.bincount(inv, weights=w)
    return float(W.sum() ** 2 / np.sum(W ** 2))


def plan(sd: float, n_events_available: float, deltas=(0.01, 0.02, 0.03, 0.05, 0.10)) -> dict:
    return {f"edge_{d:.2f}": {"events_needed_80pct_power": n_required(sd, d), "power_with_available_events": power_at(n_events_available, sd, d)}
            for d in deltas}


def training_based_plan(training_sd: float, n_events_available: float, **kw) -> dict:
    """PROSPECTIVE planning, as preregistered: the event-level SD comes from TRAINING/development data only (never from the sample
    being tested). This is the only power figure that may be used to say a preregistered power requirement was met."""
    return {"basis": "training_variance_prospective", "event_sd_net_per_dollar": training_sd, "events_available": n_events_available,
            **plan(training_sd, n_events_available, **kw)}


def retrospective_plan(test_sd: float, n_events_available: float, **kw) -> dict:
    """What the test sample's own variance implies. DESCRIPTIVE ONLY: the test variance is itself an outcome of the test, it is noisy
    (a few events can dominate it) and using it to certify power is circular. Never used to claim a preregistered requirement was met
    (audit finding 10: V3 reported this figure as the primary one; it was 4 times smaller than the training SD)."""
    return {"basis": "test_sample_variance_retrospective_descriptive_only", "event_sd_net_per_dollar": test_sd, "events_available": n_events_available,
            **plan(test_sd, n_events_available, **kw)}


def requirement_met(training_sd: float, n_events_available: float, delta: float, target_power: float = 0.80, alpha: float = 0.05) -> bool:
    """True only if the number of events available reaches the training-based requirement for the stated edge."""
    return n_events_available >= n_required(training_sd, delta, alpha, target_power)
