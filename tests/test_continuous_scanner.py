"""CONTINUOUS-1: offline tests on synthetic data. No request is possible here (tests/no_network.py and the closed gates)."""
from __future__ import annotations

import json
import random
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from appl.continuous import ROOT, STATE, accounts, budget, eligibility, frozen, gates, planner, report, settlement, windows
from appl.continuous.book import TokenBook
from appl.continuous.cli import demo, main
from appl.continuous.engine import Config, Engine, choose_side
from appl.continuous.interface import Event
from appl.continuous.journal import Corrupted, Journal
from appl.continuous.providers import synthetic as S
from appl.continuous.providers.vike import VikeRest, event_of
from appl.multi_strategy.holdout_identity import ProtectedRegistry
from appl.vike_research import books, economics, models as replay_models

T0 = S.DAY * 21_000                       # seconds, a fixed artificial midnight
MS = 1000
DAY = S.DAY


def market(i=0, category='politics', end=T0 + DAY + 600, **over):
    return S.market(i, end, category=category, **over)


def engine(tmp_path, markets, at=T0, **cfg):
    e = Engine(Journal(tmp_path / 'journal.jsonl'), ProtectedRegistry(), Config(**cfg))
    e.discover(markets, at * MS)
    return e


def rows(e, kind):
    return [r for r in e.journal.records if r['kind'] == kind]


def quote(e, info, t_ms, bid, ask, size=500.0, lag_ms=100):
    """Coherent snapshots of both outcomes."""
    e.on_event(S.snapshot(info.tokens[0], t_ms, bid, ask, size, lag_ms))
    e.on_event(S.snapshot(info.tokens[1], t_ms, round(1 - ask, 4), round(1 - bid, 4), size, lag_ms))
    e.tick(t_ms + lag_ms + 1)                                            # both are received: judge them


class Always:
    """A model double: says the first outcome is much likelier than its price."""

    def predict(self, model, horizon, category, domain, p):
        return (min(p + 0.2, 0.99), 0.0) if model == 'EM1' else None


def certain(tmp_path, markets, **cfg):
    e = Engine(Journal(tmp_path / 'journal.jsonl'), ProtectedRegistry(), Config(**cfg), model_set=Always())
    # the model hash header is the real one: only predictions are doubled
    e.discover(markets, T0 * MS)
    return e


WINDOW_OPEN = (T0 + 600) * MS            # exactly 24 h before the end of market(): the 24h window is open


# -- books --------------------------------------------------------------------------------------------------------------------
def test_duplicates_change_nothing():
    b, snap = TokenBook(), S.snapshot('x', 1000, 0.4, 0.42)
    assert b.apply(snap) == 'applied' and b.apply(snap) == 'duplicate'
    d = S.change('x', 2000, 'buy', 0.4, 9, 0.4, 0.42)
    assert b.apply(d) == 'applied' and b.apply(d) == 'duplicate' and b.depth()['bid_size'] == 9


def test_out_of_order_change_voids_until_a_new_snapshot():
    b = TokenBook()
    b.apply(S.snapshot('x', 5000, 0.4, 0.42))
    assert b.apply(S.change('x', 4000, 'buy', 0.4, 1, 0.4, 0.42)) == 'voided:out_of_order'
    assert b.quote(5000)[0] is None and b.depth() is None
    assert b.apply(S.snapshot('x', 3000, 0.1, 0.2)) == 'ignored'          # an old snapshot restores nothing
    assert b.apply(S.snapshot('x', 6000, 0.41, 0.43)) == 'applied' and b.quote(6000)[0] == (0.41, 0.43)


@pytest.mark.parametrize('bid,ask', [(0.5, 0.5), (0.6, 0.4), (-0.1, 0.4), (0.4, 1.2)])
def test_crossed_or_impossible_prices_are_refused(bid, ask):
    b = TokenBook()
    event = Event('x', 'book', 1000, 1000, 1, bids=((bid, 1.0),), asks=((ask, 1.0),))
    assert b.apply(event).startswith('voided:') and b.quote(1000)[0] is None


def test_stale_quote_and_missing_depth():
    b = TokenBook()
    b.apply(S.change('x', 1000, 'buy', 0.4, 5, 0.4, 0.42))                # a change before any snapshot: quote, no depth
    assert b.quote(1000)[0] == (0.4, 0.42) and b.depth() is None
    assert b.quote(61_000)[0] == (0.4, 0.42) and b.quote(61_001) == (None, 'stale')
    assert b.quote(999) == (None, 'stamped_after_decision')


