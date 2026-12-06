"""The only network adapter of the prospective collector: read-only GETs through appl.ingestion.http.ReadOnlyClient.

Constructed only by the CLI, only after gate.require_open succeeded. Endpoints used (all already on the allowlist, GET only):
  https://clob.polymarket.com/book?token_id=...        order book of one token
  https://clob.polymarket.com/time                     server clock (clock validation)
  https://gamma-api.polymarket.com/events/keyset       event listing with embedded markets and tags (ASSUMPTION: shape as used by
                                                       appl.em1_paper.public.discover_keyset; verified only by the first real run)
"""
from __future__ import annotations

from appl.ingestion.http import AccessRefused
from appl.prospective.collector import Fetched, StopCollector, TransientFetchError


class RestFetcher:
    def __init__(self, client, clock, settings):
        self.client, self.clock, self.s = client, clock, settings
        self._mark = (0, 0)

    def take_usage(self):
        """(requests, decoded bytes) since the last call; used to account metadata listings."""
        now = (self.client.requests_made, self.client.bytes_downloaded)
        out = (now[0] - self._mark[0], now[1] - self._mark[1])
        self._mark = now
        return out

    def _get(self, url, params=None):
        try:
            return self.client.get_json(url, params)
        except AccessRefused:
            raise
        except RuntimeError as exc:
            if 'budget' in str(exc) or 'body limit' in str(exc):
                raise StopCollector(str(exc)) from exc
            raise TransientFetchError(str(exc)) from exc

    def fetch_book(self, token) -> Fetched:
        before = self.client.bytes_downloaded
        ws, ms = self.clock.now(), self.clock.mono()
        raw = self._get('https://clob.polymarket.com/book', {'token_id': token})
        we, me = self.clock.now(), self.clock.mono()
        return Fetched(raw, ws, we, ms, me, self.client.bytes_downloaded - before)

    def server_time(self) -> float:
        value = self._get('https://clob.polymarket.com/time')
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TransientFetchError('unexpected /time response')
        return float(value)

    def list_events(self) -> list:
        d = self.s['discovery']
        tags = sorted({t for ts in self.s['universe']['tag_map'].values() for t in ts})      # excluded tags are never requested
        events, seen = [], set()
        for tag in tags:
            cursor = None
            for _ in range(d['max_pages_per_tag']):
                params = {'closed': 'false', 'limit': d['events_per_page'], 'tag_slug': tag}
                if cursor:
                    params['after_cursor'] = cursor
                page = self._get('https://gamma-api.polymarket.com/events/keyset', params)
                if not isinstance(page, dict) or not isinstance(page.get('events'), list):
                    raise TransientFetchError('unexpected events/keyset response')
                for e in page['events']:
                    if isinstance(e, dict) and str(e.get('id')) not in seen:
                        seen.add(str(e.get('id')))
                        events.append(e)
                cursor = page.get('next_cursor')
                if not cursor:
                    break
        return events
