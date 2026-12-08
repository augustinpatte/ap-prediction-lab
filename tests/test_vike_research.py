"""VIKE-EXP-1: sealed-period guards, outcome separation, book rules, weather arithmetic and portfolio limits. No network."""
from __future__ import annotations

import contextlib
import json
from datetime import date, datetime, timedelta, timezone

import polars as pl
import pytest

from appl.ingestion.http import ForbiddenRequest, ReadOnlyClient, assert_allowed
from appl.validation import vike_outcomes
from appl.vike_research import books, client as C, economics, models, planner, replay, sample, weather


def ms(*a):
    return int(datetime(*a, tzinfo=timezone.utc).timestamp() * 1000)


@pytest.mark.parametrize('lo,hi', [((2026, 10, 1), (2026, 10, 2)), ((2026, 9, 30, 23), (2026, 10, 1, 1)),
                                   ((2026, 11, 15, 23), (2026, 11, 16, 1)), ((2026, 9, 1), (2026, 12, 1))])
def test_a_window_touching_the_sealed_period_is_refused(lo, hi):
    with pytest.raises(C.ProtectedWindow):
        C.guard_window(ms(*lo), ms(*hi))


def test_windows_beside_the_sealed_period_are_allowed():
    C.guard_window(ms(2026, 9, 30), ms(2026, 10, 1))
    C.guard_window(ms(2026, 11, 16), ms(2026, 11, 17))


class Fake:
    def __init__(self, body):
        self.body, self.calls, self.max_retries = body, 0, 0
        self.bytes_downloaded, self.last_quota, self.last_notes = 10, {}, {}

    def get_json(self, url, params=None):
        self.calls += 1
        return self.body


def vike(tmp_path, body):
    fake = Fake(body)

    @contextlib.contextmanager
    def factory(label, reserve):
        yield fake
    return C.Vike('pilot', cfg=object(), state=tmp_path, transport_factory=factory), fake


SETTLEMENT = {'condition_id': '0x' + 'a' * 64, 'slug': 's', 'token_ids': ['1', '2'], 'outcomes': ['Yes', 'No'], 'question': 'q',
              'payouts': [1, 0], 'winning_outcome': 'Yes', 'winning_token_id': '1', 'resolved_ts_ms': 1, 'resolved_block': 2}


def test_outcomes_are_sealed_only_for_named_conditions_and_never_cached(tmp_path):
    other = SETTLEMENT | {'condition_id': '0x' + 'b' * 64}
    v, _ = vike(tmp_path, [SETTLEMENT, other])
    got = v.get('s', '/v1/polymarket/settlements/' + 'x', outcome_cids={SETTLEMENT['condition_id']})
    assert all('winning_outcome' not in r and 'payouts' not in r for r in got)
    sealed = [json.loads(x) for x in v.sealed.read_text().splitlines()]
    assert [r['condition_id'] for r in sealed] == [SETTLEMENT['condition_id']]
    assert not any(b'winning' in p.read_bytes() for p in v.cache.iterdir())


def test_a_settlement_request_must_name_what_may_be_kept(tmp_path):
    v, fake = vike(tmp_path, [SETTLEMENT])
    with pytest.raises(ValueError):
        v.get('s', '/v1/polymarket/settlements/bulk', {'from_ms': ms(2026, 11, 20), 'to_ms': ms(2026, 11, 21)})
    assert fake.calls == 0


def test_market_rows_lose_status_fields(tmp_path):
    v, _ = vike(tmp_path, [{'condition_id': 'c', 'slug': 's', 'closed': True, 'active': False, 'unusual': {'usd': 1}}])
    assert v.get('m', '/v1/polymarket/markets') == [{'condition_id': 'c', 'slug': 's'}]


def test_orderbook_without_ts_and_market_stats_send_nothing(tmp_path):
    v, fake = vike(tmp_path, [])
    with pytest.raises(C.ProtectedWindow):
        v.get('o', '/v1/polymarket/orderbook', {'token_id': '1'})
    with pytest.raises(C.Stop):
        v.get('s', '/v1/polymarket/market_stats', {'token_id': '1'})
    assert fake.calls == 0


