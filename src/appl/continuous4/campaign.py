"""Read-only view of the VIKE-REPLAY-1 campaign folder. Every function here opens files for reading and nothing else: no lock is
taken, no file is created, no request is made. Journals, snapshots, cached pages, proofs and logs stay exactly as they were.

The campaign's lock is deliberately never touched: holding it for a moment could make the 13:00 run stop as 'busy'.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from ..vike_research import books, dataset, quotes, store
from . import CAMPAIGN_LOG, CAMPAIGN_ROOT

QUOTE_FIELDS = ('p', 'bid', 'ask', 'b_bid', 'b_ask')


class Unreadable(RuntimeError):
    """An input from the campaign is missing or differs from what the campaign journaled. Nothing is decided from it."""


def _lines(path: Path) -> list[dict]:
    """JSON lines; a torn last line (the campaign writing) is ignored."""
    out = []
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


class Campaign:
    def __init__(self, root: Path = CAMPAIGN_ROOT, log: Path = CAMPAIGN_LOG):
        self.root, self.log = Path(root), Path(log)
        self.state = self.root / 'data/vike_expanded'
        self.replay = self.state / 'replay'

    # -- what the campaign has done --------------------------------------------------------------------------------------------
    def journals(self) -> list[dict]:
        if not self.replay.is_dir():
            raise Unreadable(f'no campaign replay folder at {self.replay}')
        return store.journals(self.replay)                    # checks the chain and every universe hash; reads only

    def journal_sha(self, instant: int) -> str:
        return store.sha(self.replay / 'instants' / f'{instant}.json')

    def universe(self, instant: int) -> tuple[dict, str]:
        path = self.replay / f'universe_{instant}.json'
        if not path.exists():
            raise Unreadable(f'no universe snapshot for {instant}')
        return json.loads(path.read_text()), store.sha(path)

    def listed_before(self, cutoff: float) -> set:
        """Condition ids that a universe snapshot received at or before `cutoff` already listed: evidence of the market's age."""
        out: set = set()
        for path in sorted(self.replay.glob('universe_*.json')):
            snap = json.loads(path.read_text())
            if snap.get('received', float('inf')) <= cutoff:
                out |= {r['cid'] for r in snap['rows']}
        return out

    def proofs(self) -> dict:
        return {r['condition_id']: r for r in _lines(self.replay / 'proofs.jsonl') if r.get('status') == 'verified'}

    def binding_fingerprints(self) -> set:
        path = self.root / 'config/vike_replay_binding.json'
        if not path.exists():
            return set()
        return {s['fingerprint'] for s in json.loads(path.read_text()).get('superseded', [])}

    def running(self) -> bool:
        """Is the campaign's daily command (or its preflight) running now?"""
        found = subprocess.run(['/usr/bin/pgrep', '-f', r'vike_research\.py (replay|preflight)$'], capture_output=True, text=True)
        return found.returncode == 0

    def ran_today(self, now: float) -> bool:
        """The campaign's log has an end line dated today (UTC), whatever its status."""
        today = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        if not self.log.exists():
            return False
        return any(line.startswith(f'REPLAY END {today}T') for line in self.log.read_text(errors='replace').splitlines()[-400:])

    # -- requests and latches ----------------------------------------------------------------------------------------------------
    def requests_today(self, now: float) -> int:
        today = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        return sum(1 for e in _lines(self.state / 'requests.jsonl') if str(e.get('utc', '')).startswith(today))

    def quota_remaining(self, now: float) -> int | None:
        """The provider's last figure the campaign recorded, only if it was observed today (UTC)."""
        path = self.root / 'data/multi_strategy/quota_state.json'
        try:
            last = json.loads(path.read_text())['last']
        except (OSError, ValueError, KeyError):
            return None
        today = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        return last.get('remaining') if str(last.get('observed_utc', '')).startswith(today) else None

    def latches(self) -> list[str]:
        return [name for name, path in (('vike', self.state / 'refused.json'), ('rpc', self.replay / 'rpc_refused.json')) if path.exists()]

    # -- recorded quotes ---------------------------------------------------------------------------------------------------------
    def windows(self, instant: int) -> list[dict]:
        return [w for w in _lines(self.state / 'windows.jsonl') if w.get('t') == instant and w.get('complete')]

    def _page(self, params: dict) -> Path:
        """vike_research.client.Vike.cache_path for the events route (a test holds the two together)."""
        key = hashlib.sha256(json.dumps(['/v1/polymarket/events', params], sort_keys=True).encode()).hexdigest()[:24]
        return self.state / 'cache' / f'events__{key}.json.gz'

    def events(self, instant: int, wanted: set) -> tuple[dict, set, dict]:
        """(token -> recorded rows, tokens whose window is complete, page name -> sha256) from the campaign's cache."""
        rows: dict = {}
        complete: set = set()
        pages: dict = {}
        for w in self.windows(instant):
            if not any(tok in wanted for tok in w['tokens']):
                continue
            complete |= set(w['tokens'])
            params = {'token_ids': ','.join(w['tokens']), 'from_ms': str((instant - quotes.BEFORE_S) * 1000),
                      'to_ms': str((instant + quotes.AFTER_S) * 1000), 'limit': '50000'}
            cursor = None
            while True:
                path = self._page(params | ({'cursor': cursor} if cursor else {}))
                if not path.exists():
                    raise Unreadable(f'a cached page of the {instant} window is missing: {path.name}')
                raw = path.read_bytes()
                pages[path.name] = hashlib.sha256(raw).hexdigest()
                page = json.loads(gzip.decompress(raw))['body']
                for e in page['events']:
                    token = str(e['token_id'])
                    if token in wanted:
                        rows.setdefault(token, []).append(e)
                if not page.get('has_more'):
                    break
                cursor = page['next_cursor']
        return rows, complete, pages

    # -- family of a recurring series ----------------------------------------------------------------------------------------------
    def titles(self) -> dict:
        """condition id -> event title, from the market metadata the campaign cached."""
        out = {}
        for path in sorted((self.state / 'cache').glob('markets__*.json.gz')):
            try:
                body = json.loads(gzip.decompress(path.read_bytes()))['body']
            except (OSError, ValueError, EOFError):
                continue
            for m in body if isinstance(body, list) else []:
                if m.get('condition_id') and m.get('event_title'):
                    out[m['condition_id']] = m['event_title']
        return out


