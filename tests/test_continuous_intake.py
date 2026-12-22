"""CONTINUOUS-2: regression tests of the defects found in the scanner review, and of the provider interface. Offline."""
from __future__ import annotations

from dataclasses import replace

import pytest
import yaml

from appl.continuous import ROOT, budget, eligibility, intake, settlement
from appl.continuous.engine import Engine
from appl.continuous.interface import Capabilities
from appl.continuous.journal import Corrupted, Journal
from appl.continuous.providers import synthetic as S
from appl.continuous.providers import vike
from appl.multi_strategy.holdout_identity import ProtectedRegistry
from appl.multi_strategy.quota import QuotaState
from test_continuous_scanner import LIMITS, MS, T0, WINDOW_OPEN, Always, certain, market, quote, rows

DUE = WINDOW_OPEN + 101 + 600_000            # about ten minutes after the decision of `quote`


def one(tmp_path, **cfg):
    info = market()
    e = certain(tmp_path, [info], **({'latencies_s': (600,), 'designs': ('continuous',)} | cfg))
    return info, e


def snaps(info, t_ms, bid=0.40, ask=0.42):
    return [S.snapshot(info.tokens[0], t_ms, bid, ask), S.snapshot(info.tokens[1], t_ms, round(1 - ask, 4), round(1 - bid, 4))]


def signalled(tmp_path):
    info, e = one(tmp_path)
    quote(e, info, WINDOW_OPEN, 0.40, 0.42)
    order = e.due_orders(WINDOW_OPEN + 700_000)[0]
    return info, e, order


def test_category_is_assigned_with_the_training_rule():
    registered = yaml.safe_load((ROOT / 'config/preregistration_v2.yaml').read_text())
    rule = next(v['category_rule'] for v in registered.values() if isinstance(v, dict) and 'category_rule' in v)
    assert [list(x) for x in eligibility.TRAINING_RULE] == [x for x in rule if x[0] not in ('sports', '*')]
    of = lambda name, *tags: eligibility.category_of(market(category=name, tags=tags))
    assert of('elections', 'elections', 'politics') == ('politics', None)
    assert of('elections') == ('politics', None)
    assert of('geopolitics', 'geopolitics', 'politics') == ('politics', None)        # first match, as in training
    assert of('science', 'ai') == ('tech', None)
    assert of('pop-culture', 'movies') == ('pop-culture', None)
    assert of('crypto', 'esports') == (None, 'sports_or_esports')
    assert of('science') == ('other', None)


def test_nothing_is_carried_over_an_unread_interval(tmp_path):
    info, e = one(tmp_path)
    tokens = list(info.tokens)
    e.ingest(tokens, T0 * MS, T0 * MS + 100_000, snaps(info, T0 * MS + 90_000), True, T0 * MS + 100_500)
    assert e.books[tokens[0]].depth()
    e.ingest(tokens, T0 * MS + 200_000, T0 * MS + 300_000, [], True, T0 * MS + 300_500)
    assert e.books[tokens[0]].depth() is None and e.books[tokens[0]].top is None


def test_a_truncated_window_leaves_no_book_and_an_older_one_is_refused(tmp_path):
    info, e = one(tmp_path)
    tokens = list(info.tokens)
    e.ingest(tokens, T0 * MS, T0 * MS + 100_000, snaps(info, T0 * MS + 90_000), False, T0 * MS + 100_500)
    assert e.books[tokens[0]].top is None
    e.ingest(tokens, T0 * MS + 50_000, T0 * MS + 200_000, [], True, T0 * MS + 200_500)
    with pytest.raises(ValueError, match='older window'):
        e.ingest(tokens, T0 * MS, T0 * MS + 150_000, [], True, T0 * MS + 200_600)


def test_a_reading_that_starts_after_the_due_time_does_not_fill(tmp_path):
    info, e, order = signalled(tmp_path)
    late = order['due_ms'] + 20_000
    e.ingest(list(info.tokens), order['due_ms'] + 5_000, late + 1_000, snaps(info, late), True, late + 2_000)
    assert not rows(e, 'order_result') and e.due_orders(late + 40_000)


