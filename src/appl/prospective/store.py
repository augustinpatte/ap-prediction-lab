"""Persistent state of the collector: market history, observation queue, observation log, gaps and usage.

One SQLite file (`state.db`) plus daily observation files (`obs/YYYYMMDD.jsonl`, gzipped once the UTC day is over).
Everything the collector needs after a crash is here, so a restart resumes from the checkpoint and cannot duplicate a decision:
  * a task key is unique (INSERT OR IGNORE), so scheduling twice schedules once;
  * an observation id is unique, so recording twice records once, and loading deduplicates a line that was written but not indexed;
  * portfolio balances live in the engine databases, which are never reset by this module.
"""
from __future__ import annotations

import gzip
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from appl.prospective import selector

SCHEMA = '''
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS market_versions (market TEXT NOT NULL, observed REAL NOT NULL, end_ts REAL NOT NULL, rule_sha256 TEXT NOT NULL,
    record TEXT NOT NULL, PRIMARY KEY(market, observed));
CREATE TABLE IF NOT EXISTS latest (market TEXT PRIMARY KEY, observed REAL NOT NULL, first_seen REAL NOT NULL, end_ts REAL NOT NULL, record TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rules (sha256 TEXT PRIMARY KEY, description TEXT NOT NULL, resolution_source TEXT NOT NULL, first_seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tasks (key TEXT PRIMARY KEY, kind TEXT NOT NULL, market TEXT NOT NULL, horizon TEXT, token TEXT, start REAL NOT NULL,
    end_ts REAL NOT NULL, next_at REAL NOT NULL, tier INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    finished REAL);
CREATE INDEX IF NOT EXISTS tasks_open ON tasks(status, next_at);
CREATE TABLE IF NOT EXISTS observations (obs_id TEXT PRIMARY KEY, token TEXT NOT NULL, local_ts_ms INTEGER NOT NULL, task TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS quality (day TEXT NOT NULL, kind TEXT NOT NULL, reason TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(day, kind, reason));
CREATE TABLE IF NOT EXISTS gaps (id INTEGER PRIMARY KEY AUTOINCREMENT, start_ts REAL NOT NULL, end_ts REAL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usage (day TEXT PRIMARY KEY, requests INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0, errors INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS hourly (hour TEXT PRIMARY KEY, requests INTEGER NOT NULL DEFAULT 0);
'''
OPEN = ('pending',)
TERMINAL = ('done', 'missed', 'failed', 'shed', 'superseded')


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y%m%d')


