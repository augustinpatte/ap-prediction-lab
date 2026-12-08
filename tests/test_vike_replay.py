"""The delayed replay end to end, offline: snapshot before the instant, replay after it, never twice. No network."""
from __future__ import annotations

import contextlib
import json
from datetime import date, timedelta

import appl.ingestion.rpc as rpc_module
from appl.multi_strategy import holdout_identity as H
from appl.vike_research import client as C
from appl.vike_research import culture, dataset, quotes, replay, sample, weather

T = sample.decision_ts(date(2026, 12, 8))
TOKENS = ['101', '102']
MARKET = {'condition_id': '0x' + 'c' * 64, 'slug': 'highest-temperature-in-testville-on-december-9-2026-10c', 'token_ids': TOKENS,
          'end_date': (T + 22 * 3600) * 1000, 'neg_risk': 1, 'tick_size': 0.01}


class Fake:
    max_retries = 0
    bytes_downloaded, last_quota, last_notes = 100, {}, {}

    def __init__(self, calls):
        self.calls = calls

    def get_json(self, url, params=None):
        self.calls.append(url.split('/v1/polymarket/')[1])
        if url.endswith('/markets'):
            return [MARKET] if params['query'] == 'highest temperature testville' else []
        if url.endswith('/events'):
            def book(at, bid, ask):
                return {'event_type': 'book', 'token_id': TOKENS[0], 'ts': at, 'local_ts': at, 'seq': 1,
                        'bids': json.dumps([[bid, 500]]), 'asks': json.dumps([[ask, 500]])}
            return {'events': [book(T * 1000 - 5_000, 0.09, 0.10), book(T * 1000 + 610_000, 0.09, 0.10)], 'has_more': False}
        return []


def test_replay_runs_once_per_instant_from_a_snapshot_taken_before_it(tmp_path, monkeypatch):
    calls = []

    @contextlib.contextmanager
    def factory(label, reserve):
        yield Fake(calls)
    real = C.Vike
    monkeypatch.setattr(replay, 'Vike', lambda phase: real(phase, cfg=object(), state=tmp_path, transport_factory=factory))
    monkeypatch.setattr(C, 'RATE_PER_SECOND', 1000.0)
    monkeypatch.setattr(replay, 'DIR', tmp_path / 'replay')
    monkeypatch.setattr(replay, 'CULTURE_QUERIES', ('box office',))
    monkeypatch.setattr(quotes, 'INDEX', tmp_path / 'windows.jsonl')
    monkeypatch.setattr(quotes, 'STATE', tmp_path)
    monkeypatch.setattr(dataset, 'STATE', tmp_path)
    monkeypatch.setattr(sample, 'guards', lambda: (H.ProtectedRegistry(), set(), set()))
    monkeypatch.setattr(sample, 'city_metadata', lambda: {'testville': {'station': 'TEST', 'unit': 'c'}})
    monkeypatch.setattr(culture, 'training_identity', lambda: (set(), set()))
    monkeypatch.setattr(culture, 'metadata_cache', lambda: {})
    days = [date(2026, 12, 9) - timedelta(days=i) for i in range(80)]
    monkeypatch.setattr(weather, 'station_data', lambda s, u, c=False: ({d: 10 for d in days[2:]}, {d: (10.0, 5) for d in days}))
    monkeypatch.setattr(weather, 'extend_ranges', lambda last: None)

    def no_chain(*a, **k):
        raise rpc_module.RpcNotConfigured('offline test')
    monkeypatch.setattr(rpc_module, 'RpcClient', no_chain)

    first = replay.run(now=T - 3_600, progress=lambda *_: None)
    assert first['instants'] == {} and first['next_snapshot']['status'].startswith(('taken', 'TOO LATE'))
    # make the receipt time of the snapshot lie before the instant (the test clock is not the wall clock)
    path = replay.snapshot_path(T)
    snap = json.loads(path.read_text())
    snap['received'] = T - 3_000
    path.write_text(json.dumps(snap))
    assert len(snap['rows']) == 1 and snap['rows'][0]['verifiable'] is False      # sequential test token ids: not a CTF position

    second = replay.run(now=T + 3_600, progress=lambda *_: None)
    day = second['instants']['2026-12-08']
    assert day['verdict'] == 'replay' and day['rows'] == 1 and day['signals']['W1'] == 1
    state = replay.state_load()
    assert len(state['positions']['W1|reference']) == 1 and len(state['positions']['W1|TARGET50']) == 1
    event_calls = calls.count('events')

    third = replay.run(now=T + 7_200, progress=lambda *_: None)
    assert third['instants'] == {} and calls.count('events') == event_calls
    assert replay.state_load()['positions'] == state['positions']
    account = replay.status()['accounts']['W1|reference']
    assert account == account | {'positions': 1, 'settled_verified': 0, 'pending': 1, 'net_settled_usd': 0}


def test_a_quota_stop_during_the_snapshot_keeps_what_was_listed(tmp_path, monkeypatch):
    """Regression: the first live snapshot lost every city listed before the quota ran out."""
    class Limited:
        n = 0

        def get(self, label, path, params=None, **kwargs):
            self.n += 1
            if self.n > 1:
                raise C.Stop('quota exhausted')
            city = params['query'].split()[-1]
            return [MARKET | {'slug': f'highest-temperature-in-{city}-on-december-9-2026-10c'}]
    monkeypatch.setattr(replay, 'DIR', tmp_path)
    monkeypatch.setattr(sample, 'guards', lambda: (H.ProtectedRegistry(), set(), set()))
    monkeypatch.setattr(sample, 'city_metadata', lambda: {c: {'station': 'TEST', 'unit': 'c'} for c in ('aaa', 'bbb')})
    monkeypatch.setattr(culture, 'training_identity', lambda: (set(), set()))
    monkeypatch.setattr(culture, 'metadata_cache', lambda: {})
    out = replay.take_snapshot(Limited(), T - 3_600, progress=lambda *_: None)
    snap = json.loads(replay.snapshot_path(T).read_text())
    assert out['rows'] == 1 and len(snap['rows']) == 1 and snap['culture_incomplete'] == 'quota exhausted'