def test_the_execution_window_fills_with_its_first_book(tmp_path):
    info, e, order = signalled(tmp_path)
    token, due = order['token'], order['due_ms']
    events = [S.snapshot(token, due - 30_000, 0.38, 0.39), S.snapshot(token, due + 2_000, 0.40, 0.41),
              S.snapshot(token, due + 9_000, 0.40, 0.45)]
    now = due + 70_000
    e.fill_from_window(token, order['from_ms'], order['to_ms'], events, False, now)
    assert not rows(e, 'order_result')                                  # an incomplete answer decides nothing
    e.fill_from_window(token, order['from_ms'], order['to_ms'], events, True, now + 1)
    got = rows(e, 'order_result')
    assert [(r['status'], r['price'], r['book_ms']) for r in got] == [('fillable', 0.41, due + 2_000)]
    assert not e.due_orders(now + 2)


@pytest.mark.parametrize('how', ['disconnect', 'gap', 'restart'])
def test_after_a_hole_in_the_reading_a_later_book_is_not_the_first(tmp_path, how):
    info, e, order = signalled(tmp_path)
    due = order['due_ms']
    if how == 'disconnect':
        e.disconnect(due - 1_000)
    elif how == 'gap':
        e.on_event(replace(S.snapshot(order['token'], due - 1_000, 0.4, 0.42), kind='status', status='gap_start', bids=(), asks=()))
    else:
        e.journal.close()
        e = Engine(Journal(tmp_path / 'journal.jsonl'), ProtectedRegistry(), e.config, model_set=Always())
    for x in snaps(info, due + 20_000):
        e.on_event(x)
    assert not rows(e, 'order_result')


def test_an_unbroken_stream_still_fills(tmp_path):
    info, e, order = signalled(tmp_path)
    for x in snaps(info, order['due_ms'] + 2_000):
        e.on_event(x)
    assert rows(e, 'order_result')[0]['status'] == 'fillable'


def test_a_moved_end_date_moves_the_windows_and_survives_a_restart(tmp_path):
    info, e = one(tmp_path)
    moved = replace(info, end_ts=info.end_ts + 5 * 86_400)
    e.discover([moved], T0 * MS + 1_000)
    assert e.markets[info.cid]['end_ts'] == moved.end_ts and rows(e, 'rescheduled')
    e.journal.close()
    again = Engine(Journal(tmp_path / 'journal.jsonl'), ProtectedRegistry(), e.config, model_set=Always())
    assert again.markets[info.cid]['end_ts'] == moved.end_ts


def test_only_one_process_may_write_a_journal(tmp_path):
    first = Journal(tmp_path / 'j.jsonl')
    with pytest.raises(Corrupted, match='another process'):
        Journal(tmp_path / 'j.jsonl')
    first.close()
    Journal(tmp_path / 'j.jsonl').close()


def adapter(tmp_path, transport, **kw):
    return vike.VikeRest(budget.Budget(tmp_path, LIMITS | {'download_bytes_per_day': 10**9}), (), transport=transport, **kw)


def test_rows_are_received_when_they_arrive_not_when_asked(tmp_path):
    row = {'event_type': 'book', 'token_id': '1', 'local_ts': 5_000, 'seq': 1, 'bids': '[[0.4,1]]', 'asks': '[[0.5,1]]'}
    a = adapter(tmp_path, lambda p, q: (200, {'events': [row], 'has_more': False}, 10), clock=lambda: 9_999)
    events, _ = a.fetch(['1'], 1_000, 9_000, 9_000)
    assert events[0].recv_ms == 9_999


def test_a_listing_read_over_several_pages_is_never_called_complete(tmp_path):
    def transport(path, params):
        if path.endswith('/markets'):
            n = 100 if params['offset'] == '0' else 3
            base = 0 if params['offset'] == '0' else 99
            return 200, [{'condition_id': f'{base + i:03d}', 'token_ids': ['1', '2'], 'slug': 's', 'end_date': 10**12}
                         for i in range(n)], 10
        return 200, [{'category': 'politics'}], 10
    b = budget.Budget(tmp_path, {k: 10**9 for k in LIMITS})
    found, complete = vike.VikeRest(b, (), transport=transport).discover(1_000)
    assert len(found) == 102 and complete is False