def test_depth_dropped_when_the_row_disagrees_with_it():
    b = TokenBook()
    b.apply(S.snapshot('x', 1000, 0.4, 0.42))
    b.apply(S.change('x', 2000, 'buy', 0.3, 5, 0.45, 0.47))               # states a best bid the book does not hold
    assert b.depth() is None and b.quote(2000)[0] == (0.45, 0.47)


def test_quote_and_depth_agree_with_the_replay_rules():
    """The same recorded-form rows read by books.quote_at / books.states and by TokenBook."""
    rng, t, raw = random.Random(3), 1_000_000, []
    levels = lambda xs: json.dumps([[p, q] for p, q in xs])
    raw.append({'token_id': 'x', 'event_type': 'book', 'local_ts': t, 'seq': 1, 'bids': levels([(0.40, 100), (0.39, 50)]),
                'asks': levels([(0.42, 100), (0.43, 50)])})
    for n in range(300):
        t += rng.randrange(1, 90_000)
        if rng.random() < 0.03:
            raw.append({'token_id': 'x', 'event_type': 'status', 'status': 'gap_start', 'local_ts': t, 'seq': 0})
        elif rng.random() < 0.05:
            raw.append({'token_id': 'x', 'event_type': 'book', 'local_ts': t, 'seq': n + 2,
                        'bids': levels([(0.40, 70)]), 'asks': levels([(0.42, 80)])})
        else:
            side = rng.choice(['buy', 'sell'])
            raw.append({'token_id': 'x', 'event_type': 'price_change', 'local_ts': t, 'seq': n + 2, 'side': side,
                        'price': 0.40 if side == 'buy' else 0.42, 'size': rng.randrange(1, 500), 'best_bid': 0.40, 'best_ask': 0.42})
    book = TokenBook()
    for i, row in enumerate(raw):
        book.apply(event_of(row, row['local_ts']))
        now = row['local_ts']
        expected, _ = books.quote_at(raw[:i + 1], now)
        got, _ = book.quote(now)
        assert (got is None) == (expected is None), i
        if got:
            assert got == (expected['bid'], expected['ask'])
    state = None
    for _, bids, asks in books.states(raw):
        state = None if bids is None else books._snapshot(bids, asks)
    assert (book.depth() or {}).get('ask_size') == (state or {}).get('ask_size')


# -- the frozen models and the acquisition rule are the replay's --------------------------------------------------------------
def test_predictions_equal_the_daily_replay():
    model_set, rng = frozen.ModelSet(), random.Random(5)
    cats = ['politics', 'pop-culture', 'weather', 'crypto', 'tech', 'economy', 'finance', 'geopolitics']
    data = [{'study': 'culture' if (c := rng.choice(cats)) == 'pop-culture' else 'weather', 'horizon': rng.choice(['24h', '7d', '1h']),
             'category': c, 'domain': 'crypto_short' if c == 'crypto' else c, 'p': round(rng.uniform(0.03, 0.97), 4),
             'bid': 0.1, 'ask': 0.2, 'event_id': f'e{i}', 't': 0} for i in range(120)]
    expected = replay_models.add_fixed(pl.DataFrame(data))
    for i, r in enumerate(data):
        for name in frozen.MODELS:
            got = model_set.predict(name, r['horizon'], r['category'], r['domain'], r['p'])
            want = expected[f'p:{name}'][i]
            if name == 'C1' and r['study'] == 'culture' and r['horizon'] == '1h':
                assert got is None                    # the replay never asks C1 for another horizon than 24h and 7d
            elif want is None or not np.isfinite(want):
                assert got is None, (name, r)
            else:
                assert got[0] == pytest.approx(want, abs=1e-12) and got[1] == pytest.approx(expected[f'se:{name}'][i], abs=1e-12)


