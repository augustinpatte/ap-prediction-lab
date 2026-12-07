"""Foreground scheduled-snapshot collector. Deterministic: no model of any kind is consulted here.

One loop, started by hand, stopped by Ctrl-C or --hours. Each pass:
  1. clock and heartbeat checks (wall-clock jump, server-offset, restart gap);
  2. optional metadata refresh (versions scheduled end and rule text with the time they were seen);
  3. expire tasks whose window closed (MISSED, never run late; the reason names a recorded gap when one explains it);
  4. run due observation tasks: decision polls (both tokens, received by the decision instant) and execution polls (the accepted token,
     every few seconds inside [decision + latency, +60 s] until the FIRST valid book is recorded);
  5. advance the existing paper engines to the frontier (the earliest unresolved observation), then queue execution polls for
     newly accepted decisions.
A refusal from the provider (401/403/451) stops everything, writes a latch file and is never retried or routed around.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from appl.em1_paper.clock_quality import server_offset
from appl.em1_paper.public import validate_book
from appl.ingestion.http import AccessRefused, HTTPStatusError
from appl.prospective import gate, selector
from appl.prospective.engines import ProspectiveEngines
from appl.prospective.store import Store, utc_day


class TransientFetchError(RuntimeError):
    """Network or server trouble that may pass (timeouts, 5xx, 429). Counted toward interruption detection."""


class StopCollector(RuntimeError):
    """A condition that must end the session (budget, provider refusal, clock fault that cannot be resolved)."""


class Clock:
    def now(self):
        return time.time()

    def mono(self):
        return time.monotonic()

    def sleep(self, seconds):
        time.sleep(max(0., seconds))


@dataclass
class Fetched:
    raw: dict
    wall_start: float
    wall_end: float
    mono_start: float
    mono_end: float
    nbytes: int


def book_row(raw, token, condition, wall_start, wall_end, task_key, keep_levels):
    """Validated recorded row (top of book plus a few levels) or (None, reason). Receipt time is the recorder's own clock."""
    book, error = validate_book(raw, token, condition, wall_start, wall_end)
    if error:
        return None, error
    bids = sorted(book['bids'], key=lambda x: -x[0])[:keep_levels]
    asks = sorted(book['asks'], key=lambda x: x[0])[:keep_levels]
    local_ms = int(round(wall_end * 1000))
    obs_id = f'{token}:{local_ms}:{task_key}'
    return {'obs_id': obs_id, 'token': token, 'condition': condition.lower(), 'ts_ms': int(float(raw['timestamp'])), 'local_ts_ms': local_ms,
            'start_ms': int(round(wall_start * 1000)), 'bid': bids[0][0], 'ask': asks[0][0], 'bid_size': bids[0][1], 'ask_size': asks[0][1],
            'bids': bids, 'asks': asks, 'book_hash': book.get('exchange_hash'), 'task': task_key}, None


