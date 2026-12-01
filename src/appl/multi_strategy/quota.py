"""Persistent, provider-authoritative quota state for the Vike free plan.

The provider reports `x-vike-quota-limit`, `x-vike-quota-remaining` and `x-vike-quota-reset` on every response. The
state file keeps the last observed values and the raw reset header. A caller asks `permit(reserve)` BEFORE a request:
when the last observed remaining count is at or below the reserve and the provider's own reset instant has not passed,
no request is made (an exhausted endpoint is never polled). The reset is never inferred from a calendar date: it is
parsed from the header as the provider gave it (ISO-8601, epoch seconds or epoch milliseconds), and when it cannot be
parsed the state stays blocked until a probe after the documented UTC midnight proves otherwise.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path


def parse_reset(raw):
    """Return (epoch_seconds | None, kind). Never guesses a local timezone: a naive ISO string is read as UTC."""
    if raw is None:
        return None, 'absent'
    s = str(raw).strip()
    try:
        v = float(s)
        if v > 1e11:
            return v / 1000.0, 'epoch_ms'
        if v > 1e8:
            return v, 'epoch_s'
        return None, 'relative_seconds_unsupported'
    except ValueError:
        pass
    if len(s) == 10 and s[4] == '-' and s[7] == '-':
        # The provider sends a bare date ("2026-12-02", measured 2026-12-01). It states no time and no timezone: UTC midnight is the
        # project's documented reading and stays an ASSUMPTION; the first request after that instant verifies it.
        try:
            return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp(), 'date_only_assumed_utc_midnight'
        except ValueError:
            return None, 'unparsed'
    try:
        d = datetime.fromisoformat(s.replace('Z', '+00:00'))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp(), 'iso8601'
    except ValueError:
        return None, 'unparsed'


class QuotaState:
    def __init__(self, path, clock=time.time):
        self.path, self.clock = Path(path), clock
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {'observations': []}

    def observe(self, headers: dict, source: str):
        """Record the provider's headers after a response (including 429)."""
        h = {k.lower(): v for k, v in (headers or {}).items()}
        if not any(k.startswith('x-vike-quota') for k in h):
            return None
        reset_ts, kind = parse_reset(h.get('x-vike-quota-reset'))
        rec = {'observed_utc': datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(), 'source': source,
               'limit': _int(h.get('x-vike-quota-limit')), 'remaining': _int(h.get('x-vike-quota-remaining')),
               'reset_raw': h.get('x-vike-quota-reset'), 'reset_epoch': reset_ts, 'reset_format': kind}
        now = self.clock()
        if rec['remaining'] is not None and rec['remaining'] <= 0 and reset_ts is not None and reset_ts <= now:
            # The provider says it has reset yet still refuses: do not poll again for an hour (never hammer, never circumvent).
            rec['reset_epoch'] = now + 3600
            rec['note'] = 'header reset instant already passed but quota is still 0; blocked for one hour'
        self.state['observations'].append(rec)
        self.state['last'] = rec
        self._save()
        return rec

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.state, indent=1, sort_keys=True))
        tmp.replace(self.path)

    def permit(self, reserve: int = 0) -> tuple[bool, str]:
        last = self.state.get('last')
        if not last or last.get('remaining') is None:
            return True, 'no quota observation yet: one request is allowed and will report the provider headers'
        if last['remaining'] > reserve:
            return True, f"{last['remaining']} requests remaining at last observation"
        reset = last.get('reset_epoch')
        if reset is not None and self.clock() >= reset:
            return True, 'the provider reset instant has passed'
        if reset is None:
            return False, 'quota exhausted and the reset header could not be parsed; waiting for the documented UTC midnight, then probe once'
        wait = reset - self.clock()
        return False, f'quota exhausted ({last["remaining"]} remaining, reserve {reserve}); provider reset in {wait / 3600:.2f} h'


def _int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None
