"""When a frozen model applies, and when each observation design looks.

The models were fitted at decision times t = E - h exactly (E = scheduled end). Between horizons none of them applies.

  * EM1, EM2-MF-0: inside [E - h, E - h + h/12]   (WINDOW-TOLERANCE-1 admitted this window; label EXPERIMENTAL WINDOW)
  * C1:            the first quote in [E - h, E - h + 300 s]   (WINDOW-TOLERANCE-1 did not admit a window)
  * daily_calendar design: the horizon by calendar date at 14:00 UTC, as VIKE-REPLAY-1 does it ('24h': ends tomorrow, '7d':
    ends in 7 days). This is the current practice, kept as the reference arm.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ..calibration.observations import HORIZONS

WINDOW_FRACTION = 1 / 12
CROSSING_S = 300
MIN_AGE_S = 86_400                   # training rule: the market existed for at least one day at t
DAILY_HOUR = 14
DESIGNS = ('daily_calendar', 'daily_window', 'periodic', 'continuous')
MODEL_WINDOW = {'EM1': 'fraction', 'EM2-MF-0': 'fraction', 'C1': 'crossing'}


def width_s(model: str, horizon: str) -> float:
    return HORIZONS[horizon] * WINDOW_FRACTION if MODEL_WINDOW[model] == 'fraction' else CROSSING_S


def active(model: str, end_ts: int, now_s: float) -> str | None:
    """The horizon whose window contains now, or None. Windows never overlap."""
    left = end_ts - now_s
    for name, h in HORIZONS.items():
        if h - width_s(model, name) <= left <= h:
            return name
    return None


def calendar_horizon(end_ts: int, now_s: float) -> str | None:
    day = lambda ts: datetime.fromtimestamp(ts, timezone.utc).date()
    return {1: '24h', 7: '7d'}.get((day(end_ts) - day(now_s)).days)


def horizon_for(design: str, model: str, end_ts: int, now_s: float) -> str | None:
    return calendar_horizon(end_ts, now_s) if design == 'daily_calendar' else active(model, end_ts, now_s)


def next_instant(design: str, after_ms: int, periodic_s: int) -> int | None:
    """The first scheduled look of a clock-driven design strictly after `after_ms`; None for the event-driven design."""
    if design == 'continuous':
        return None
    step = periodic_s * 1000 if design == 'periodic' else 86_400_000
    offset = 0 if design == 'periodic' else DAILY_HOUR * 3_600_000
    return ((after_ms - offset) // step + 1) * step + offset


def opens_within(end_ts: int, now_s: float, ahead_s: float) -> bool:
    """A window of some model is open now or opens within `ahead_s`: the polling planner looks at these first."""
    left = end_ts - now_s
    return any(h - h * WINDOW_FRACTION <= left <= h + ahead_s for h in HORIZONS.values())
