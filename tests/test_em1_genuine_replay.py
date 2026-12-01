"""Genuine frozen-model replay and the strict L3 contract, on a SYNTHETIC archive in the real l1_quotes schema.

The synthetic archive proves the plumbing. It is never EM1 evidence.
"""
import json
from pathlib import Path

import polars as pl
import pytest

from appl.entry_models.em1 import Bundle
from appl.em1_paper import genuine
from appl.em1_paper.engine import Engine, HORIZONS, make_arms
from appl.em1_paper.genuine import QuoteTable, Source
from appl.em1_paper.l3 import l3_errors

DAY0 = 1_800_000_000          # arbitrary epoch second; the archive day starts here
END = DAY0 + 90_000           # market end: 24h horizon falls inside the data window
SRC = Source('synthetic-l1', 'a' * 64, provider='synthetic')
A, B, COND = '111', '222', '0x' + 'ab' * 32


@pytest.fixture(scope='module')
def bundle():
    manifest = json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    return Bundle.from_state(manifest['body']['entry_model'])


def mk_market(end=END, id=COND, event='ev1', tokens=(A, B), category='politics'):
    return {'id': id, 'event_id': event, 'end': end, 'category': category, 'tokens': list(tokens), 'outcomes': ['o0', 'o1']}


def rows(token, spec, cond=COND):
    """spec: list of (local_ts_seconds, bid, ask, bid_size, ask_size)."""
    return [{'token_id': token, 'condition_id': cond, 'ts': int(t * 1000) - 20, 'local_ts': int(t * 1000),
             'bid': b, 'ask': a, 'bid_size': bs, 'ask_size': asz} for t, b, a, bs, asz in spec]


def frame(*groups):
    data = [r for g in groups for r in g]
    return pl.DataFrame(data, schema={'token_id': pl.Utf8, 'condition_id': pl.Utf8, 'ts': pl.Int64, 'local_ts': pl.Int64,
                                      'bid': pl.Float64, 'ask': pl.Float64, 'bid_size': pl.Float64, 'ask_size': pl.Float64})


def steady(token, bid, ask, start=DAY0, stop=END, step=20, size=500.):
    return rows(token, [(t, bid, ask, size, size) for t in range(start, stop, step)])


def table(*groups):
    return QuoteTable.from_frame(frame(*groups), SRC)


def run(markets, tbl, bundle, arms=('S1-P0-T300', 'S1-P0-T600'), **kw):
    return genuine.run(markets, tbl, bundle, arms=arms, horizons=kw.pop('horizons', ['24h']), **kw)


def test_decisions_come_from_the_frozen_model_not_the_caller(bundle, monkeypatch):
    calls = []
    model = bundle.models['24h']
    original = model.predict
    monkeypatch.setattr(model, 'predict', lambda d: calls.append(float(d['p'][0])) or original(d))
    tbl = table(steady(A, .54, .55), steady(B, .09, .10))
    engine, counts = run([mk_market()], tbl, bundle)
    decision = json.loads(engine.db.execute("SELECT payload FROM decisions WHERE arm='S1-P0-T600'").fetchone()[0])
    assert calls and calls[0] == pytest.approx(.545)             # reference = recorded midpoint of the first token
    assert decision['configuration'] == genuine.CONFIGURATION_R1
    assert decision['p_hat'] == pytest.approx(float(original(pl.DataFrame({'p': [.545], 'category': ['politics']}))[0][0]))
    assert decision['accepted'] and decision['side'] == 'B' and decision['token_id'] == B
    assert decision['ceiling'] is not None and decision['se'] > 0
    assert engine.research_mode
    engine.close()


def test_research_mode_refuses_injected_decisions(bundle):
    tbl = table(steady(A, .54, .55), steady(B, .09, .10))
    engine, _ = run([mk_market()], tbl, bundle)
    with pytest.raises(ValueError, match='research mode'):
        engine.record_decision(COND, '24h', END - 86400, {'p_hat': .6, 'se': .1, 'accepted': True, 'reason': 'x',
                                                          'decision_ts': END - 86400, 'side': 'A', 'token_id': A})
    engine.close()


def test_only_scheduled_horizons_are_decided_and_wrong_horizon_is_not_invented(bundle):
    tbl = table(steady(A, .54, .55), steady(B, .09, .10))
    engine, counts = genuine.run([mk_market()], tbl, bundle, arms=('S1-P0-T300',), horizons=list(HORIZONS))
    got = {r[0] for r in engine.db.execute('SELECT horizon FROM decisions')}
    # data spans 25h before the end: only 24h, 6h and 1h have a decision time inside it
    assert got == {'24h', '6h', '1h'}
    assert counts['scheduled'] == 7
    engine.close()


def test_future_rows_never_enter_the_decision(bundle):
    due = END - 86400
    a = steady(A, .54, .55, stop=int(due) + 1) + rows(A, [(due + 5, .30, .31, 500, 500)])   # a row AFTER the decision
    tbl = table(a + steady(A, .30, .31, start=int(due) + 6, stop=END), steady(B, .09, .10))
    engine, _ = run([mk_market()], tbl, bundle)
    d = json.loads(engine.db.execute("SELECT payload FROM decisions WHERE arm='S1-P0-T300'").fetchone()[0])
    assert d['reference']['value'] == pytest.approx(.545)
    assert d['reference']['received_at'] <= due
    engine.close()