def test_choose_side_equals_economics_signals():
    rng = random.Random(9)
    for i in range(500):
        bid = round(rng.uniform(0.03, 0.9), 3)
        ask = round(bid + rng.uniform(0.001, 0.09), 3)
        b_ask = None if rng.random() < 0.3 else round(1 - bid + rng.uniform(-0.01, 0.02), 3)
        ph, se = rng.uniform(0.01, 0.99), rng.uniform(0, 0.05)
        frame = pl.DataFrame([{'p:EM1': ph, 'se:EM1': se, 'p': (bid + ask) / 2, 'bid': bid, 'ask': ask, 'b_ask': b_ask,
                               'b_bid': None, 'category': 'politics', 'cid': 'c', 'event_id': 'e', 't': 0, 'x_ts': None,
                               'x_b_ask': None, 'x_b_ask_size': None}], schema_overrides={'b_ask': pl.Float64, 'b_bid': pl.Float64,
                                                                                         'x_b_ask': pl.Float64})
        want = economics.signals(frame, 'EM1', actual_books=True)
        got = choose_side(ph, se, 0.01, bid, ask, b_ask)
        assert (got is None) == (not want), i
        if got:
            assert (got['side'], got['decision_ask']) == (want[0]['side'], want[0]['decision_ask'])
            assert got['ceiling'] == pytest.approx(want[0]['ceiling'])


# -- windows ------------------------------------------------------------------------------------------------------------------
def test_models_apply_only_in_their_window():
    end = 10 * DAY
    assert windows.active('EM1', end, end - DAY) == '24h'
    assert windows.active('EM1', end, end - DAY + 7200) == '24h'
    assert windows.active('EM1', end, end - DAY + 7201) is None
    assert windows.active('EM1', end, end - DAY - 1) is None
    assert windows.active('C1', end, end - DAY + 300) == '24h' and windows.active('C1', end, end - DAY + 301) is None
    assert windows.calendar_horizon(T0 + DAY + 43_200, T0 + 50_400) == '24h'
    assert windows.calendar_horizon(T0 + 3 * DAY, T0) is None


def test_no_signal_between_horizons(tmp_path):
    info = market(end=T0 + 2 * DAY)                                      # 48 h before the end: no frozen horizon
    e = certain(tmp_path, [info])
    quote(e, info, (T0 + 60) * MS, 0.4, 0.42)
    assert not rows(e, 'signal') and not rows(e, 'seen')


def test_market_younger_than_a_day_is_not_scored(tmp_path):
    info = market(start_ts=T0 - 100)
    e = certain(tmp_path, [info])
    quote(e, info, WINDOW_OPEN, 0.4, 0.42)
    assert not rows(e, 'signal') and e.counters['rejected:market_younger_than_one_day']


# -- execution and leakage ----------------------------------------------------------------------------------------------------
def test_fill_uses_first_book_stamped_after_latency_never_an_earlier_one(tmp_path):
    info = market()
    e = certain(tmp_path, [info], latencies_s=(600,), designs=('continuous',))
    quote(e, info, WINDOW_OPEN, 0.40, 0.42)
    assert len(rows(e, 'signal')) == 1
    assert rows(e, 'signal')[0]['t'] == WINDOW_OPEN + 100                # decided when received, not when stamped
    quote(e, info, WINDOW_OPEN + 600_099, 0.40, 0.41)                    # stamped before decision + latency: not used
    assert not rows(e, 'order_result')
    e.on_event(S.snapshot(info.tokens[0], WINDOW_OPEN + 600_100, 0.41, 0.43, 300.0))
    got = rows(e, 'order_result')[0]
    assert got['status'] == 'fillable' and got['price'] == 0.43 and got['book_ms'] == WINDOW_OPEN + 600_100
    assert got['positions'] and all(p['shares'] <= 300 for p in got['positions'].values())


def test_no_book_in_the_execution_window_means_no_fill(tmp_path):
    info = market()
    e = certain(tmp_path, [info], latencies_s=(600,), designs=('continuous',))
    quote(e, info, WINDOW_OPEN, 0.40, 0.42)
    quote(e, info, WINDOW_OPEN + 700_000, 0.40, 0.42)                    # after the window: never used
    e.tick(WINDOW_OPEN + 2_000_000)
    got = rows(e, 'order_result')
    assert [g['status'] for g in got] == ['no_execution_quote'] and not got[0]['positions']


