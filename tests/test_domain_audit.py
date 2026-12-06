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