def test_first_valid_unfavorable_book_is_used_never_a_later_favorable_one(bundle):
    due = END - 86400
    t0 = due + 300
    b = steady(B, .09, .10, stop=int(t0)) + rows(B, [(t0 + 5, .59, .60, 500, 500),     # first row in window: ask above the ceiling
                                                  (t0 + 20, .09, .10, 500, 500)]) + steady(B, .09, .10, start=int(t0) + 40)
    tbl = table(steady(A, .54, .55), b)
    engine, _ = run([mk_market()], tbl, bundle)
    e = json.loads(engine.db.execute("SELECT payload FROM executions WHERE id='S1-P0-T300:%s:24h'" % COND).fetchone()[0])
    assert not e['executed'] and e['observed_ask'] == pytest.approx(.60)
    assert 'ceiling' in json.dumps(e) or e['reason'] in ('insufficient_depth_or_budget', 'no_valid_post_latency_book')
    assert engine.db.execute("SELECT count(*) FROM positions WHERE arm='S1-P0-T300'").fetchone()[0] == 0
    engine.close()


def test_missing_execution_window_is_missing_evidence_not_a_substitute(bundle):
    due = END - 86400
    t0 = due + 300
    gap_b = steady(B, .09, .10, stop=int(t0) - 10) + steady(B, .09, .10, start=int(t0) + 120)   # nothing in [t0, t0+60]
    tbl = table(steady(A, .54, .55), gap_b)
    engine, _ = run([mk_market()], tbl, bundle)
    e = json.loads(engine.db.execute("SELECT payload FROM executions WHERE id='S1-P0-T300:%s:24h'" % COND).fetchone()[0])
    assert not e['executed'] and e['reason'] == 'no_valid_post_latency_book'
    engine.close()


def test_recorded_size_limits_the_fill(bundle):
    tbl = table(steady(A, .54, .55), steady(B, .09, .10, size=7.))      # only 7 shares at the best ask; $10 would buy 100
    engine, _ = run([mk_market()], tbl, bundle)
    e = json.loads(engine.db.execute("SELECT payload FROM executions WHERE id='S1-P0-T600:%s:24h'" % COND).fetchone()[0])
    assert e['executed'] and e['shares'] == pytest.approx(7.) and e['levels'] == [[.10, 7.]]
    tbl = table(steady(A, .54, .55), steady(B, .09, .10, size=3.))      # under the 5-share minimum: refused
    engine2, _ = run([mk_market()], tbl, bundle)
    e = json.loads(engine2.db.execute("SELECT payload FROM executions WHERE id='S1-P0-T600:%s:24h'" % COND).fetchone()[0])
    assert not e['executed'] and e['reason'] == 'insufficient_depth_or_budget'
    engine.close(); engine2.close()


def test_portfolios_share_the_same_observation(bundle):
    tbl = table(steady(A, .54, .55), steady(B, .09, .10))
    engine, _ = run([mk_market()], tbl, bundle, arms=('S1-P0-T600', 'S1-P1-T600', 'S1-P2R-T600'))
    ids = {json.loads(r[0])['observation_id'] for r in engine.db.execute('SELECT payload FROM executions')}
    assert len(ids) == 1 and next(iter(ids)).startswith(B + ':')
    engine.close()


def test_event_cap_binds_across_markets_of_one_event(bundle):
    markets, groups = [], []
    for i in range(8):
        cond = '0x' + f'{i + 1:02x}' * 32
        a, b = f'a{i}', f'b{i}'
        markets.append(mk_market(id=cond, tokens=(a, b)))
        groups += [steady(a, .54, .55) and [dict(r, condition_id=cond) for r in steady(a, .54, .55)],
                   [dict(r, condition_id=cond) for r in steady(b, .09, .10)]]
    tbl = table(*groups)
    engine, _ = run(markets, tbl, bundle, arms=('S5-P2R-T300',))      # $50 stake against a $50 cap
    positions = [json.loads(r[0]) for r in engine.db.execute('SELECT payload FROM positions')]
    assert sum(p['total_acquisition_cost'] for p in positions) <= 50 + 1e-6
    reasons = {json.loads(r[0])['reason'] for r in engine.db.execute('SELECT payload FROM executions')}
    assert 'event_cap' in reasons
    engine.close()


# ---------------------------------------------------------------- strict L3 contract

def good_book(**over):
    book = {'verified': True, 'protocol': 'RECORDED-TOP-OF-BOOK', 'condition_id': COND, 'token_id': A,
            'source': SRC.as_dict(), 'ts_ms': 1_000_000, 'local_ts_ms': 1_000_020, 'received_at': 1000.02,
            'receipt_semantics': 'recorder_receipt_time', 'depth_provenance': 'archive_top_of_book_row',
            'reconstruction_status': 'derived_by_provider', 'gap_status': 'no_gap_detected',
            'acceptance_evidence': {'basis': 'two_sided_quote_in_archive'},
            'bids': [[.4, 10.]], 'asks': [[.5, 10.]]}
    book.update(over)
    return book


