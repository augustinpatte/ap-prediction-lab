"""CONTINUOUS-5 regression tests. No network: a fake server answers the link request and the byte ranges."""
import json
import re
from collections import Counter
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from appl.files_pilot import acquire, analyze, crossroute, remote, replay, report, targets
from appl.files_pilot.book import Book, agrees, walk
from appl.files_pilot.budget import OverBudget, check, totals
from appl.files_pilot.replay import L1Replay, TokenReplay

ROOT = Path(__file__).resolve().parents[1]


# -- the book --------------------------------------------------------------------------------------------------------------
def ladder(*levels):
    return json.dumps([list(x) for x in levels])


def test_snapshot_change_remove_and_top():
    b = Book()
    b.snapshot(ladder((0.40, 10), (0.41, 5)), ladder((0.45, 7), (0.44, 3)))
    assert b.top() == (4100, 4400, 5, 3)
    b.change('sell', 0.44, 0, 0.41, 0.45)
    assert b.top() == (4100, 4500, 5, 7)
    b.change('buy', 0.42, 2, 0.42, 0.45)
    assert b.top() == (4200, 4500, 2, 7)


def test_levels_beyond_the_stated_best_are_pruned():
    """Found on the sample: removals are sometimes missing from the stream, which left crossed books."""
    b = Book()
    b.snapshot(ladder((0.40, 10)), ladder((0.46, 1), (0.48, 1)))
    b.change('buy', 0.46, 160, 0.46, 0.48)                       # the ask at 0.46 is gone, no removal row ever came
    assert b.top()[:2] == (4600, 4800) and b.pruned == 1
    assert agrees(b.top(), 0.46, 0.48)


def test_no_pruning_without_a_stated_best():
    b = Book()
    b.snapshot(ladder((0.40, 10)), ladder((0.46, 1)))
    b.change('buy', 0.41, 1, 0.0, 0.0)
    assert b.top()[:2] == (4100, 4600)


def test_walk_needs_the_depth():
    asks = [(5000, 10.0), (6000, 100.0)]
    shares, price = walk(asks, 11.0)
    assert shares == pytest.approx(20.0) and price == pytest.approx(0.55)
    assert walk(asks, 1000.0) is None


# -- the replay ------------------------------------------------------------------------------------------------------------
H = 3_600_000
ROW = dict(ts=0, lts=0, seq=0, kind='price_change', side='buy', price=0.0, size=0.0, best_bid=0.0, best_ask=0.0, bids='', asks='',
           status='', synthetic=0)


def row(**kw):
    r = ROW | kw
    if not r['ts']:
        r['ts'] = r['lts']
    return [r[k] for k in ROW]


def book_row(lts, seq, bid=0.4, ask=0.5, synthetic=0, **kw):
    return row(lts=lts, seq=seq, kind='book', side='none', bids=ladder((bid, 10)), asks=ladder((ask, 10)), best_bid=bid,
               best_ask=ask, synthetic=synthetic, **kw)


def change(lts, seq, price, size, bid, ask, side='buy'):
    return row(lts=lts, seq=seq, side=side, price=price, size=size, best_bid=bid, best_ask=ask)


def replayed(rows, grid=(H, 2 * H)):
    n = Counter()
    r = TokenReplay(list(grid), (0, 24 * H), n)
    for x in rows:
        r.feed(*x)
    r.finish()
    return r, n


def test_fill_is_the_first_book_at_or_after_decision_plus_latency_never_the_last_known():
    r, _ = replayed([book_row(1000, 1), change(H + 700_000, 2, 0.41, 5, 0.41, 0.5)])
    assert r.states[0][0][:2] == (4000, 5000)                    # state at the decision
    assert r.fills[0][0] == H + 700_000                          # not the book of t=1000, although it was still in force
    assert r.fills[1] is None                                    # nothing after the second decision + latency: no fill


