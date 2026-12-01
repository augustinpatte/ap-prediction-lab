"""Protected holdout isolation. The V2 final period (scheduled end 2026-10-01 to 2026-11-15) is sealed: no alternative
provider may be used to evaluate economics on events inside it. Any source whose coverage overlaps the window can be used only for
schema or engineering inspection that reads no outcome."""
from __future__ import annotations

from datetime import date

PROTECTED = (date(2026, 10, 1), date(2026, 11, 15))


def _d(x):
    return x if isinstance(x, date) else date.fromisoformat(str(x))


def overlaps_protected(start, end) -> bool:
    s, e = _d(start), _d(end)
    if e < s:
        raise ValueError('end before start')
    return not (e < PROTECTED[0] or s > PROTECTED[1])


def require_admissible_for_evaluation(start, end, *, purpose='economic evaluation'):
    if overlaps_protected(start, end):
        raise PermissionError(f'{purpose} refused: {start}..{end} overlaps the protected V2 final window {PROTECTED[0]}..{PROTECTED[1]}')
    return True


def split_coverage(start, end):
    """Partition a coverage range into (protected_days, admissible_days) for the report."""
    s, e = _d(start), _d(end)
    n = (e - s).days + 1
    prot = sum(1 for i in range(n) if PROTECTED[0] <= date.fromordinal(s.toordinal() + i) <= PROTECTED[1])
    return {'total_days': n, 'protected_days': prot, 'admissible_days': n - prot}
