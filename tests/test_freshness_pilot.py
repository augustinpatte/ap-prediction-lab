"""FRESHNESS-PILOT-2: offline tests of the request door, the sample rule and the measurements. No request is made."""
from __future__ import annotations

import json
from datetime import datetime

import pytest

from appl.continuous import freshness as F
from appl.multi_strategy.holdout_identity import ProtectedRegistry
from appl.vike_research.client import ProtectedWindow

NOW = datetime(2027, 1, 10, 20, 0).timestamp()        # 20:00 local, outside the replay time
RESET = NOW + 4 * 3600


def door(tmp_path, remaining=265, done=True, status=200, headers_remaining=None, **kw):
    state = tmp_path / 'quota.json'
    if remaining is not None:
        state.write_text(json.dumps({'observations': [], 'last': {'remaining': remaining, 'reset_epoch': RESET}}))
    sent = []

    def transport(path, params):
        sent.append(path)
        left = headers_remaining if headers_remaining is not None else 200
        return status, [] if status == 200 else None, 10, {'x-vike-quota-remaining': str(left), 'x-vike-quota-limit': '400'}, 1, 2

    d = F.Door(None, state, tmp_path / 'out', replay_done_today=lambda: done, transport=transport, clock=lambda: NOW,
               sleep=lambda s: None, **kw)
    return d, sent


def test_floor_keeps_the_replay_allocation(tmp_path):
    d, sent = door(tmp_path, remaining=160)
    d.get('a', '/v1/polymarket/markets')
    assert sent
    (tmp_path / 'b').mkdir()
    d2, sent2 = door(tmp_path / 'b', remaining=159)
    with pytest.raises(F.Stop, match='kept for the replay'):
        d2.get('a', '/v1/polymarket/markets')
    assert not sent2


def test_before_the_replay_ran_the_whole_cap_is_kept(tmp_path):
    d, sent = door(tmp_path, remaining=325, done=False)
    with pytest.raises(F.Stop):
        d.get('a', '/v1/polymarket/markets')
    assert not sent


def test_each_answer_updates_the_shared_quota_and_the_next_request_reads_it(tmp_path):
    d, sent = door(tmp_path, remaining=300, headers_remaining=150)
    d.get('a', '/v1/polymarket/markets')
    with pytest.raises(F.Stop):
        d.get('b', '/v1/polymarket/markets')
    assert len(sent) == 1
    assert json.loads((tmp_path / 'quota.json').read_text())['last']['remaining'] == 150


def test_unknown_quota_and_campaign_latch_send_nothing(tmp_path):
    d, sent = door(tmp_path, remaining=None)
    with pytest.raises(F.Stop, match='cannot be verified'):
        d.get('a', '/v1/polymarket/markets')
    latch = tmp_path / 'campaign_refused.json'
    latch.write_text('{}')
    d2, sent2 = door(tmp_path, campaign_latch=latch)
    with pytest.raises(F.Stop, match='campaign'):
        d2.get('a', '/v1/polymarket/markets')
    assert not sent and not sent2


def test_cap_holds_across_runs(tmp_path):
    d, sent = door(tmp_path, remaining=400, headers_remaining=400)
    for i in range(F.CAP):
        d.get(str(i), '/v1/polymarket/markets')
    again, sent_again = door(tmp_path, remaining=400)
    with pytest.raises(F.Stop, match='cap'):
        again.get('x', '/v1/polymarket/markets')
    assert len(sent) == F.CAP and not sent_again


def test_a_refusal_latches_without_retry(tmp_path):
    d, sent = door(tmp_path, status=429)
    with pytest.raises(F.Stop):
        d.get('a', '/v1/polymarket/markets')
    with pytest.raises(F.Stop, match='refusal'):
        d.get('b', '/v1/polymarket/markets')
    assert len(sent) == 1


def test_the_sealed_period_is_never_asked_for(tmp_path):
    d, sent = door(tmp_path)
    inside = int(datetime(2026, 10, 20).timestamp() * 1000)
    with pytest.raises(ProtectedWindow):
        d.get('a', '/v1/polymarket/events', {'from_ms': inside, 'to_ms': inside + 1000})
    with pytest.raises(ProtectedWindow):
        d.get('b', '/v1/polymarket/orderbook', {'ts': inside, 'token_id': '1'})
    assert not sent


