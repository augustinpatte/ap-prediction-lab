"""The Vike tape adapter (synthetic rows only). A doubt must remove quotes, never invent them."""
import json
from datetime import datetime

import httpx
import pytest

from appl.ingestion.http import ReadOnlyClient
from appl.prospective import vike_tape as T

CID = '0x' + 'a' * 64
MAP = {'1': CID}


def row(kind, local_ts, **kw):
    base = {'token_id': '1', 'event_type': kind, 'local_ts': str(local_ts), 'ts': str(local_ts - 5), 'seq': str(kw.pop('seq', 0)),
            'side': 'none', 'price': '0', 'size': '0', 'best_bid': '0', 'best_ask': '0', 'bids': '', 'asks': '', 'status': ''}
    return base | kw


def snapshot(at, bid=0.40, ask=0.42):
    return row('book', at, bids=json.dumps([[bid, 100]]), asks=json.dumps([[ask, 50]]))


def change(at, side, price, size, best_bid, best_ask):
    return row('price_change', at, side=side, price=str(price), size=str(size), best_bid=str(best_bid), best_ask=str(best_ask))


def test_rows_only_after_a_snapshot_and_only_when_the_top_changes():
    rows, notes = T.l1_rows([change(900, 'buy', 0.4, 1, 0.4, 0.42), snapshot(1000), change(1100, 'buy', 0.10, 7, 0.40, 0.42),
                             change(1200, 'buy', 0.41, 9, 0.41, 0.42)], MAP)
    assert [(r['local_ts'], r['bid'], r['bid_size']) for r in rows] == [(1000, 0.40, 100.0), (1200, 0.41, 9.0)]
    assert notes['change_without_snapshot'] == 1 and rows[0]['ts'] == 995 and rows[0]['condition_id'] == CID


def test_a_disagreement_with_the_provider_best_drops_the_state():
    events = [snapshot(1000), change(1100, 'buy', 0.10, 7, 0.55, 0.60), change(1200, 'buy', 0.11, 7, 0.40, 0.42)]
    rows, notes = T.l1_rows(events, MAP)
    assert [r['bid'] for r in rows] == [0.40, 0.0] and notes['book_disagrees_with_provider_best'] == 1 and notes['change_without_snapshot'] == 1
    table, _ = T.quote_table(events, MAP, 500, 4000, 'x' * 64)
    # regression: the quote from before the disagreement must not stay in force
    assert table.book('1', table.state_index('1', 1500), CID, 2.0)[0] is None


def test_quote_table_never_carries_a_quote_across_a_gap_or_past_the_window():
    events = [snapshot(1000), row('status', 2000, status='gap_start'), row('status', 2100, status='live_resume'), snapshot(3000, 0.30, 0.33)]
    table, _ = T.quote_table(events, MAP, 500, 4000, 'x' * 64)
    assert table.first_valid_index('1', 1500, 2900) is None
    state = table.state_index('1', 2500)
    assert table.rows['1']['ask_size'][state] == 0.0                     # the state in force inside the gap is invalid
    assert table.rows['1']['bid'][table.state_index('1', 3500)] == 0.30
    assert table.state_index('1', 4000) is None                          # past the fetched window: unknown, not unchanged


def test_one_sided_book_replaces_the_old_two_sided_quote():
    table, notes = T.quote_table([snapshot(1000), change(1100, 'sell', 0.42, 0, 0.40, 1.0)], MAP, 500, 4000, 'x' * 64)
    assert notes['one_sided'] == 1
    i = table.state_index('1', 1500)
    assert table.rows['1']['local_ts'][i] == 1100 and table.book('1', i, CID, 2.0)[0] is None


def test_first_valid_row_is_the_first_one_received_in_the_window():
    table, _ = T.quote_table([snapshot(1000), change(5000, 'sell', 0.41, 3, 0.40, 0.41)], MAP, 500, 9000, 'x' * 64)
    assert table.first_valid_index('1', 2000, 8000) == 1                  # never the last known book from before the window


def _utc_ms(day):
    return int(datetime.fromisoformat(day + 'T12:00:00+00:00').timestamp() * 1000)


@pytest.mark.parametrize('day', ['2026-10-01', '2026-11-08', '2026-11-15'])
def test_protected_holdout_rows_never_become_engine_quotes(day):
    # regression: the pilot read rows dated 8 November and nothing stopped the adapter handing them to the engine
    at = _utc_ms(day)
    with pytest.raises(PermissionError):
        T.quote_table([snapshot(at)], MAP, at - 1000, at + 1000, 'x' * 64)


def test_a_protected_row_inside_an_admissible_window_is_refused():
    lo = _utc_ms('2026-11-16')
    with pytest.raises(PermissionError):
        T.quote_table([snapshot(_utc_ms('2026-11-15'))], MAP, lo, lo + 1000, 'x' * 64)


def _client(monkeypatch, tmp_path, pages):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('VIKE_API_KEY', 'k')
    seen = []
    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json=pages[len(seen) - 1])
    return ReadOnlyClient(1000, transport=httpx.MockTransport(handler), max_retries=0), seen


def test_fetch_follows_the_cursor_and_refuses_a_partial_window(monkeypatch, tmp_path):
    more = {'events': [1], 'has_more': True, 'next_cursor': 'c1'}
    client, seen = _client(monkeypatch, tmp_path, [more, {'events': [2], 'has_more': False, 'next_cursor': None}])
    checks = []
    assert T.fetch_window(client, ['1', '2'], 0, 1000, before_request=lambda: checks.append(1)) == [1, 2]
    assert seen[1].params['cursor'] == 'c1' and len(checks) == 2
    client, _ = _client(monkeypatch, tmp_path, [more])
    with pytest.raises(T.IncompleteTape):
        T.fetch_window(client, ['1'], 0, 1000, max_pages=1)


@pytest.mark.parametrize('tokens,window', [([], 10), ([str(i) for i in range(101)], 10), (['1'], 0), (['1'], T.MAX_WINDOW_MS + 1)])
def test_fetch_limits_are_checked_before_any_request(monkeypatch, tmp_path, tokens, window):
    client, seen = _client(monkeypatch, tmp_path, [])
    with pytest.raises(ValueError):
        T.fetch_window(client, tokens, 0, window)
    assert not seen