def test_a_gap_makes_the_book_unknown_until_the_next_snapshot():
    r, n = replayed([book_row(1000, 1), row(lts=2000, kind='status', status='gap_start'),
                     change(3000, 2, 0.41, 5, 0.41, 0.5), book_row(H + 5, 3)])
    assert r.states[0] is None and r.states[1] is not None
    assert n['status_gap_start'] == 1 and n['change_while_unknown'] == 1


@pytest.mark.parametrize('seq,why', [(9, 'seq_jump'), (1, 'seq_fall')])
def test_a_jump_or_restart_of_the_recorder_counter_loses_the_book(seq, why):
    r, n = replayed([book_row(1000, 5), change(2000, seq, 0.41, 5, 0.41, 0.5)])
    assert n[why] == 1 and r.states[0] is None


def test_same_frame_counter_and_uncounted_trade_rows_keep_the_book():
    r, n = replayed([book_row(1000, 1), row(lts=1500, kind='trade', seq=0, price=0.5, size=1),
                     change(2000, 2, 0.41, 5, 0.41, 0.5), change(2000, 2, 0.39, 5, 0.41, 0.5)])
    assert r.states[0][0][0] == 4100 and not n['seq_jump'] and not n['seq_fall']


def test_venue_snapshot_is_compared_with_the_updates_of_the_same_instant():
    r, n = replayed([book_row(1000, 1), book_row(2000, 2, bid=0.42), change(2000, 3, 0.42, 10, 0.42, 0.5)])
    assert n['snap_compared'] == 1 and n['snap_price_equal'] == 1 and n['snap_size_exact'] == 1


def test_recorder_made_snapshots_are_not_used_as_ground_truth():
    _, n = replayed([book_row(1000, 1), book_row(2000, 2, synthetic=1)])
    assert n['snap_compared'] == 0 and n['book_synthetic_1'] == 1


def test_l1_replay_keeps_the_last_quote_at_each_instant():
    r = L1Replay([H, 2 * H])
    r.feed(10, 0.4, 0.5, 3, 4)
    r.feed(H + 1, 0.41, 0.5, 3, 0)
    r.finish()
    assert r.states[0][0] == (4000, 5000, 3, 4) and r.states[1][0] == (4100, None, 3, None)


# -- selective reading -----------------------------------------------------------------------------------------------------
def sample_parquet(path, tokens=40, rows=50):
    ids = [f'{i:04d}' for i in range(tokens) for _ in range(rows)]
    table = pa.table({'token_id': ids, 'local_ts': list(range(len(ids))), 'filler': ['x' * 200] * len(ids)})
    pq.write_table(table, path, row_group_size=rows * 4, compression='none', use_dictionary=False)
    return table


def local_fetch(store, path):
    raw = path.read_bytes()
    return lambda a, b: store.path_for(a, b).write_bytes(raw[a:b])


def test_only_the_needed_row_groups_and_columns_are_readable(tmp_path):
    path = tmp_path / 'f.parquet'
    table = sample_parquet(path, tokens=4000, rows=10)
    store = remote.ChunkStore(tmp_path / 'chunks', path.stat().st_size)
    get = local_fetch(store, path)
    remote.footer_ranges(store, get)
    md = remote.parquet(store).metadata
    markets = [{'condition_id': 'a', 'tokens': ['0000', '0001']}, {'condition_id': 'b', 'tokens': ['3000', '3999']}]
    chosen = remote.select(md, markets, [0, 1], ['token_id', 'local_ts'], budget=10**9)
    one = remote.select(md, markets, [0, 1], ['token_id', 'local_ts'], budget=2000)
    assert chosen['taken'] == [0, 1] and one['taken'] == [0] and chosen['bytes'] < path.stat().st_size / 3
    for a, b in store.missing(remote.merge([r for g in chosen['groups'] for r in remote.column_ranges(md, g, ['token_id', 'local_ts'])], gap=0)):
        get(a, b)
    got = remote.parquet(store).read_row_group(chosen['groups'][0], columns=['token_id', 'local_ts'])
    assert got.equals(table.slice(0, 40).select(['token_id', 'local_ts']))
    with pytest.raises(Exception, match='never fetched'):
        remote.parquet(store).read_row_group(100, columns=['filler'])


