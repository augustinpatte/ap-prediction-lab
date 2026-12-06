import pytest
from appl.domain_research import audit_existing as ae


def test_region_edges():
    assert ae.region_of(0.0) == 0
    assert ae.region_of(0.10) == 1
    assert ae.region_of(0.55) == 4
    assert ae.region_of(0.98) == 8
    assert ae.region_of(1.0) == 8
    with pytest.raises(ValueError):
        ae.region_of(1.2)


def test_bootstrap_needs_enough_clusters_and_is_deterministic():
    assert ae._bootstrap_ratio([(1.0, 10.0)] * 5) is None
    rows = [(float(i % 3 - 1), 10.0) for i in range(30)]
    assert ae._bootstrap_ratio(rows) == ae._bootstrap_ratio(rows)


def test_dashboard_domain_view_is_absent_without_the_report_and_aggregate_only_with_it(tmp_path):
    import json
    from appl.multi_strategy import dashboard_data as dd
    assert dd.domain_view(tmp_path) is None
    d = tmp_path / dd.DOMAIN_DIR
    d.mkdir(parents=True)
    cell = {k: None for k in dd.DOMAIN_KEYS} | {'acquisitions': 3, 'market': '0xsecret'}
    (d / 'existing_results_by_category.json').write_text(json.dumps({
        'label': 'x', 'availability_of_usable_decisions': {}, 'verified_outcome_coverage': {},
        'strategies': {'EM1': {'S1-P0-T600': {'frozen': {'by_category': {'politics': cell}}}}}}))
    v = dd.domain_view(tmp_path)
    got = v['cells']['politics']['S1-P0-T600|frozen']['EM1']
    assert got['acquisitions'] == 3 and 'market' not in got
    assert v['coverage'] is None