@pytest.mark.parametrize('error,status', [('GET x failed after 1 attempts: HTTP 429', 429), ('timeout', 599)])
def test_live_transport_reports_a_429_so_that_it_latches(tmp_path, monkeypatch, error, status):
    class Client:
        bytes_downloaded, last_quota, max_retries = 7, {}, 4

        def get_json(self, url, params):
            raise RuntimeError(error)

    import contextlib
    monkeypatch.setattr(vike, 'accounted_client', lambda *a: contextlib.nullcontext(Client()))
    quota = tmp_path / 'q.json'
    QuotaState(quota).observe({'x-vike-quota-remaining': '399', 'x-vike-quota-reset': '2099-01-01'}, 'test')
    assert vike.live_transport(None, (quota, 325))('/v1/polymarket/events', {})[0] == status


def test_the_replay_quota_is_not_touched(tmp_path, monkeypatch):
    quota = tmp_path / 'q.json'
    monkeypatch.setattr(vike, 'accounted_client', lambda *a: pytest.fail('a request was made'))
    with pytest.raises(budget.Stop, match='never been observed'):
        vike.live_transport(None, (quota, 325))('/x', None)
    QuotaState(quota).observe({'x-vike-quota-remaining': '325', 'x-vike-quota-reset': '2099-01-01'}, 'test')
    with pytest.raises(budget.Stop, match='daily replay'):
        vike.live_transport(None, (quota, 325))('/x', None)


class Held:
    def __init__(self, wanted):
        self.wanted = wanted

    def open_cids(self):
        return self.wanted


def test_settlement_cap_counts_attempts_and_rotates(monkeypatch):
    monkeypatch.setattr(settlement, 'PER_RUN', 3)
    monkeypatch.setattr(settlement.settlement_v2, 'identity', lambda cid, tokens: False)
    asked = []
    wanted = {f'c{i}': (('1', '2'), 100) for i in range(10)} | {f'open{i}': (('1', '2'), 10**9) for i in range(10)}
    for day in range(1, 8):
        settlement.settle(Held(wanted), session=object(), hint=lambda c: asked.append(c), now_s=day * 86_400)
    assert len(asked) == 21 and len(set(asked)) > 3 and not any(c.startswith('open') for c in asked)


class Fake:
    def __init__(self, infos):
        self.infos, self.calls = infos, []

    def capabilities(self):
        return Capabilities('fake', full_book_stream=False, book_polling=True, max_tokens_per_request=100)

    def fetch(self, tokens, from_ms, to_ms, now_ms):
        self.calls.append((len(tokens), from_ms, to_ms))
        return [x for i in self.infos for x in snaps(i, to_ms - 1_000) if x.token in tokens], True


def test_one_poll_pass_reads_due_windows_first_and_stays_inside_its_budget(tmp_path):
    info, e = one(tmp_path)
    provider, polled, now = Fake([info]), {}, [WINDOW_OPEN + 2_000]
    got = intake.poll_once(e, provider, polled, lambda: now[0], sweep_s=600, max_requests=5)
    assert got['markets_polled'] == 1 and got['requests'] == 1 and rows(e, 'signal')
    now[0] = e.due_orders(WINDOW_OPEN + 10**7)[0]['to_ms'] + 5_000
    provider.calls.clear()
    got = intake.poll_once(e, provider, polled, lambda: now[0], sweep_s=600, max_requests=1)
    assert got['execution_windows'] == 1 and got['requests'] == 1 and got['markets_not_polled'] == 1
    assert provider.calls[0][0] == 1 and rows(e, 'order_result')


def test_a_stream_is_consumed_with_its_disconnections(tmp_path):
    info, e = one(tmp_path)
    intake.consume(e, snaps(info, WINDOW_OPEN) + [intake.Heartbeat(WINDOW_OPEN + 500), intake.Disconnected(WINDOW_OPEN + 1_000)])
    assert rows(e, 'signal') and rows(e, 'disconnect') and e.books[info.tokens[0]].top is None