def test_a_cached_answer_costs_nothing(tmp_path):
    v, fake = vike(tmp_path, [])
    v.get('m', '/v1/polymarket/markets', {'query': 'x'})
    v.get('m', '/v1/polymarket/markets', {'query': 'x'})
    assert fake.calls == 1 and v.used()[0] == 1


def test_weather_hosts_are_exact_and_get_only():
    assert_allowed('https://previous-runs-api.open-meteo.com/v1/forecast')
    assert_allowed('https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py')
    for url in ('https://api.open-meteo.com/v1/forecast', 'https://mesonet.agron.iastate.edu/cgi-bin/request/other.py',
                'https://data.vike.io/v1/account/usage'):
        with pytest.raises(ForbiddenRequest):
            assert_allowed(url)
    assert not any(hasattr(ReadOnlyClient, verb) for verb in ('post', 'put', 'delete', 'patch'))


# --- book rules ---------------------------------------------------------------------------------------------------------------
def book(at, bid, ask, size=100):
    return {'event_type': 'book', 'local_ts': at, 'seq': 1, 'bids': json.dumps([[bid, size]]), 'asks': json.dumps([[ask, size]])}


def change(at, side, price, size, bid, ask):
    return {'event_type': 'price_change', 'local_ts': at, 'seq': 2, 'side': side, 'price': price, 'size': size, 'best_bid': bid, 'best_ask': ask}


GAP = {'event_type': 'status', 'status': 'gap_start', 'local_ts': 0, 'seq': 0}
T = 10_000


def test_quote_needs_a_row_within_60_seconds_and_no_later_row():
    rows = [book(T * 1000 - 61_000, .4, .5), book(T * 1000 + 1, .8, .9)]
    assert books.quote_at(rows, T * 1000) == (None, 'stale')
    rows.insert(1, change(T * 1000 - 5_000, 'buy', .42, 5, .42, .5))
    quote, why = books.quote_at(rows, T * 1000)
    assert why == 'ok' and quote['bid'] == .42 and quote['mid'] == pytest.approx(.46)


def test_a_gap_voids_the_quote_and_the_book():
    rows = [book(T * 1000 - 5_000, .4, .5), GAP | {'local_ts': T * 1000 - 1_000}]
    assert books.quote_at(rows, T * 1000) == (None, 'voided_by_gap')
    assert books.features(rows, T * 1000) is None


def test_momentum_never_crosses_a_gap():
    rows = [book(T * 1000 - 500_000, .10, .12), GAP | {'local_ts': T * 1000 - 400_000}, book(T * 1000 - 300_000, .50, .52)]
    assert books.features(rows, T * 1000)['mom_10m'] == 0.0


def test_execution_takes_the_first_row_of_the_window_only():
    base = T * 1000
    rows = [book(base - 1_000, .4, .5), change(base + 599_000, 'buy', .41, 5, .41, .5), change(base + 610_000, 'buy', .43, 5, .43, .5),
            change(base + 620_000, 'buy', .45, 5, .45, .5)]
    assert books.execution_quote(rows, base)['bid'] == .43
    assert books.execution_quote([rows[0], rows[1]], base) is None                    # nothing in the window: no fill
    assert books.execution_quote([change(base + 610_000, 'buy', .4, 5, .4, .5)], base) is None      # no snapshot: unverified


# --- weather arithmetic -------------------------------------------------------------------------------------------------------
def test_metar_temperature_prefers_the_tenths_group():
    assert weather.metar_temperature('KLGA 211451Z 18/12 RMK T01830122') == 18.3
    assert weather.metar_temperature('KLGA 211451Z M11/M17 RMK T11171172') == -11.7
    assert weather.metar_temperature('RJTT 211500Z 12010KT 18/12 Q1013') == 18.0
    assert weather.metar_temperature('UUEE 211500Z M05/ Q1013') == -5.0
    assert weather.metar_temperature('XXXX 211500Z Q1013') is None


@pytest.mark.parametrize('value,expected', [(13.9, 14), (17.4, 17), (16.5, 17), (-1.7, -2), (-8.5, -8), (64.94, 65)])
def test_rounding_is_half_up_as_the_contract_states(value, expected):
    assert weather.round_half_up(value) == expected