def utc_hour(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y%m%d%H')


class Store:
    def __init__(self, state_dir):
        self.dir = Path(state_dir)
        (self.dir / 'obs').mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.dir / 'state.db'), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript(SCHEMA)
        self._obs_file = None

    def close(self):
        if self._obs_file:
            self._obs_file.close()
        self.db.close()

    # ---- small key/value state (heartbeat, last refresh) ----------------------------------------------------------
    def get(self, key, default=None):
        r = self.db.execute('SELECT value FROM state WHERE key=?', (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def save(self, key, value):
        self.db.execute('INSERT OR REPLACE INTO state VALUES (?,?)', (key, json.dumps(value)))

    # ---- market metadata history -------------------------------------------------------------------------------------
    def upsert_market(self, record: dict, observed: float) -> str:
        """Append a version when the scheduled end or the resolution-rule text changed. Returns the change kind."""
        m, rule = record['market'], record['rule']
        cur = self.db.execute('SELECT * FROM latest WHERE market=?', (m['id'],)).fetchone()
        self.db.execute('INSERT OR IGNORE INTO rules VALUES (?,?,?,?)', (rule['rule_sha256'], rule['description'], rule['resolution_source'], observed))
        payload = json.dumps({'market': m, 'rule_sha256': rule['rule_sha256'], 'objectivity': rule['objectivity']}, sort_keys=True)
        if cur is None:
            kind = 'new'
        else:
            prev = json.loads(cur['record'])
            changed_end = float(cur['end_ts']) != float(m['end'])
            changed_rule = prev['rule_sha256'] != rule['rule_sha256']
            if not (changed_end or changed_rule):
                return 'unchanged'
            kind = 'end_and_rule_changed' if changed_end and changed_rule else ('end_changed' if changed_end else 'rule_changed')
        self.db.execute('INSERT OR IGNORE INTO market_versions VALUES (?,?,?,?,?)', (m['id'], observed, m['end'], rule['rule_sha256'], payload))
        self.db.execute('INSERT INTO latest VALUES (?,?,?,?,?) ON CONFLICT(market) DO UPDATE SET observed=excluded.observed,end_ts=excluded.end_ts,record=excluded.record',
                        (m['id'], observed, observed, m['end'], payload))
        return kind

    def latest_markets(self) -> list[dict]:
        return [json.loads(r['record'])['market'] for r in self.db.execute('SELECT record FROM latest ORDER BY market')]

    def first_seen(self, market) -> float | None:
        r = self.db.execute('SELECT first_seen FROM latest WHERE market=?', (market,)).fetchone()
        return r[0] if r else None

    # ---- observation queue ---------------------------------------------------------------------------------------------
    def add_task(self, key, kind, market, horizon, token, start, end_ts, tier) -> bool:
        cur = self.db.execute('INSERT OR IGNORE INTO tasks (key,kind,market,horizon,token,start,end_ts,next_at,tier,status) VALUES (?,?,?,?,?,?,?,?,?,?)',
                              (key, kind, market, horizon, token, start, end_ts, start, tier, 'pending'))
        return cur.rowcount == 1

    def sync_decision_tasks(self, record: dict, observed: float, settings: dict) -> dict:
        """Create decision-poll tasks for the future instants of the CURRENT scheduled end; supersede pending ones for an old end.
        A horizon that already has a finished decision task is never scheduled again (the engine keeps one decision per horizon)."""
        m = record['market']
        lead = settings['observation']['decision_lead_seconds']
        from appl.em1_paper.engine import HORIZONS
        every = {f"d:{m['id']}:{h}:{int(float(m['end']) - s)}" for h, s in HORIZONS.items()}      # instants of the current end, past ones included
        wanted = {}
        for h, due in selector.schedule(m['end'], observed, settings['observation']['min_lead_seconds']):      # an instant too close at first sight is not scheduled
            wanted[f"d:{m['id']}:{h}:{int(due)}"] = (h, due)
        finished = {r['horizon'] for r in self.db.execute("SELECT horizon FROM tasks WHERE kind='decision' AND market=? AND status IN ('done','failed','missed','shed')", (m['id'],))}
        created = superseded = 0
        for r in self.db.execute("SELECT key FROM tasks WHERE kind='decision' AND market=? AND status='pending'", (m['id'],)).fetchall():
            if r['key'] not in every:      # only an instant that no longer belongs to the scheduled end is replaced; a closed window is expired as MISSED instead
                self.db.execute("UPDATE tasks SET status='superseded', reason='scheduled_end_changed', finished=? WHERE key=?", (observed, r['key']))
                superseded += 1
        for key, (h, due) in wanted.items():
            if h in finished:
                continue
            created += self.add_task(key, 'decision', m['id'], h, None, due - lead, due, m['tier'])
        return {'created': created, 'superseded': superseded}

    def supersede_market(self, market, reason, now):
        self.db.execute("UPDATE tasks SET status='superseded', reason=?, finished=? WHERE market=? AND kind='decision' AND status='pending'",
                        (reason[:80], now, market))

    def due_tasks(self, now: float, limit: int = 50) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM tasks WHERE status='pending' AND next_at<=? ORDER BY next_at, tier, key LIMIT ?", (now, limit)).fetchall()

    def next_wakeup(self) -> float | None:
        r = self.db.execute("SELECT MIN(next_at) FROM tasks WHERE status='pending'").fetchone()
        return r[0]

    def reschedule(self, key, next_at, attempts):
        self.db.execute('UPDATE tasks SET next_at=?, attempts=? WHERE key=?', (next_at, attempts, key))

    def finish(self, key, status, reason, now):
        assert status in TERMINAL
        self.db.execute('UPDATE tasks SET status=?, reason=?, finished=? WHERE key=? AND status=?', (status, reason, now, key, 'pending'))

    def frontier(self, now: float) -> float:
        """Replay may advance only to the earliest instant whose observation task is not yet resolved."""
        r = self.db.execute("SELECT MIN(start) FROM tasks WHERE status='pending'").fetchone()[0]
        return now if r is None else min(now, r)

    def task_counts(self) -> dict:
        out = {}
        for r in self.db.execute('SELECT kind,status,COALESCE(reason,"") AS reason,COUNT(*) n FROM tasks GROUP BY kind,status,reason'):
            out[f"{r['kind']}:{r['status']}:{r['reason']}".rstrip(':')] = r['n']
        return out

    # ---- observations ---------------------------------------------------------------------------------------------------
    def record_observation(self, row: dict) -> bool:
        """Append one valid book row. Returns False (and writes nothing) when this observation id exists."""
        if self.db.execute('SELECT 1 FROM observations WHERE obs_id=?', (row['obs_id'],)).fetchone():
            return False
        path = self.dir / 'obs' / f"{utc_day(row['local_ts_ms'] / 1000.)}.jsonl"
        with path.open('a') as f:
            f.write(json.dumps(row, sort_keys=True, allow_nan=False) + '\n')
            f.flush()
            os.fsync(f.fileno())
        self.db.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?,?)', (row['obs_id'], row['token'], row['local_ts_ms'], row['task']))
        return True

    def note_quality(self, now, kind, reason, n=1):
        self.db.execute('INSERT INTO quality VALUES (?,?,?,?) ON CONFLICT(day,kind,reason) DO UPDATE SET n=n+?', (utc_day(now), kind, str(reason)[:80], n, n))

    def iter_observations(self):
        """Every stored row in time order, deduplicated by observation id. A torn final line (crash mid-write) is ignored."""
        seen = set()
        for path in sorted((self.dir / 'obs').glob('*.jsonl*')):
            opener = gzip.open if path.suffix == '.gz' else open
            try:
                with opener(path, 'rt') as f:
                    for line in f:
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        if row['obs_id'] not in seen:
                            seen.add(row['obs_id'])
                            yield row
            except (EOFError, OSError):
                continue

    def compact(self, now: float, after_days: int = 1) -> list[str]:
        """Gzip finished UTC days. The plain file is removed only after the compressed copy has the same line count."""
        done = []
        today = utc_day(now)
        for path in sorted((self.dir / 'obs').glob('*.jsonl')):
            day = path.stem
            if day >= today or (datetime.strptime(today, '%Y%m%d') - datetime.strptime(day, '%Y%m%d')).days < after_days:
                continue
            text = path.read_bytes()
            target = path.with_suffix('.jsonl.gz')
            tmp = target.with_name(target.name + '.tmp')
            with gzip.open(tmp, 'wb', compresslevel=6) as g:
                g.write(text)
            with gzip.open(tmp, 'rb') as g:
                ok = g.read() == text
            if ok:
                tmp.replace(target)
                path.unlink()
                done.append(day)
            else:
                tmp.unlink(missing_ok=True)
        return done

    # ---- gaps and usage ---------------------------------------------------------------------------------------------------
    def open_gap(self, start, reason) -> int:
        return self.db.execute('INSERT INTO gaps (start_ts,end_ts,reason) VALUES (?,NULL,?)', (start, reason)).lastrowid

    def close_gap(self, gap_id, end):
        self.db.execute('UPDATE gaps SET end_ts=? WHERE id=?', (end, gap_id))

    def add_closed_gap(self, start, end, reason):
        self.db.execute('INSERT INTO gaps (start_ts,end_ts,reason) VALUES (?,?,?)', (start, end, reason))

    def all_gaps(self) -> list[tuple]:
        return [(r['start_ts'], r['end_ts']) for r in self.db.execute('SELECT start_ts,end_ts FROM gaps ORDER BY id')]

    def gap_overlapping(self, a, b):
        r = self.db.execute('SELECT reason FROM gaps WHERE start_ts<=? AND (end_ts IS NULL OR end_ts>=?) ORDER BY id LIMIT 1', (b, a)).fetchone()
        return r[0] if r else None

    def add_usage(self, now, requests=0, nbytes=0, errors=0):
        self.db.execute('INSERT INTO usage VALUES (?,?,?,?) ON CONFLICT(day) DO UPDATE SET requests=requests+?, bytes=bytes+?, errors=errors+?',
                        (utc_day(now), requests, nbytes, errors, requests, nbytes, errors))
        if requests:
            self.db.execute('INSERT INTO hourly VALUES (?,?) ON CONFLICT(hour) DO UPDATE SET requests=requests+?', (utc_hour(now), requests, requests))

    def usage_today(self, now) -> dict:
        r = self.db.execute('SELECT requests,bytes,errors FROM usage WHERE day=?', (utc_day(now),)).fetchone()
        h = self.db.execute('SELECT requests FROM hourly WHERE hour=?', (utc_hour(now),)).fetchone()
        return {'requests': r[0] if r else 0, 'bytes': r[1] if r else 0, 'errors': r[2] if r else 0, 'requests_this_hour': h[0] if h else 0}