def test_unfetched_bytes_raise_and_are_never_zeros(tmp_path):
    store = remote.ChunkStore(tmp_path / 'c', 100)
    store.path_for(10, 20).write_bytes(b'x' * 10)
    store.path_for(20, 30).write_bytes(b'y' * 10)
    assert store.read(15, 10) == b'x' * 5 + b'y' * 5
    assert store.missing([(0, 40)]) == [(0, 10), (30, 40)]
    with pytest.raises(remote.Unfetched):
        store.read(25, 10)


def test_a_wrong_file_size_is_noticed(tmp_path):
    path = tmp_path / 'f.parquet'
    sample_parquet(path)
    store = remote.ChunkStore(tmp_path / 'chunks', path.stat().st_size - 3)
    with pytest.raises(ValueError, match='Parquet'):
        remote.footer_ranges(store, local_fetch(store, path))


# -- the budget ------------------------------------------------------------------------------------------------------------
LIMITS = {'session': 100, 'today': 200, 'cumulative': 300, 'active_storage': 400, 'min_free_disk': 1000}
USED = {'session': 0, 'today': 0, 'cumulative': 0}


@pytest.mark.parametrize('name,used,storage,free', [
    ('session', USED | {'session': 95}, 0, 10_000), ('today', USED | {'today': 195}, 0, 10_000),
    ('cumulative', USED | {'cumulative': 295}, 0, 10_000), ('active_storage', USED, 395, 10_000), ('free disk', USED, 0, 1005)])
def test_every_ceiling_refuses_on_its_own(name, used, storage, free):
    with pytest.raises(OverBudget, match=name):
        check(10, LIMITS, used, storage, free)
    assert check(1, LIMITS, USED, 0, 10_000)['planned_bytes'] == 1


def test_the_free_disk_floor_is_40_gib_and_the_session_stays_under_the_profile():
    b = acquire.registration()['budgets']
    assert b['min_free_disk_bytes'] == 40 * 2**30 and b['session_download_bytes'] <= 2_000_000_000


def test_totals_add_every_worktree_ledger(tmp_path):
    for name, n in (('a.json', 5), ('b.json', 7)):
        (tmp_path / name).write_text(json.dumps({'entries': [{'bytes': n, 'unix': 100}]}))
    got = totals([tmp_path / 'a.json', tmp_path / 'b.json'], tmp_path / 'b.json', now=200)
    assert got == {'cumulative': 12, 'today': 12, 'session': 7}


# -- acquisition against a fake server --------------------------------------------------------------------------------------
class Server:
    def __init__(self, path, status=200, honour_range=True):
        self.raw, self.status, self.honour, self.seen = path.read_bytes(), status, honour_range, []

    def __call__(self, request):
        self.seen.append(request)
        if request.url.host == 'data.vike.io':
            if self.status != 200:
                return httpx.Response(self.status, json={'error': 'plan'})
            return httpx.Response(200, json={'url': 'https://files.example-storage.test/f.parquet?signature=SECRET'})
        rng = request.headers.get('range')
        if not self.honour or not rng:
            return httpx.Response(200, content=self.raw)
        a, b = rng.split('=')[1].split('-')
        return httpx.Response(206, content=self.raw[int(a):int(b) + 1])