def listing(i, hours, slug=None):
    return {'condition_id': f'0x{i:064x}', 'slug': slug or f'question-number-{i}-here', 'token_ids': [f'{i}1', f'{i}2'],
            'end_date': int((NOW + hours * 3600) * 1000)}


def test_sample_is_deterministic_spread_over_time_and_screened():
    rows = [listing(i, h) for i, h in enumerate([2, 3, 4, 5, 50, 51, 52, 300, 301, 2000, 2001], 1)]
    rows += [listing(90, 5, 'nba-lal-bos-2027-01-11'), listing(91, -5), listing(92, 5, 'will-x-vs-y-happen')]
    got, refused = F.select({'fed': rows}, ProtectedRegistry(), NOW)
    again, _ = F.select({'fed': list(reversed(rows))}, ProtectedRegistry(), NOW)
    assert [m['cid'] for m in got] == [m['cid'] for m in again] and len(got) == F.PER_TOPIC
    assert refused == {'sport_slug': 2, 'ended_or_no_end': 1}
    assert {F.time_bin(m['end_s'] - NOW) for m in got} == {'<=24h', '1-7d', '7-30d', '>30d'}
    assert sum(m['checked'] for m in got) == F.CHECKED_PER_TOPIC


def test_protected_identity_is_screened():
    row = listing(1, 5)
    assert F.screen(row, ProtectedRegistry(conditions={row['condition_id']}), NOW) == 'protected'


def test_sport_found_in_metadata_leaves_the_sample():
    assert F.apply_category({}, [{'category': 'Sports', 'tags': []}]) is False
    assert F.apply_category({}, [{'category': 'politics', 'tags': ['Esports']}]) is False
    m = {}
    assert F.apply_category(m, [{'category': 'politics', 'tags': []}]) and m['category'] == 'politics'


def row(token, kind, at, seq=1, **extra):
    base = {'token_id': token, 'event_type': kind, 'local_ts': at, 'ts': at - 12, 'seq': seq, 'side': 'none', 'price': 0.0,
            'size': 0.0, 'status': '', 'bids': '', 'asks': '', 'best_bid': 0.0, 'best_ask': 0.0}
    return base | extra


def book(token, at, seq=1):
    return row(token, 'book', at, seq, bids='[[0.4,100]]', asks='[[0.42,7]]')


def test_token_reading_ages_depth_and_gap():
    now = 1_000_000_000_000
    got = F.token_reading([book('a', now - 40_000), row('a', 'price_change', now - 8_000, 2, side='buy', price=0.4, size=50,
                                                         best_bid=0.4, best_ask=0.42)], now)
    assert (got['quote_age_s'], got['book_age_s'], got['ask_size'], got['bid_size'], got['seq_jumps']) == (8, 40, 7, 50, 0)
    gap = F.token_reading([book('a', now - 40_000), row('a', 'status', now - 5_000, 0, status='gap_start')], now)
    assert gap['quote_age_s'] is None and gap['statuses'] == {'gap_start': 1}
    assert F.token_reading([], now)['quote_age_s'] is None


def test_late_rows_are_found_and_counted_once():
    a, b = book('a', 5_000), book('a', 6_000, 2)
    got = F.late_rows([a], [a, b], 0, 10_000, first_recv_ms=10_500)
    assert (got['late_rows'], got['vanished_rows'], got['max_late_delay_exceeds_s']) == (1, 0, 4.5)
    assert F.late_rows([a, b], [a, b], 0, 10_000, 10_500)['late_rows'] == 0


def test_coverage_counts_silent_tokens_and_needs_both_books():
    now = 1_000_000_000_000
    market = {'topic': 'fed', 'category': 'economy', 'bin': '<=24h', 'tokens': ['tokenAAA', 'tokenBBB']}
    first = {'body': {'events': [book('tokenAAA', now - 5_000)]}, 'recv_ms': now, 'send_ms': now - 500, 'bytes': 1,
             'params': {'to_ms': str(now)}}
    r = F.measure_round([market], first, None, True)
    got = F.summarise([market], [r])
    assert got['overall']['tokens_within_10s'] == 0.5 and got['overall']['both_books_within_60s'] == 0.0
    assert got['silent_token_observations'] == {'n': 1, 'with_a_status_row': 0}
    assert r['delay_upper_bound_s'] == 5 and r['venue_to_recorder_ms']['p50'] == 12
    assert 'tokenAAA' not in json.dumps(got) and '"cid"' not in json.dumps(got)
