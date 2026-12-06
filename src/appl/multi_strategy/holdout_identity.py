"""Identity-level protection of the sealed V2 final holdout.

`holdout_guard.py` checks dates only. The original V2 registration (config/preregistration_v2.yaml, `splits_A.final`) defines the
holdout by WHOLE EVENTS whose scheduled end lies in 2026-10-01..2026-11-15, "a market never changes split", and the listing that
built it kept only the first K events per (tag, day). So the listed events are a sample of the sealed set, and an end date alone
is not enough either: the V2 listing records only the LATEST scheduled end (config/preregistration_v2.yaml, `E_limitation`), and
resolution times in experiment 2 ranged from 166 hours before to 34.8 hours after the provider end date (n=1240), so the end date
is a noisy marker of when an event is decided. This module therefore refuses a market when ANY of these holds:

1. identity: its event id, condition id or a token id is one of the protected identities;
2. date: its scheduled end lies inside the window widened by END_MARGIN_DAYS on both sides (a TIGHTENING of the registered rule,
   recorded as config/amendment_holdout_identity_1.yaml, owner decision 2026-12-06, before any new data);
3. relation: its slug family key or recurring-series stem equals one of a protected event (a related-event exclusion: such a
   series may not be used as fresh validation of a candidate that will later meet the holdout);
4. observation: any observation date lies inside the window (the existing registered rule, unchanged: refused for outcome access).

Only identifiers and dates are held here. No outcome field is ever loaded.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

PROTECTED = (date(2026, 10, 1), date(2026, 11, 15))
END_MARGIN_DAYS = 2   # owner decision 2026-12-06 (config/amendment_holdout_identity_1.yaml); covers the measured drift (max 34.8 h) with room

_MONTHS = r'(january|february|march|april|may|june|july|august|september|october|november|december)'


def slug_family(slug: str) -> str:
    """Same key as multi_strategy.expansion.slug_family (first four slug words)."""
    return 'fam:' + '-'.join(str(slug).split('-')[:4])


def series_stem(slug: str) -> str:
    """Recurring-series stem: the slug with a trailing date part ('-on-november-16-2026-...', '-december-31') removed."""
    s = str(slug).lower()
    s = re.sub(r'-(on|by|in|before|after)?-?' + _MONTHS + r'(-\d{1,2})?(-\d{4})?.*$', '', s)
    s = re.sub(r'-\d{4}-\d{2}-\d{2}.*$', '', s)
    return s


def _day(x) -> date:
    if isinstance(x, datetime):
        return x.astimezone(timezone.utc).date() if x.tzinfo else x.date()
    if isinstance(x, (int, float)):
        return datetime.fromtimestamp(float(x), timezone.utc).date()
    if isinstance(x, date):
        return x
    return date.fromisoformat(str(x)[:10])


@dataclass
class ProtectedRegistry:
    events: set = field(default_factory=set)
    conditions: set = field(default_factory=set)
    tokens: set = field(default_factory=set)
    families: set = field(default_factory=set)
    stems: set = field(default_factory=set)

    @classmethod
    def from_priceset_events(cls, path) -> 'ProtectedRegistry':
        """Build from data/protected/priceset/events.jsonl. Reads ids, slugs and tokens only; `outcomePrices` etc. are never touched."""
        reg = cls()
        for line in Path(path).read_text().splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            reg.events.add(str(e['id']))
            reg.families.add(slug_family(e['slug']))
            reg.stems.add(series_stem(e['slug']))
            for m in e.get('markets', []):
                reg.conditions.add(str(m['conditionId']).lower())
                t = m.get('clobTokenIds')
                if isinstance(t, str):
                    try:
                        t = json.loads(t)
                    except ValueError:
                        t = []
                reg.tokens.update(str(x) for x in (t or []))
        return reg

    def to_json(self) -> dict:
        return {k: sorted(v) for k, v in self.__dict__.items()}

    @classmethod
    def from_json(cls, d) -> 'ProtectedRegistry':
        return cls(**{k: set(v) for k, v in d.items()})


def classify(reg: ProtectedRegistry, *, condition_id=None, token_ids=(), event_id=None, slug=None, scheduled_end=None,
             observation_dates=()) -> tuple[bool, list[str]]:
    """Return (admissible, reasons). An empty reasons list means admissible. Any missing scheduled end is itself a refusal."""
    why: list[str] = []
    if event_id is not None and str(event_id) in reg.events:
        why.append('identity:event')
    if condition_id is not None and str(condition_id).lower() in reg.conditions:
        why.append('identity:condition')
    if any(str(t) in reg.tokens for t in token_ids):
        why.append('identity:token')
    if scheduled_end is None:
        why.append('date:no_scheduled_end')
    else:
        lo = PROTECTED[0] - timedelta(days=END_MARGIN_DAYS)
        hi = PROTECTED[1] + timedelta(days=END_MARGIN_DAYS)
        if lo <= _day(scheduled_end) <= hi:
            why.append('date:scheduled_end_in_window_or_margin')
    if slug is not None:
        if slug_family(slug) in reg.families:
            why.append('related:slug_family')
        if series_stem(slug) in reg.stems:
            why.append('related:recurring_series')
    if any(PROTECTED[0] <= _day(d) <= PROTECTED[1] for d in observation_dates):
        why.append('observation:inside_window')
    return (not why, why)