@pytest.fixture
def world(tmp_path, monkeypatch):
    path = tmp_path / 'f.parquet'
    ids = [f'{i:04d}' for i in range(200) for _ in range(20)]
    n = len(ids)
    pq.write_table(pa.table({c: ids if c == 'token_id' else list(range(n))
                             for c in set(acquire.COLUMNS['book_events']) | {'condition_id', 'price', 'size', 'side'}}),
                   path, row_group_size=400)
    state = tmp_path / 'state'
    doc = {'categories': [{'date': d, 'category': c, 'streams': {s: {'bytes': path.stat().st_size, 'rows': n}
                           for s in ('book_events', 'l1_quotes', 'trades')}}
                          for d in ('2026-11-16', '2026-11-25') for c in ('weather', 'pop-culture')]}
    state.mkdir()
    (state / 'manifest.json').write_text(json.dumps(doc))
    for name, value in (('STATE', state), ('ROOT', tmp_path), ('LOG', state / 'requests.jsonl'), ('LATCH', state / 'refused.json')):
        monkeypatch.setattr(acquire, name, value)
    monkeypatch.setattr(targets, 'load', lambda date, category: [{'condition_id': 'c1', 'tokens': ['0001', '0150']}])

    class Guard:
        limits = {'cumulative': 50e9, 'today': 5_000_000_000}

        def permit(self, planned, now=None):
            return {'planned_bytes': planned}

    monkeypatch.setattr(acquire, 'budget', Guard)
    monkeypatch.setenv('VIKE_API_KEY', 'test-key')
    return path, state


def test_fetch_reads_ranges_never_stores_the_link_and_never_asks_twice(world, tmp_path):
    path, state = world
    server = Server(path)
    record = acquire.fetch('2026-11-16', 'book_events', 'weather', transport=httpx.MockTransport(server))
    assert record['markets_taken'] == ['c1'] and record['transferred_bytes'] >= record['planned_bytes']
    assert all('x-api-key' not in r.headers for r in server.seen if r.url.host != 'data.vike.io')
    for f in tmp_path.rglob('*'):
        if f.is_file():
            assert b'SECRET' not in f.read_bytes() and b'test-key' not in f.read_bytes(), f
    before = len(server.seen)
    assert acquire.fetch('2026-11-16', 'book_events', 'weather', transport=httpx.MockTransport(server)) == record
    assert len(server.seen) == before


@pytest.mark.parametrize('status', [403, 429, 401])
def test_a_refusal_latches_and_nothing_more_is_asked(world, status):
    path, state = world
    server = Server(path, status=status)
    with pytest.raises(acquire.Stop, match='Not retried'):
        acquire.fetch('2026-11-16', 'book_events', 'weather', transport=httpx.MockTransport(server))
    assert len(server.seen) == 1 and (state / 'refused.json').exists()
    with pytest.raises(acquire.Stop, match='refusal is on record'):
        acquire.fetch('2026-11-16', 'book_events', 'pop-culture', transport=httpx.MockTransport(server))
    assert len(server.seen) == 1


def test_only_registered_files_and_a_before_b(world):
    with pytest.raises(acquire.Stop, match='not a registered pilot date'):
        acquire.fetch('2026-11-17', 'book_events', 'weather')
    with pytest.raises(acquire.Stop, match='not registered'):
        acquire.fetch('2026-11-16', 'l1_quotes', 'weather')                  # A reuses the files already on disk
    with pytest.raises(acquire.Stop, match='A is not complete'):
        acquire.fetch('2026-11-25', 'book_events', 'weather')
    with pytest.raises(acquire.Stop, match='not registered'):
        acquire.fetch('2026-11-16', 'book_events', 'sports')


def test_a_server_that_ignores_the_range_is_stopped(world):
    path, _ = world
    with pytest.raises(acquire.Stop, match='range'):
        acquire.fetch('2026-11-16', 'trades', 'weather', transport=httpx.MockTransport(Server(path, honour_range=False)))


def test_a_refusal_on_the_rest_route_is_recorded_and_never_asked_again(world, monkeypatch):
    """Found live on 2026-12-26: the first version raised without recording, so a rerun would have asked again."""
    path, state = world
    monkeypatch.setattr(crossroute, 'STATE', state)
    monkeypatch.setattr(crossroute, 'REFUSED', state / 'refused_rest.json')
    server = Server(path, status=403)
    for _ in range(2):
        with pytest.raises(acquire.Stop):
            crossroute.fetch('weather', ['0001'], transport=httpx.MockTransport(server))
    assert len(server.seen) == 1 and (state / 'refused_rest.json').exists()