def test_brackets_parse_and_partition():
    parsed = [sample.parse_bracket(x) for x in ('51forbelow', '52-53f', '54forhigher')]
    assert parsed == [(None, 51, 'f'), (52, 53, 'f'), (54, None, 'f')] and sample.partition_ok([(a, b) for a, b, _ in parsed])
    assert sample.parse_bracket('neg-2c') == (-2, -2, 'c')
    assert not sample.partition_ok([(None, 51), (53, None)])
    with pytest.raises(ValueError):
        sample.parse_bracket('rain')


def test_bracket_probabilities_of_a_partition_sum_to_one():
    dist = {'mu': 12.3, 'sigma': 1.7, 'n_sigma': 90}
    total = sum(weather.bracket_probability(dist, lo, hi)[0] for lo, hi in ((None, 9), (10, 10), (11, 11), (12, 12), (13, 13), (14, None)))
    assert total == pytest.approx(1.0, abs=2e-3)


def test_the_error_history_stops_two_days_before_the_target():
    start = date(2026, 8, 1)
    observed = {start + timedelta(days=i): 20 for i in range(60)}
    forecast = {d: (20.0, 5) for d in observed}
    target = start + timedelta(days=59)
    before = weather.predictive(observed, forecast, target, 'c')
    observed[target] = observed[target - timedelta(days=1)] = 99
    assert weather.predictive(observed, forecast, target, 'c') == before
    assert before['latest_error_day'] == str(target - timedelta(days=2))


def test_weather_values_of_the_sealed_period_are_never_requested():
    with pytest.raises(PermissionError):
        weather.fetch_iem('KLGA', date(2026, 9, 1), date(2026, 10, 2))
    with pytest.raises(PermissionError):
        weather.fetch_forecast('KLGA', (0, 0), date(2026, 11, 15), date(2026, 11, 20))


# --- outcomes and portfolios --------------------------------------------------------------------------------------------------
def test_outcomes_cannot_be_read_before_the_journal_is_frozen(tmp_cfg):
    with pytest.raises(vike_outcomes.JournalMissing):
        vike_outcomes.load(tmp_cfg)


def signal(i, event, t=0, price=0.5):
    return {'side': 'A', 'ceiling': .9, 'edge': .1, 'cid': f'c{i}', 'event_id': event, 't': t, 'category': 'weather', 'rate': 0.0,
            'price': price, 'size': 10_000.0, 'status': 'fillable'}


def test_reference_and_target50_limits():
    sigs = [signal(i, 'e1') for i in range(10)]
    positions, _ = economics.simulate(sigs, {}, 'reference')
    assert len(positions) == 5 and sum(p['cost'] for p in positions) == pytest.approx(50)
    sigs = [signal(i, f'e{i}') for i in range(30)]
    positions, _ = economics.simulate(sigs, {}, 'TARGET50')
    assert sum(p['cost'] for p in positions) == pytest.approx(500)
    assert all(p['payoff'] is None for p in positions)


def test_capital_returns_only_after_resolution():
    sigs = [signal(0, 'e0', t=0), signal(1, 'e1', t=100)]
    positions, _ = economics.simulate(sigs, {'c0': {'y': 1.0, 'resolved_ts': 200}, 'c1': {'y': 0.0, 'resolved_ts': 300}}, 'TARGET50')
    assert positions[1]['cost'] <= 0.05 * 1000 + 1e-9
    assert economics.summary(positions)['settled'] == 2


# --- delayed replay -------------------------------------------------------------------------------------------------------------
def test_replay_never_backfills_or_uses_a_late_universe():
    t = sample.decision_ts(date(2026, 12, 8))
    assert replay.classify_instant(t, t + 3_600, t - 100) == 'replay'
    assert replay.classify_instant(t, t + 3_600, t + 1) == 'missed_no_universe_snapshot_before_the_instant'
    assert replay.classify_instant(t, t + 3_600, None) == 'missed_no_universe_snapshot_before_the_instant'
    assert replay.classify_instant(t, t + 90_000, t - 100) == 'missed_older_than_24h'
    assert replay.instants_between(t, t + 659) == [] and replay.instants_between(t, t + 660) == [t]
    assert replay.next_instant(t - 3_600) == t and replay.next_instant(t - 60) == t + 86_400


