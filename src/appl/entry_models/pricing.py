"""Maximum acceptable entry price and expected value at an accessible ask.

For a binary contract paying 1:   EV(a) = p_hat - a - fee(a),   fee(a) = rate * mult * a * (1 - a).
The model is uncertain, so the value used for the decision is the conservative one,
    v = p_hat - k * se(p_hat)          (preregistered k = 1.0, not tuned),
and the ceiling is the largest a with  v - a - fee(a) >= 0 (EV is strictly decreasing in a for rate*mult < 1, so
bisection finds it). The ceiling applies to every marginal share. No ceiling exists when v - fee(0) <= 0: the
engine then REFUSES, which is a valid and expected outcome.
Spread is not part of the ceiling: it is part of the accessible ask that is compared with it."""
from __future__ import annotations


def fee(a: float, rate: float, mult: float = 1.0) -> float:
    return rate * mult * a * (1.0 - a)


def ev_at(p_hat: float, a: float, rate: float, mult: float = 1.0) -> float:
    return p_hat - a - fee(a, rate, mult)


def price_ceiling(p_hat: float, se: float, k: float, rate: float, mult: float = 1.0) -> float | None:
    v = p_hat - k * se
    if rate * mult >= 1.0:
        raise ValueError("fee rate times multiplier must be below 1")
    if v <= 0.0:
        return None
    lo, hi = 0.0, 1.0
    if v - 1.0 - fee(1.0, rate, mult) >= 0:      # cannot happen for v < 1, kept for completeness
        return 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if v - mid - fee(mid, rate, mult) >= 0:
            lo = mid
        else:
            hi = mid
    return lo