def test_rows_are_compared_by_identity_inside_the_window():
    rest = [{'token_id': 't', 'ts': 1, 'local_ts': 2, 'seq': 3, 'event_type': 'price_change', 'side': 'buy', 'price': 0.5,
             'size': 2.0}]
    files = [('t', 1, 2, 3, 'price_change', 'buy', 0.5, 2.0), ('t', 1, 99, 3, 'price_change', 'buy', 0.5, 2.0)]
    got = crossroute.compare(rest, files, 0, 10)
    assert got['identical_in_both'] == 1 and got['file_rows'] == 1 and got['share_of_rest'] == 1.0


def test_a_snapshot_comparison_is_flagged_when_a_same_instant_change_reaches_both_books():
    """Such a comparison agrees partly by construction, so it is counted apart."""
    def play(extra: bool) -> Counter:
        counts: Counter = Counter()
        r = replay.TokenReplay([], (0, 86_400_000), counts)
        row = lambda ts, seq, kind, **kw: r.feed(ts, ts, seq, kind, kw.get('side', ''), kw.get('price', 0.0), kw.get('size', 0.0),
                                                 kw.get('bb', 0.0), kw.get('ba', 0.0), kw.get('bids', ''), kw.get('asks', ''), '',
                                                 kw.get('synthetic', 0))
        row(1, 1, 'book', bids='[["0.4","5"]]', asks='[["0.6","5"]]', synthetic=1)
        row(2, 2, 'book', bids='[["0.4","9"]]', asks='[["0.6","5"]]')
        if extra:
            row(2, 3, 'price_change', side='buy', price=0.4, size=9.0, bb=0.4, ba=0.6)
        r.finish()
        return counts

    assert play(False)['snap_compared_no_same_instant_change'] == 1 and play(False)['snap_size_exact'] == 0
    assert play(True)['snap_compared_no_same_instant_change'] == 0 and play(True)['snap_size_exact'] == 1


def test_power_figures_follow_the_registered_formula():
    assert report.events_needed(0.001, 1000, 0.0028) == 1000
    assert report.detectable(0.001, 1000, 4000) == pytest.approx(0.0014)
    assert report.payoff_detectable(0.5, 100) == pytest.approx(0.14)
    assert report.holm_factor(1) == pytest.approx(1.0) and 1.7 < report.holm_factor(16) < 2.0


def test_the_committed_report_holds_no_identifier_and_credits_the_provider():
    for name in ('README.md', 'results.json'):
        text = (ROOT / 'reports/continuous_5' / name).read_text()
        assert not re.search(r'0x[0-9a-fA-F]{40,}|(?<![\d.])\d{30,}', text)
        assert 'Vike (vike.io)' in text and '\u2014' not in text


# -- rules of the study ----------------------------------------------------------------------------------------------------
def test_the_pilot_never_names_an_outcome():
    text = ''.join(p.read_text() for p in (ROOT / 'src/appl/files_pilot').glob('*.py')).lower()
    for word in ('winning', 'payout', 'resolved_ts', 'settlements', 'outcomes_research', 'sealed_outcomes'):
        assert word not in text, word


def test_neither_pilot_date_is_sealed_or_reserved():
    from appl.vike_research.client import guard_window
    reg = acquire.registration()
    for date in (reg['dates']['A'], reg['dates']['B']):
        guard_window(*analyze.day_ms(date))
        assert date < '2026-12-07'


def test_no_file_bound_by_a_running_campaign_is_changed():
    """The pilot adds files only, so merging this branch cannot block VIKE-REPLAY-1 or CONTINUOUS-4."""
    from appl.continuous4 import gates
    gates.check_binding()


def test_criteria_are_judged_from_the_registration():
    empty = {'counts': {}, 'agree': {}, 'cross_source': {},
             'extract': {'book_events': {'tokens_found': 0, 'tokens_wanted': 2, 'footer_rows_equal_manifest': True}}}
    got = analyze.judge([empty], acquire.registration()['technical_criteria'])
    assert got['T1_integrity']['pass'] is False and got['T3_top_price_vs_stated']['pass'] is None
    assert analyze.verdicts(got, True) == {'prices_usable': False, 'quantities_usable': False}
