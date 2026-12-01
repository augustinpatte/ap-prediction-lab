import json

import pytest

from appl.em1_paper.replay import assumed_book, load_events, replay


def market():
    return {'id': 'm', 'event_id': 'e', 'end': 10000, 'category': 'politics',
            'tokens': ['111', '222'], 'outcomes': ['Yes', 'No']}


def recorded_book(ts, protocol='RECORDED-DEPTH'):
    return {'verified': True, 'protocol': protocol, 'received_at': ts, 'condition_id': 'm', 'token_id': '111',
            'source': {'dataset_id': 'synthetic', 'sha256': 'c' * 64,
                       'schema': ['token_id', 'condition_id', 'ts', 'local_ts', 'event_type', 'bids', 'asks']},
            'ts_ms': int(ts * 1000) - 5, 'local_ts_ms': int(ts * 1000), 'receipt_semantics': 'recorder_receipt_time',
            'depth_provenance': 'archive_book_reconstruction', 'reconstruction_status': 'reconstructed_complete',
            'gap_status': 'no_gap_detected', 'acceptance_evidence': {'basis': 'synthetic fixture'},
            'bids': [[.09, 1000]], 'asks': [[.1, 1000]]}


def stream(book_ts=6700, decision_ts=6400, book_protocol='REPLAY-ASSUMED', winning='111'):
    return [
        {'type': 'market', 'ts': 100, 'market': market()},
        {'type': 'decision', 'ts': decision_ts, 'market_id': 'm', 'horizon': '1h', 'due': 6400,
         'decision': {'p_hat': .5, 'se': .1, 'accepted': True, 'reason': 'awaiting_post_latency_book',
                      'side': 'A', 'token_id': '111', 'ceiling': .9}},
        {'type': 'book', 'ts': book_ts, 'market_id': 'm', 'side': 'A',
         'book': assumed_book(book_ts, .09, .1) if book_protocol == 'REPLAY-ASSUMED' else
                 recorded_book(book_ts, book_protocol)},
        {'type': 'settlement', 'ts': 10000, 'market_id': 'm', 'winning_token': winning},
    ]


def test_replay_executes_and_settles_a_recorded_decision():
    result = replay(stream(), arms=('S10-P0-T300',), evidence='L2')
    assert result['evidence_level'] == 'L2'
    report = result['reports']['S10-P0-T300']
    assert report['settled_positions'] == 1
    assert report['realized_pnl'] > 0
    assert result['executions'] == 1
    assert report['capital_utilization']['available'] is True
    assert report['capital_utilization']['peak_utilization'] > 0


def test_replay_is_deterministic():
    first = replay(stream(), arms=('S1-P0-T300',), evidence='L2')
    second = replay(stream(), arms=('S1-P0-T300',), evidence='L2')
    assert first['input_digest'] == second['input_digest']
    assert first['reports']['S1-P0-T300']['realized_pnl'] == second['reports']['S1-P0-T300']['realized_pnl']


def test_replay_refuses_a_book_from_the_future():
    events = stream()
    events[2]['book']['received_at'] = 6800
    with pytest.raises(ValueError, match='unavailable'):
        replay(events, arms=('S1-P0-T300',), evidence='L2')


def test_replay_refuses_a_decision_before_its_due_time():
    events = stream(decision_ts=6300)
    with pytest.raises(ValueError, match='precedes'):
        replay(events, arms=('S1-P0-T300',), evidence='L2')


def test_l3_requires_verified_recorded_depth():
    with pytest.raises(ValueError, match='recorded depth'):
        replay(stream(), arms=('S1-P0-T300',), evidence='L3')
    result = replay(stream(book_protocol='RECORDED-DEPTH'), arms=('S1-P0-T300',), evidence='L3')
    assert result['reports']['S1-P0-T300']['settled_positions'] == 1


def test_replay_rejects_token_side_mismatch():
    events = stream()
    events[1]['decision']['token_id'] = '222'
    with pytest.raises(ValueError, match='token'):
        replay(events, arms=('S1-P0-T300',), evidence='L2')


def test_load_events_orders_by_timestamp_and_rejects_bad_type(tmp_path):
    path = tmp_path / 'events.jsonl'
    path.write_text('\n'.join(json.dumps(event) for event in stream()) + '\n')
    events = load_events(path)
    assert [event['ts'] for event in events] == sorted(event['ts'] for event in events)
    bad = tmp_path / 'bad.jsonl'
    bad.write_text(json.dumps({'type': 'order', 'ts': 1}) + '\n')
    with pytest.raises(ValueError, match='event type'):
        load_events(bad)


def test_l3_rejects_diagnostic_protocols_and_missing_provenance():
    for protocol in ('WS-DIAGNOSTIC', 'REST-SNAPSHOT-DIAGNOSTIC'):
        with pytest.raises(ValueError, match='recorded depth'):
            replay(stream(book_protocol=protocol), arms=('S1-P0-T300',), evidence='L3')
    events = stream(book_protocol='RECORDED-DEPTH')
    del events[2]['book']['source']
    with pytest.raises(ValueError, match='source dataset'):
        replay(events, arms=('S1-P0-T300',), evidence='L3')
    events = stream(book_protocol='RECORDED-DEPTH')
    events[2]['book']['condition_id'] = None
    with pytest.raises(ValueError, match='condition identity'):
        replay(events, arms=('S1-P0-T300',), evidence='L3')


def test_malformed_event_timestamp_cannot_bypass_chronology(tmp_path):
    path = tmp_path / 'e.jsonl'
    path.write_text(json.dumps({'type': 'market', 'ts': 'NaN', 'market': market()}) + '\n')
    with pytest.raises(ValueError, match='timestamp'):
        load_events(path)
    path.write_text('{"type": "market", "ts": NaN, "market": {}}\n')
    with pytest.raises(ValueError, match='timestamp'):
        load_events(path)


def test_replay_of_supplied_decisions_is_labelled_not_em1_evidence():
    result = replay(stream(), arms=('S1-P0-T300',), evidence='L2')
    assert result['model_invoked'] is False and 'NOT EM1 evidence' in result['epistemic_status']