def test_replay_never_holds_the_same_position_twice():
    first = replay.open_positions([signal(0, 'e0'), signal(0, 'e0')], 'reference', [], 1000.0)
    assert len(first) == 1
    assert replay.open_positions([signal(0, 'e0')], 'reference', first, 1000.0) == []


def test_event_weights_are_per_event_and_instant():
    frame = pl.DataFrame({'event_id': ['a', 'a', 'a', 'b'], 't': [1, 1, 2, 1]})
    assert models.weights(frame).tolist() == [0.5, 0.5, 1.0, 1.0]


def test_training_rows_must_have_resolved_before_the_decision():
    frame = pl.DataFrame({'t': [10, 10, 30], 'resolved_ts': [15.0, 25.0, 40.0], 'y': [1.0, 0.0, 1.0]})
    assert models.training(frame, 20).tolist() == [True, False, False]


def test_return_interval_is_the_ratio_of_sums_not_a_cost_weighted_sum():
    """Regression: the first run passed dollars where a per-dollar return was expected and printed [3.2, 6.2] around +0.09."""
    positions = [{'payoff': float(i % 2), 'price': 0.5, 'shares': 100.0, 'rate': 0.0, 'event_id': f'e{i}', 't': i, 'cid': f'c{i}'}
                 for i in range(40)]
    out = economics.summary(positions)
    lo, hi = out['return_per_dollar_95']
    assert lo <= out['base']['return_per_dollar'] <= hi and -1 <= lo and hi <= 1
    lo, hi = out['return_per_dollar_95_by_date']
    assert -1 <= lo <= out['base']['return_per_dollar'] <= hi <= 1


def test_scheduled_half_hourly_reports_count_and_irregular_specials_do_not():
    """Regression: routine :20 METARs filed as specials were dropped, so maxima came out one degree low."""
    start = datetime(2026, 11, 20, tzinfo=timezone.utc)
    routine = [(start + timedelta(hours=h, minutes=50), 5.0) for h in range(24)]
    others = [(start + timedelta(hours=h, minutes=20), 6.0) for h in range(24)] + [(start + timedelta(hours=3, minutes=37), 40.0)]
    kept = weather.scheduled_only(others, routine)
    assert len(kept) == 24 and max(v for _, v in kept) == 6.0
    assert weather.daily_max(sorted(routine + kept), 'UTC', 'c') == {date(2026, 11, 20): 6}
    assert weather.scheduled_only([(start + timedelta(hours=h, minutes=7 * h % 59), 9.0) for h in range(3)], routine) == []


def test_blend_trains_only_on_observation_dates_before_the_decision_day():
    """Regression: a same-day (Pacific) market that had already resolved entered the blend, against the registered rule."""
    day = lambda d: int(datetime(2026, 11, d, 14, tzinfo=timezone.utc).timestamp())
    n = 120
    frame = pl.DataFrame({'event_id': [f'e{i}' for i in range(n)] + ['same_day', 'test'], 't': [day(20)] * n + [day(24), day(25)],
                          'obs_date': ['2026-11-21'] * n + ['2026-11-25', '2026-11-26'],
                          'resolved_ts': [float(day(22))] * n + [float(day(25) - 3600), float(day(27))],
                          'y': [float(i % 2) for i in range(n)] + [1.0, 1.0], 'p': [0.5] * (n + 2), 'p:W1': [0.6] * (n + 2)})
    _, info = models.blend(frame)
    assert [i['train_events'] for i in info['instants'] if i['t'] == day(25)] == [n]


def test_planner_never_exceeds_the_account_or_touches_the_reserve():
    got = planner.allocate(400, {'quotes': 1000, 'metadata': 1000, 'verification_and_settlement': 1000})
    assert sum(got.values()) == 375 and got['metadata'] >= 0
    assert planner.allocate(20, {'quotes': 10}) == {'quotes': 0, 'verification_and_settlement': 0, 'metadata': 0}
    got = planner.allocate(400, {'quotes': 10, 'metadata': 200})
    assert got == {'quotes': 10, 'verification_and_settlement': 0, 'metadata': 200}
    assert planner.quote_requests([220, 40]) == 4 and planner.quote_requests([1]) == 1
    with pytest.raises(ValueError):
        planner.allocate(400, {'orders': 1})
