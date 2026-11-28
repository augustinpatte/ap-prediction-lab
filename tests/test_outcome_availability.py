from appl.ingestion.outcome_availability import final_time


def test_final_resolution_requires_unambiguous_record_and_timestamp():
    record = {'condition_id': 'abc', 'status': 'resolved', 'resolved_at': '2025-01-01T00:00:00Z'}
    assert final_time([record], 'abc') == 1735689600
    assert final_time([record, record], 'abc') is None
    assert final_time([{**record, 'status': 'disputed'}], 'abc') is None
    assert final_time([{**record, 'resolved_at': '2025-01-01T00:00:00'}], 'abc') is None
    assert final_time([record], 'other') is None