def quote_frame(snap_rows: list, instant: int, events: dict, complete: set) -> pl.DataFrame:
    """One row per universe market whose first-token window is complete: decision quote, execution books of both tokens, depth.
    Same readers as the campaign (books.reading, dataset.second_side), so the same numbers."""
    by_key = {(instant, tok): rows for tok, rows in events.items()}
    done = {(instant, tok) for tok in complete}
    out = []
    for r in snap_rows:
        if (instant, r['token_a']) not in done:
            continue
        read = books.reading(by_key.get((instant, r['token_a']), []), instant)
        q, ex, ft = read['quote'], read['execution'], read['features']
        out.append(r | {'p': None if q is None else q['mid'], 'bid': None if q is None else q['bid'], 'ask': None if q is None else q['ask'],
                        'x_bid': None if ex is None else ex['bid'], 'x_ask': None if ex is None else ex['ask'],
                        'x_bid_size': None if ex is None else ex['bid_size'], 'x_ask_size': None if ex is None else ex['ask_size'],
                        'x_ts': None if ex is None else ex['ts_ms'] / 1000, 'has_book': ft is not None,
                        'depth5_shares': None if ft is None else float(pl.Series([ft['log_depth5']]).exp()[0])}
                   | dataset.second_side(by_key, done, r))
    return pl.DataFrame(out, infer_schema_length=None)


def verify_against_journal(frame: pl.DataFrame, journal_rows: list) -> None:
    """The quotes rebuilt from the cache must be the ones the campaign journaled, market by market. Any difference stops."""
    theirs = {r['cid']: r for r in journal_rows}
    mine = {r['cid']: r for r in frame.iter_rows(named=True)} if frame.height else {}
    if set(theirs) != set(mine):
        raise Unreadable(f'{len(set(theirs) ^ set(mine))} markets differ between the campaign journal and its cached windows')
    for cid, r in theirs.items():
        for k in QUOTE_FIELDS:
            a, b = r.get(k), mine[cid].get(k)
            if (a is None) != (b is None) or (a is not None and abs(a - b) > 1e-9):
                raise Unreadable(f'{k} of {cid[:12]} is {b} from the cache and {a} in the campaign journal')