class Collector:
    def __init__(self, root, settings, store: Store, engines: ProspectiveEngines, fetcher, clock, *, authorization: dict,
                 registry=None, consumed=None, ledger=None, max_download_gb=None):
        if not authorization or not authorization.get('permission_record_sha256') or not authorization.get('registration_hash'):
            raise gate.CollectionRefused('a collector cannot be constructed without the gate evidence from gate.require_open')
        self.root, self.s, self.store, self.engines, self.fetcher, self.clock = root, settings, store, engines, fetcher, clock
        self.authorization, self.registry, self.consumed = authorization, registry, consumed
        self.ledger, self.max_download_gb = ledger, max_download_gb
        self.o, self.rel, self.q = settings['observation'], settings['reliability'], settings['quota']
        self.consecutive_failures = 0
        self._probe_index, self._next_probe = 0, 0.
        self.interrupted = None            # gap id while the network is considered down
        self.clock_blocked = None          # gap id while the clock cannot be trusted
        self.offset = None
        self._last_wall = self._last_mono = None
        self._last_advance = -1e18
        self._last_frontier = None
        self._last_sync = {}
        self.stopped = None
        self.log = []

    # ---- start / stop -------------------------------------------------------------------------------------------------------
    def start(self):
        now = self.clock.now()
        self.engines.load(self.store)
        fixed = self.engines.reconcile(self.store)
        beat = self.store.get('heartbeat')
        gap = None
        if beat is not None and now - beat > self.rel['restart_gap_seconds']:
            gap = (beat, now)
            self.store.add_closed_gap(beat, now, 'collector_not_running')
        elif beat is not None and now < beat:
            raise StopCollector('the clock is earlier than the last recorded heartbeat; refusing to record')
        self.store.save('heartbeat', now)
        self.store.save('session_started', now)
        self._check_server_clock(now)
        self.log.append({'event': 'start', 'at': now, 'engine_reconciled': fixed, 'restart_gap': gap, 'rows_loaded': self.engines.row_count})
        return gap

    def stop(self, reason):
        self.stopped = reason
        self.store.save('stopped', {'at': self.clock.now(), 'reason': reason})

    # ---- clock ----------------------------------------------------------------------------------------------------------------------
    def _check_wall_jump(self, now, mono):
        if self._last_wall is not None:
            wall_d, mono_d = now - self._last_wall, mono - self._last_mono
            if wall_d < -1e-9 or abs(wall_d - mono_d) > self.rel['max_wall_jump_seconds']:
                self.store.add_closed_gap(self._last_wall, now, 'wall_clock_jump')
                self.store.note_quality(now, 'clock', 'wall_clock_jump')
                self.log.append({'event': 'wall_clock_jump', 'wall_delta': wall_d, 'monotonic_delta': mono_d})
                self._check_server_clock(now, force=True)
        self._last_wall, self._last_mono = now, mono

    def _check_server_clock(self, now, force=False):
        last = self.store.get('clock_sample')
        if not force and last is not None and now - last < self.rel['clock_resample_seconds']:
            return
        try:
            ws, ms = self.clock.now(), self.clock.mono()
            value = self.fetcher.server_time()
            we, me = self.clock.now(), self.clock.mono()
            self._count_request(now, 0)
            sample = server_offset(value, ws, we, ms, me)
        except AccessRefused as exc:
            self._refused(str(exc))
        except (TransientFetchError, ValueError) as exc:
            self.store.note_quality(now, 'clock', f'sample_failed:{type(exc).__name__}')
            return
        self.offset = sample
        self.store.save('clock_sample', now)
        bad = abs(sample['offset_seconds']) + sample['uncertainty_seconds'] > self.rel['clock_max_offset_seconds'] + 1.0
        if bad and self.clock_blocked is None:
            self.clock_blocked = self.store.open_gap(now, 'clock_offset_too_large')
        elif not bad and self.clock_blocked is not None:
            self.store.close_gap(self.clock_blocked, now)
            self.clock_blocked = None
        self.store.save('clock_offset', {'offset_seconds': sample['offset_seconds'], 'uncertainty_seconds': sample['uncertainty_seconds'], 'at': now})

    # ---- accounting and quota ------------------------------------------------------------------------------------------------
    def _count_request(self, now, nbytes, error=False):
        self.store.add_usage(now, requests=1, nbytes=nbytes, errors=1 if error else 0)

    def shed_reason(self, tier, now):
        u, q = self.store.usage_today(now), self.q
        if (u['requests'] >= q['max_requests_per_day'] or u['requests_this_hour'] >= q['max_requests_per_hour']
                or u['bytes'] >= q['max_download_mb_per_day'] * 1e6):
            return 'quota_hard_cap'
        frac = max(u['requests'] / q['max_requests_per_day'], u['bytes'] / (q['max_download_mb_per_day'] * 1e6))
        if tier >= 2 and frac >= q['shed_tier2_at_fraction']:
            return 'quota_shed_exploratory'
        if tier >= 1 and frac >= q['shed_tier1_at_fraction']:
            return 'quota_shed_secondary'
        return None

    def _refused(self, detail):
        gate.record_refusal(self.s['_state_dir'], detail, self.clock.now())
        self.stop('provider_refusal')
        raise StopCollector('the provider refused access; collection stopped and latched, nothing was retried or routed around')

    # ---- fetching ---------------------------------------------------------------------------------------------------------------------
    def _fetch_book(self, token, condition, task, now):
        """One /book request. Returns (row, reason). Raises StopCollector on refusal."""
        try:
            f = self.fetcher.fetch_book(token)
        except AccessRefused as exc:
            self._count_request(now, 0, error=True)
            self._refused(str(exc))
        except TransientFetchError as exc:
            self._count_request(now, 0, error=True)
            self._note_failure(now, str(exc))
            return None, 'network'
        except HTTPStatusError as exc:           # e.g. 404 for a delisted token: the request reached the provider, so this is not an outage
            self._count_request(now, 0, error=True)
            reason = f'http_{exc.response.status_code}'
            self.store.note_quality(now, 'book', reason)
            return None, reason
        self._count_request(self.clock.now(), f.nbytes)
        self.consecutive_failures = 0
        if abs((f.wall_end - f.wall_start) - (f.mono_end - f.mono_start)) > self.rel['max_wall_jump_seconds']:
            self.store.note_quality(now, 'book', 'wall_clock_jump')
            return None, 'wall_clock_jump'
        if self.clock_blocked is not None:
            self.store.note_quality(now, 'book', 'clock_untrusted')
            return None, 'clock_untrusted'
        row, error = book_row(f.raw, token, condition, f.wall_start, f.wall_end, task['key'], self.o['keep_book_levels'])
        if error:
            self.store.note_quality(now, 'book', error)
            return None, error
        self.store.record_observation(row)
        self.engines.add_row(row)
        return row, None

    def _note_failure(self, now, why):
        self.consecutive_failures += 1
        self.store.note_quality(now, 'network', why[:60])
        if self.consecutive_failures >= self.rel['network_failures_to_interrupt'] and self.interrupted is None:
            self.interrupted = self.store.open_gap(now, 'network_interrupted')
            self._probe_index = 0
            self._next_probe = now
            self.log.append({'event': 'network_interrupted', 'at': now})

    def _probe(self, now):
        """While interrupted: one cheap /time request on a backing-off schedule until it answers."""
        if now < self._next_probe:
            return
        try:
            self.fetcher.server_time()
            self._count_request(now, 0)
        except AccessRefused as exc:
            self._refused(str(exc))
        except TransientFetchError:
            self._count_request(now, 0, error=True)
            steps = self.rel['network_probe_seconds']
            self._next_probe = now + steps[min(self._probe_index, len(steps) - 1)]
            self._probe_index += 1
            return
        self.store.close_gap(self.interrupted, now)
        self.log.append({'event': 'network_restored', 'at': now})
        self.interrupted, self.consecutive_failures = None, 0

    def _account_listing(self, now, error=False):
        requests, nbytes = self.fetcher.take_usage()
        self.store.add_usage(now, requests=requests, nbytes=nbytes, errors=1 if error else 0)

    # ---- metadata ------------------------------------------------------------------------------------------------------------------
    def refresh_metadata(self, now):
        u = self.store.usage_today(now)
        frac = max(u['requests'] / self.q['max_requests_per_day'], u['bytes'] / (self.q['max_download_mb_per_day'] * 1e6))
        if frac >= self.q['shed_tier1_at_fraction']:
            self.store.note_quality(now, 'metadata', 'refresh_skipped_quota')        # observations come first; a listing can wait
            self.store.save('last_refresh', now)
            return None
        try:
            events = self.fetcher.list_events()
        except AccessRefused as exc:
            self._refused(str(exc))
        except TransientFetchError as exc:
            self._account_listing(now, error=True)
            self._note_failure(now, str(exc))
            return None
        self._account_listing(now)
        now = self.clock.now()          # metadata is known from its RECEIPT, not from when the listing was requested
        rejected = {}
        records, counts = selector.select_universe(events, self.s, observed=now, registry=self.registry, consumed=self.consumed, rejected=rejected)
        self._disable(rejected, now)
        disabled = self.store.get('disabled_markets') or {}
        changes = {}
        for rec in records:
            if rec['market']['id'] in disabled:          # once inadmissible it stays out: no silent re-entry
                continue
            kind = self.store.upsert_market(rec, now)
            changes[kind] = changes.get(kind, 0) + 1
            if kind != 'unchanged':
                problems = self.engines.admit(rec['market'], now)
                for p in problems:
                    self.store.note_quality(now, 'identity_conflict', p[:60])
            self.store.sync_decision_tasks(rec, now, self.s)
        for reason, n in counts.items():
            self.store.note_quality(now, 'selection_excluded', reason, n)
        self.store.save('last_refresh', now)
        self.store.save('last_selection', {'at': now, 'admitted': len(records), 'excluded': counts, 'changes': changes})
        return {'admitted': len(records), 'excluded': counts, 'changes': changes}

    def _disable(self, rejected: dict, now):
        """Markets admitted earlier that the same rules now refuse. `no_future_decision_instant` only means every instant has passed.
        A market missing from a listing is NOT disabled: listings are capped, so absence proves nothing."""
        disabled = self.store.get('disabled_markets') or {}
        for cid, why in sorted(rejected.items()):
            if why == 'no_future_decision_instant' or cid in disabled or self.store.first_seen(cid) is None:
                continue
            disabled[cid] = {'reason': why, 'at': now}
            self.store.supersede_market(cid, 'inadmissible:' + why, now)
            self.engines.disable(cid)
            self.store.note_quality(now, 'disabled', why)
        self.store.save('disabled_markets', disabled)

    # ---- tasks -------------------------------------------------------------------------------------------------------------------------
    def expire(self, now):
        grace = self.o['task_grace_seconds']
        for t in self.store.db.execute("SELECT * FROM tasks WHERE status='pending' AND end_ts+?<?", (grace, now)).fetchall():
            gap = self.store.gap_overlapping(t['start'], t['end_ts'])
            self.store.finish(t['key'], 'missed', f'collection_gap:{gap}' if gap else 'window_closed_before_run', now)

    def run_task(self, t, now):
        shed = self.shed_reason(t['tier'], now)
        if shed:
            self.store.finish(t['key'], 'shed', shed, now)
            return
        latest = self.store.db.execute('SELECT record FROM latest WHERE market=?', (t['market'],)).fetchone()
        if latest is None:
            self.store.finish(t['key'], 'failed', 'market_unknown', now)
            return
        import json
        market = json.loads(latest['record'])['market']
        if t['kind'] == 'decision':
            self._run_decision(t, market, now)
        else:
            self._run_exec(t, market, now)

    def _run_decision(self, t, market, now):
        rows = {}
        reasons = []
        for side, token in zip(('A', 'B'), market['tokens']):
            row, why = self._fetch_book(token, market['id'], t, now)
            if row:
                rows[side] = row
            else:
                reasons.append(why)
        if len(rows) == 2:
            late = max(r['local_ts_ms'] for r in rows.values()) / 1000. > t['end_ts']
            self.store.finish(t['key'], 'failed' if late else 'done', 'received_after_decision_instant' if late else None, self.clock.now())
            return
        attempts = t['attempts'] + 1
        retry_at = self.clock.now() + 2.
        if attempts >= self.o['max_decision_attempts'] or retry_at >= t['end_ts']:
            self.store.finish(t['key'], 'failed', 'invalid_or_missing_book:' + ','.join(sorted(set(reasons))), self.clock.now())
        else:
            self.store.reschedule(t['key'], retry_at, attempts)

    def _run_exec(self, t, market, now):
        row, why = self._fetch_book(t['token'], market['id'], t, now)
        if row:
            self.store.finish(t['key'], 'done', None, self.clock.now())
            return
        nxt = self.clock.now() + self.o['exec_poll_interval_seconds']
        if nxt > t['end_ts']:
            self.store.finish(t['key'], 'missed', 'no_valid_book_in_window:' + str(why), self.clock.now())
        else:
            self.store.reschedule(t['key'], nxt, t['attempts'] + 1)

    # ---- engines -----------------------------------------------------------------------------------------------------------------------------
    def advance(self, now, force=False):
        frontier = self.store.frontier(now)
        if not force and (frontier == self._last_frontier and now - self._last_advance < 30):
            return None
        if not force and now - self._last_advance < 5:
            return None
        markets = self.store.latest_markets()
        self.engines.set_gaps(self.store.all_gaps())
        result = self.engines.advance(markets, frontier)
        self._last_advance, self._last_frontier = now, frontier
        window = self.o['exec_window_seconds']
        tier = {m['id']: m['tier'] for m in markets}
        for (token, t0), info in self.engines.exec_windows().items():
            self.store.add_task(f'x:{token}:{int(t0 * 1000)}', 'exec', info['market'], info['horizon'], token, t0, t0 + window, tier.get(info['market'], 1))
        return result

    # ---- main loop --------------------------------------------------------------------------------------------------------------------------------
    def step(self):
        """One pass. Returns the earliest time something needs attention (for the caller to sleep until)."""
        now, mono = self.clock.now(), self.clock.mono()
        self._check_wall_jump(now, mono)
        if now - (self.store.get('heartbeat') or 0) >= self.rel['heartbeat_seconds']:
            self.store.save('heartbeat', now)
        self._check_server_clock(now)
        if self.interrupted is not None:
            self._probe(now)
        self.expire(now)          # a window that closed is MISSED (with its cause) before any metadata refresh can touch its task
        last = self.store.get('last_refresh')
        if self.interrupted is None and (last is None or now - last >= self.o['metadata_refresh_seconds']):
            self.refresh_metadata(now)
        if self.interrupted is None:
            for t in self.store.due_tasks(now):
                if self.interrupted is not None:
                    break
                self.run_task(t, self.clock.now())
        self.advance(self.clock.now())
        self._housekeeping(now)
        wake = [self.store.next_wakeup(), (self.store.get('last_refresh') or now) + self.o['metadata_refresh_seconds'],
                now + self.rel['heartbeat_seconds']]
        if self.interrupted is not None:
            wake.append(self._next_probe)
        return min(w for w in wake if w is not None)

    def _housekeeping(self, now):
        day = utc_day(now)
        if self.store.get('compacted_day') != day:
            self.store.compact(now, self.s['retention']['compress_after_days'])
            self.store.save('compacted_day', day)
        if self.ledger is not None:
            total = sum(r['bytes'] for r in self.store.db.execute('SELECT bytes FROM usage'))
            accounted = self.store.get('ledger_bytes_accounted') or 0          # persisted: a restart must not count earlier bytes again
            if total > accounted:
                self.ledger.add('prospective collector', total - accounted, f"run {self.s['run_id']}")
                self.store.save('ledger_bytes_accounted', total)
            if self.max_download_gb is not None and self.ledger.remaining(self.max_download_gb) <= 0:
                self.stop('project_download_budget_exhausted')
                raise StopCollector('the project download budget is exhausted')

    def run(self, stop_at, *, max_steps=None):
        """Run until the clock reaches `stop_at` (epoch seconds). Always leaves the engines advanced and the heartbeat fresh."""
        steps = 0
        try:
            while self.clock.now() < stop_at and self.stopped is None:
                wake = self.step()
                steps += 1
                if max_steps is not None and steps >= max_steps:
                    break
                self.clock.sleep(min(max(wake - self.clock.now(), 0.05), 5., max(stop_at - self.clock.now(), 0.)))
        finally:
            self.store.save('heartbeat', self.clock.now())
        return steps