def test_price_above_ceiling_and_small_size(tmp_path):
    infos = [market(0), market(1)]
    e = certain(tmp_path, infos, latencies_s=(600,), designs=('continuous',))
    for info in infos:
        quote(e, info, WINDOW_OPEN, 0.40, 0.42)
    e.on_event(S.snapshot(infos[0].tokens[0], WINDOW_OPEN + 600_200, 0.70, 0.72))
    e.on_event(S.snapshot(infos[1].tokens[0], WINDOW_OPEN + 600_200, 0.40, 0.42, 4.0))
    assert [r['status'] for r in rows(e, 'order_result')] == ['price_above_ceiling', 'size_below_minimum']


def test_the_journal_up_to_a_time_does_not_depend_on_what_comes_later(tmp_path):
    infos = [S.market(i, T0 + DAY + 60 * i) for i in range(12)]
    stream = list(S.generate(infos, T0 * MS, 8_000, rate_per_token_minute=5.0))
    cut = stream[len(stream) // 2].recv_ms

    def run(directory, events):
        e = engine(directory, infos)
        for ev in events:
            e.on_event(ev)
        e.tick(cut)
        return [r for r in e.journal.records if r.get('t', 0) < cut]

    short = run(tmp_path / 'a', [ev for ev in stream if ev.recv_ms < cut])
    long = run(tmp_path / 'b', stream)
    assert short == long and any(r['kind'] == 'seen' for r in long)


def test_one_candidate_per_market_horizon_and_cluster_weight_uses_earlier_signals_only(tmp_path):
    infos = [market(0), market(1)]                                       # event id = i // 3: the same event
    e = certain(tmp_path, infos, designs=('continuous',))
    for info in infos:
        for k in range(5):
            quote(e, info, WINDOW_OPEN + k * 1000, 0.40, 0.42)
    got = rows(e, 'signal')
    assert len(got) == 2 and [g['cluster_weight'] for g in got] == [1.0, 10 / 11]


def test_books_delivered_together_are_judged_together_and_a_missing_side_is_waited_for(tmp_path):
    """Regression: a decision was taken between two rows of one response, on a half-updated market."""
    info = market()

    class Low:                                                           # the second outcome looks cheap: side B
        def predict(self, model, horizon, category, domain, p):
            return (max(p - 0.2, 0.01), 0.0) if model == 'EM1' else None

    e = Engine(Journal(tmp_path / 'journal.jsonl'), ProtectedRegistry(), Config(designs=('continuous',)), model_set=Low())
    e.discover([info], T0 * MS)
    e.on_event(S.snapshot(info.tokens[0], WINDOW_OPEN, 0.40, 0.42))
    e.tick(WINDOW_OPEN + 500)
    assert not rows(e, 'signal') and e.counters['rejected:chosen_side_book_unverified'] == 1
    quote(e, info, WINDOW_OPEN + 1000, 0.40, 0.42)
    got = rows(e, 'signal')
    assert len(got) == 1 and got[0]['side'] == 'B' and got[0]['b_ask'] == 0.6


# -- disconnection, several markets, discovery, closure -----------------------------------------------------------------------
def test_disconnection_voids_every_book(tmp_path):
    info = market()
    e = certain(tmp_path, [info], designs=('periodic',))
    e.on_event(S.snapshot(info.tokens[0], WINDOW_OPEN, 0.4, 0.42))
    e.disconnect(WINDOW_OPEN + 200)
    assert all(b.quote(e.clock)[0] is None for b in e.books.values()) and rows(e, 'disconnect')


def test_many_markets_are_kept_apart(tmp_path):
    out = demo(tmp_path, markets=30, events=60_000)   # long enough for the last window to open
    assert out['markets']['monitored'] == 30 and out['markets']['with_a_scored_quote'] == 30
    records = Journal(tmp_path / 'journal.jsonl').records
    by_cid = {r['cid']: set(r['market']['tokens']) for r in records if r['kind'] == 'market'}
    assert all(r['token'] in by_cid[r['cid']] for r in records if r['kind'] == 'signal')


def test_discovery_refusals_and_closure(tmp_path):
    registry = ProtectedRegistry(events={'protected-event'})
    infos = [market(0, category='sports'), market(1, tags=('Esports',)), market(2, category=None), market(3, event_id=None),
             market(4, event_id='protected-event'), market(5, end=T0 - 10), market(6, slug='polyv2-x'),
             market(7, tokens=('1', '2')), market(8)]
    infos[2] = replace(infos[2], category=None)
    e = Engine(Journal(tmp_path / 'j.jsonl'), registry)
    e.discover(infos, T0 * MS)
    reasons = [e.discovered[i.cid] for i in infos]
    assert reasons == ['sports_or_esports', 'sports_or_esports', 'category_unverified', 'parent_identity_missing',
                       'protected:identity:event', 'ended', 'polyv2_unverifiable', 'unsupported_structure', None]
    before = len(e.journal.records)
    e.discover(infos, (T0 + 60) * MS)                                    # seen again: nothing new is written
    assert len(e.journal.records) == before
    e.close_market(infos[8].cid, (T0 + 120) * MS)
    e.on_event(S.snapshot(infos[8].tokens[0], (T0 + 130) * MS, 0.4, 0.42))
    assert not e.markets and e.counters['event_for_unwatched_token'] == 1


def test_scheduled_end_in_the_sealed_window_is_refused():
    end = int(pytest.importorskip('datetime').datetime(2026, 10, 20).timestamp())
    assert eligibility.refusal(market(end=end), ProtectedRegistry(), 0).startswith('protected:date')


# -- restart, recovery, determinism -------------------------------------------------------------------------------------------
def scripted(e, infos):
    for info in infos:
        quote(e, info, WINDOW_OPEN, 0.40, 0.42)


def finish(e, infos):
    for info in infos:
        e.on_event(S.snapshot(info.tokens[0], WINDOW_OPEN + 610_000, 0.40, 0.42))
        e.on_event(S.snapshot(info.tokens[1], WINDOW_OPEN + 610_000, 0.57, 0.60))
    e.tick(WINDOW_OPEN + 2_000_000)


def test_restart_keeps_orders_and_positions_and_repeats_nothing(tmp_path):
    infos = [market(0), market(4)]
    cfg = dict(latencies_s=(600,), designs=('continuous',))
    whole = certain(tmp_path / 'w', infos, **cfg)
    scripted(whole, infos)
    finish(whole, infos)
    first = certain(tmp_path / 'r', infos, **cfg)
    scripted(first, infos)
    first.journal.close()
    again = Engine(Journal(tmp_path / 'r/journal.jsonl'), ProtectedRegistry(), Config(**cfg), model_set=Always())
    scripted(again, infos)                                               # the same rows delivered again
    assert len(rows(again, 'signal')) == 2
    finish(again, infos)
    strip = lambda e, k: [{x: y for x, y in r.items() if x != 'prev'} for r in rows(e, k)]
    assert strip(again, 'signal') == strip(whole, 'signal')
    assert [r['positions'] for r in rows(again, 'order_result')] == [r['positions'] for r in rows(whole, 'order_result')]


def test_torn_last_line_is_set_aside_and_tampering_stops(tmp_path):
    path = tmp_path / 'journal.jsonl'
    j = Journal(path)
    j.append({'kind': 'a'})
    j.append({'kind': 'b'})
    j.close()
    with path.open('ab') as f:
        f.write(b'{"kind": "half')
    assert [r['kind'] for r in Journal(path).records] == ['a', 'b'] and path.with_suffix('.torn').exists()
    lines = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(lines[0].replace(b'"a"', b'"z"') + lines[1])
    with pytest.raises(Corrupted):
        Journal(path)


def test_other_settings_need_a_new_journal(tmp_path):
    engine(tmp_path, [market()]).journal.close()
    with pytest.raises(ValueError):
        Engine(Journal(tmp_path / 'journal.jsonl'), ProtectedRegistry(), Config(latencies_s=(1,)))


def test_two_runs_give_the_same_bytes(tmp_path):
    demo(tmp_path / 'a', markets=20, events=20_000)
    demo(tmp_path / 'b', markets=20, events=20_000)
    assert (tmp_path / 'a/journal.jsonl').read_bytes() == (tmp_path / 'b/journal.jsonl').read_bytes()


# -- accounts and settlement --------------------------------------------------------------------------------------------------
def test_accounts_are_separate_and_recomputed(tmp_path):
    info = market(0, category='weather')
    e = certain(tmp_path, [info], latencies_s=(600, 60), designs=('continuous',))
    quote(e, info, WINDOW_OPEN, 0.40, 0.42)
    e.on_event(S.snapshot(info.tokens[0], WINDOW_OPEN + 61_000, 0.40, 0.42))
    e.tick(WINDOW_OPEN + 200_000)
    assert not e.positions                                               # the sensitivity latency opens nothing
    finish(e, [info])
    assert set(e.positions) == {'all|continuous|EM1|reference', 'all|continuous|EM1|TARGET50',
                                'replay_like|continuous|EM1|reference', 'replay_like|continuous|EM1|TARGET50'}
    cost = {k: v[0]['cost'] for k, v in e.positions.items()}
    assert cost['all|continuous|EM1|reference'] == pytest.approx(10) and cost['all|continuous|EM1|TARGET50'] == pytest.approx(50)


def offer(cid, group='g', side='A'):
    return {'cid': cid, 'side': side, 'event_id': f'e-{cid}', 'group': group, 'category': 'politics', 'rate': 0.01, 'price': 0.5,
            'size': 1e6, 't': 0, 'token': '1'}


def test_group_cap_one_position_per_market_and_cash_free_only_after_proof():
    held = []
    for n in range(2):
        position, why = accounts.acquire(offer(f'c{n}'), 'TARGET50', held, {}, 10.0)
        assert why is None
        held.append(position)
    assert accounts.acquire(offer('c2'), 'TARGET50', held, {}, 10.0) == (None, 'group_exposure_cap')
    assert accounts.acquire(offer('c0', side='B'), 'TARGET50', held, {}, 10.0) == (None, 'market_already_held')
    proof = {'c0': {'token_payouts': {'1': 1.0}, 'historical_available_at': 100}}
    assert len(accounts.state(held, proof, 100)[0]) == 2 and len(accounts.state(held, proof, 101)[0]) == 1


def test_only_verified_chain_records_settle(tmp_path):
    info = market()
    e = certain(tmp_path, [info], latencies_s=(600,), designs=('continuous',))
    quote(e, info, WINDOW_OPEN, 0.40, 0.42)
    finish(e, [info])
    with pytest.raises(ValueError):
        e.add_proof({'status': 'pending', 'condition_id': info.cid})
    assert settlement.settle(e, session=object(), now_s=0)['pending'] == 1          # not ended: not asked
    got = settlement.settle(e, session=object(), hint=None, now_s=T0 + 10 * DAY)    # no hint: stays pending
    assert got == {'due': 1, 'verified': 0, 'pending': 1, 'unsupported': 0} and not e.proofs
    e.add_proof({'status': 'verified', 'condition_id': info.cid, 'token_payouts': {info.tokens[0]: 1.0, info.tokens[1]: 0.0},
                 'historical_available_at': info.end_ts})
    out = report.build(e.journal.records, e.proofs, (info.end_ts + 1) * MS)
    a = out['accounts']['all|continuous|EM1|reference']
    assert a['settled'] == 1 and a['net_settled_usd'] > 0 and out['research_operating_cost_not_netted']['data_subscription_usd'] == 0


# -- requests, refusals, storage, gates ---------------------------------------------------------------------------------------
LIMITS = {'requests_per_minute': 3, 'requests_per_day': 5, 'requests_per_month': 7, 'download_bytes_per_day': 1000,
          'storage_bytes': 100_000}


def test_request_limits_hold_across_restarts(tmp_path):
    b = budget.Budget(tmp_path, LIMITS)
    for n in range(3):
        b.spend(1_000 + n)
    with pytest.raises(budget.Stop, match='per-minute'):
        b.spend(2_000)
    b = budget.Budget(tmp_path, LIMITS)
    b.spend(100_000), b.spend(200_000)
    with pytest.raises(budget.Stop, match='daily request'):
        b.spend(300_000)
    b.spend(DAY * MS + 1), b.spend(DAY * MS + 100_000)
    with pytest.raises(budget.Stop, match='monthly'):
        b.spend(DAY * MS + 200_000)


def test_refusal_latches_and_bytes_and_storage_are_bounded(tmp_path):
    b = budget.Budget(tmp_path, LIMITS)
    b.received(1_000, 999)
    with pytest.raises(budget.Stop, match='daily download'):
        b.permit(1_000, 2)
    with pytest.raises(budget.Stop, match='refused'):
        b.answer(1_000, 451)
    with pytest.raises(budget.Stop, match='refusal is on record'):
        budget.Budget(tmp_path, LIMITS).permit(DAY * MS)
    other = tmp_path / 'other'
    other.mkdir()
    (other / 'big').write_bytes(b'0' * 100_000)
    with pytest.raises(budget.Stop, match='storage ceiling'):
        budget.Budget(tmp_path / 'b2', LIMITS, counted_roots=(other,)).permit(0, 1)
    assert (other / 'big').exists()


def test_every_gate_is_closed_as_delivered(tmp_path, capsys):
    why = gates.closed_gates(ROOT / 'config/continuous_scanner.yaml', ROOT / 'config/preregistration_continuous_1.yaml', STATE,
                             tmp_path / 'absent')
    assert len(why) >= 6 and any('enabled' in w for w in why) and any('FROZEN' in w for w in why)
    assert main(['run']) == 3 and 'REFUSED' in capsys.readouterr().out
    with pytest.raises(gates.Closed):
        VikeRest(budget.Budget(tmp_path, LIMITS), (tmp_path / 'c', tmp_path / 'r', tmp_path, tmp_path / 'i'))


def test_approval_of_the_registration_is_tied_to_its_bytes(tmp_path):
    config, reg, ids = tmp_path / 'c.yaml', tmp_path / 'r.yaml', tmp_path / 'i.json'
    config.write_text('enabled: true\n'), reg.write_text('status: FROZEN\n'), ids.write_text('{}')
    (tmp_path / 'approvals').mkdir()
    import hashlib
    for name in gates.RECORDS:
        record = {'approved_by': 'owner', 'date': '2027-01-01', 'sha256': hashlib.sha256(reg.read_bytes()).hexdigest()}
        (tmp_path / f'approvals/{name}.json').write_text(json.dumps(record))
    assert gates.closed_gates(config, reg, tmp_path, ids) == []
    reg.write_text('status: FROZEN\nedited: true\n')
    assert gates.closed_gates(config, reg, tmp_path, ids) == ['registration: differs from the approved file']


def test_rest_adapter_counts_pages_and_latches_a_refusal(tmp_path):
    pages = [(200, {'events': [{'token_id': '1', 'event_type': 'trade', 'local_ts': 5}], 'has_more': True, 'next_cursor': 'n'}, 10),
             (200, {'events': [], 'has_more': False}, 10), (429, None, 0)]
    calls = []

    def transport(path, params):
        calls.append((path, params))
        return pages[len(calls) - 1]

    wide = LIMITS | {'requests_per_minute': 10}
    api = VikeRest(budget.Budget(tmp_path, wide), (), transport=transport)
    events, complete = api.fetch(['1'], 1_800_000_000_000, 1_800_000_060_000, 1_800_000_060_000)
    assert complete and len(events) == 1 and len(calls) == 2 and calls[1][1]['cursor'] == 'n'
    with pytest.raises(budget.Stop):
        api.fetch(['1'], 1_800_000_000_000, 1_800_000_060_000, 1_800_000_061_000)
    assert (tmp_path / 'refused.json').exists()
    with pytest.raises(PermissionError):                                 # the sealed period is never requested
        api.fetch(['1'], 1_791_000_000_000, 1_791_000_060_000, 0)
    assert len(calls) == 3


def test_one_unknown_market_does_not_stop_discovery(tmp_path):
    listed = [{'condition_id': c, 'token_ids': ['1', '2'], 'slug': c, 'end_date': T0 * MS} for c in ('a', 'b')]

    def transport(path, params):
        if path.endswith('/markets'):
            return 200, listed, 10
        if path.endswith('/a'):
            return 404, None, 0
        return 200, [{'category': 'tech', 'tags': [], 'event_id': 'e'}], 10

    api = VikeRest(budget.Budget(tmp_path, LIMITS | {'requests_per_minute': 10}), (), transport=transport)
    got, complete = api.discover(T0 * MS)
    assert complete and [(m.cid, m.category) for m in got] == [('a', None), ('b', 'tech')]


def test_settlement_opens_its_own_session_in_the_scanner_folder(tmp_path, monkeypatch):
    asked = []

    class Session:
        def __init__(self, directory):
            asked.append(directory)

        def close(self):
            pass

    monkeypatch.setattr(settlement.chain, 'Session', Session)
    info = market()
    e = certain(tmp_path, [info], latencies_s=(600,), designs=('continuous',))
    quote(e, info, WINDOW_OPEN, 0.40, 0.42)
    finish(e, [info])
    assert settlement.settle(e, now_s=T0 + 10 * DAY)['pending'] == 1 and asked == [STATE]


def test_planner_takes_open_windows_first_and_reports_the_rest():
    now = 100 * DAY
    markets = {f'c{i}': {'end_ts': now + (DAY if i < 60 else 2 * DAY), 'tokens': [f'{i}a', f'{i}b']} for i in range(200)}
    got = planner.plan(markets, {}, now, 600, max_requests=2)
    assert [len(b) for b in got['batches']] == [100, 100] and got['markets_not_polled'] == 100 and got['urgent_not_polled'] == 0
    assert set(got['markets_polled'][:60]) == {f'c{i}' for i in range(60)}
    assert got == planner.plan(markets, {}, now, 600, max_requests=2)


# -- the daily campaign is untouched ------------------------------------------------------------------------------------------
def test_bound_files_of_the_daily_replay_are_unchanged():
    from appl.vike_research import binding
    pinned = json.loads(binding.MANIFEST.read_text())['files']
    now = binding.current()['files']
    changed = [n for n in binding.BOUND_FILES if now[n] != pinned[n]]
    assert not changed, changed
    assert not [n for n in binding.BOUND_FILES if 'continuous' in n]


def test_scanner_keeps_its_own_state():
    assert STATE == ROOT / 'data/continuous'
    for path in (ROOT / 'src/appl/continuous').rglob('*.py'):
        assert 'vike_expanded' not in path.read_text(), path


# -- the comparison -----------------------------------------------------------------------------------------------------------
def test_bootstrap_and_holm():
    from appl.continuous import compare
    got = compare.bootstrap({f'e{i}': 1.0 for i in range(30)})
    assert got['lo'] == got['hi'] == got['estimate'] == 30 and got['p'] < 0.001
    assert compare.bootstrap({'one': 5.0})['p'] is None
    assert compare.holm({'a': 0.001, 'b': 0.03, 'c': 0.04, 'd': None}) == {'a': True, 'b': False, 'c': False, 'd': False}


def test_comparison_separates_designs_and_refuses_a_small_sample(tmp_path):
    from appl.continuous import compare
    info = market(0, category='weather')                     # ends 00:10, so no 14:00 look falls inside its 24h window
    e = certain(tmp_path, [info], latencies_s=(600,))
    quote(e, info, WINDOW_OPEN, 0.40, 0.42)
    finish(e, [info])
    e.add_proof({'status': 'verified', 'condition_id': info.cid, 'token_payouts': {info.tokens[0]: 1.0, info.tokens[1]: 0.0},
                 'historical_available_at': info.end_ts})
    out = compare.build(e.journal.records, e.proofs, (info.end_ts + 10) * MS)
    assert out['opportunities']['continuous|EM1']['event_clusters'] == 1 and out['opportunities']['daily_window|EM1']['event_clusters'] == 0
    assert out['overlap']['EM1|daily_window']['only_continuous'] == 1
    name = 'all|continuous|EM1|reference'
    net = out['accounts'][name]['net_usd']
    assert net['fees_x1'] > net['fees_x2'] > net['fees_x5'] > 0
    assert net['fees_x1'] == pytest.approx(report.build(e.journal.records, e.proofs, (info.end_ts + 10) * MS)['accounts'][name]['net_settled_usd'])
    assert set(out['verdict'].values()) == {'insufficient sample'} and not any(out['holm_passed'].values())


# -- regressions --------------------------------------------------------------------------------------------------------------
def test_closed_markets_stay_closed_after_a_restart_and_ended_ones_are_dropped(tmp_path):
    a, b = market(0), market(1, end=T0 + 2 * DAY)
    e = engine(tmp_path, [a, b])
    e.close_market(a.cid, (T0 + 60) * MS)
    e.journal.close()
    again = Engine(Journal(tmp_path / 'journal.jsonl'), ProtectedRegistry())
    assert set(again.markets) == {b.cid} and set(again.tokens) == set(b.tokens)
    again.discover([], (b.end_ts + 3601) * MS)
    assert not again.markets and not again.books


def test_window_tolerance_reads_its_weight_column():
    """Regression: the weight column of the grouped frame was looked up under a name it does not have."""
    source = (ROOT / 'scripts/window_tolerance.py').read_text()
    assert ".alias('w')" in source