def errs(book, clock=2000.):
    return l3_errors(book, market_id=COND, token_id=A, expected_side_token=A, replay_clock=clock)


def test_a_complete_book_passes_and_each_defect_is_named():
    assert errs(good_book()) == []
    cases = {
        'condition': good_book(condition_id=None), 'wrong condition': good_book(condition_id='0x' + 'cd' * 32),
        'token': good_book(token_id=None), 'wrong token': good_book(token_id='999'),
        'digest': good_book(source={'dataset_id': 'x', 'schema': list(genuine.L1_SCHEMA)}),
        'schema': good_book(source={'dataset_id': 'x', 'sha256': 'b' * 64, 'schema': ['token_id']}),
        'timestamp': good_book(ts_ms='soon'), 'nan timestamp': good_book(local_ts_ms=float('nan')),
        'receipt mismatch': good_book(received_at=1500.),
        'semantics': good_book(receipt_semantics=None), 'future': good_book(received_at=5000., local_ts_ms=5_000_000),
        'depth provenance': good_book(depth_provenance=None), 'reconstruction': good_book(reconstruction_status='failed'),
        'gap': good_book(gap_status='gap_detected'), 'acceptance': good_book(acceptance_evidence=None),
        'crossed': good_book(bids=[[.6, 10.]], asks=[[.5, 10.]]), 'locked': good_book(bids=[[.5, 10.]], asks=[[.5, 10.]]),
        'nan price': good_book(asks=[[float('nan'), 10.]]), 'inf qty': good_book(asks=[[.5, float('inf')]]),
        'zero qty': good_book(asks=[[.5, 0.]]), 'bool qty': good_book(asks=[[.5, True]]),
        'duplicate level': good_book(asks=[[.5, 10.], [.5, 5.]]), 'deeper level crosses': good_book(asks=[[.5, 10.], [.35, 5.]]), 'out of range deeper': good_book(bids=[[.4, 10.], [-.1, 1.]]),
        'synthetic': good_book(synthetic=True), 'assumed': good_book(assumed=True),
        'ws diagnostic': good_book(protocol='WS-DIAGNOSTIC'), 'rest diagnostic': good_book(protocol='REST-SNAPSHOT-DIAGNOSTIC'),
        'unknown protocol': good_book(protocol='REPLAY-ASSUMED'),
    }
    for name, book in cases.items():
        assert errs(book), f'{name} should be rejected'


def test_ws_diagnostic_is_never_verified_depth_even_with_verified_flag():
    book = good_book(protocol='WS-DIAGNOSTIC', verified=True)
    assert 'diagnostic protocol' in errs(book)[0]


def test_missing_condition_or_token_in_the_archive_row_is_refused():
    tbl = table(steady(A, .54, .55))
    book, errors = tbl.book(A, 0, '0x' + 'ee' * 32, 1e12)
    assert book is None and any('condition' in e for e in errors)


def test_engineering_replay_keeps_synthetic_books_in_a_separate_mode():
    from appl.em1_paper.replay import assumed_book
    book = assumed_book(100., .4, .5)
    assert book['protocol'] == 'REPLAY-ASSUMED' and errs(book)         # never L3 evidence


def test_state_in_force_sensitivity_fills_where_the_strict_rule_has_no_row(bundle):
    due = END - 86400
    t0 = due + 300
    quiet_b = steady(B, .09, .10, stop=int(t0) - 100) + steady(B, .09, .10, start=int(t0) + 500)   # nothing in [t0, t0+60]
    tbl = table(steady(A, .54, .55), quiet_b)
    strict, _ = run([mk_market()], tbl, bundle)
    e = json.loads(strict.db.execute("SELECT payload FROM executions WHERE id='S1-P0-T300:%s:24h'" % COND).fetchone()[0])
    assert not e['executed'] and e['reason'] == 'no_valid_post_latency_book'
    loose, _ = genuine.run([mk_market()], tbl, bundle, arms=('S1-P0-T300',), horizons=['24h'], exec_mode='state_in_force')
    e2 = json.loads(loose.db.execute("SELECT payload FROM executions").fetchone()[0])
    assert e2['executed'] and e2['observation_mode'] == 'state_in_force'
    assert e2['execution_observed_ts'] == pytest.approx(t0)             # decision + latency, not a later row
    strict.close(); loose.close()


def test_strict_mode_is_the_default_and_labelled(bundle):
    tbl = table(steady(A, .54, .55), steady(B, .09, .10))
    engine, _ = run([mk_market()], tbl, bundle)
    e = json.loads(engine.db.execute("SELECT payload FROM executions WHERE id='S1-P0-T300:%s:24h'" % COND).fetchone()[0])
    assert e['observation_mode'] == 'first_row_in_window'
    engine.close()
