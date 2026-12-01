import pytest

from appl.em1_paper.settlement_planning import scan_plan


def test_short_horizon_lifetime_scan_is_bounded():
    plan = scan_plan(horizon_seconds=3600)
    assert plan['lifetime_polls'] > 0
    assert plan['targeted_polls'] <= plan['lifetime_polls']


def test_long_horizon_lifetime_scan_is_infeasible_but_targeted_scan_is_not():
    plan = scan_plan(horizon_seconds=30 * 86400, open_conditions=10)
    assert plan['lifetime_polls'] > 10000
    assert plan['targeted_polls'] < 500
    assert plan['reduction_factor'] > 100


def test_scanner_can_keep_up_with_chain_only_at_sufficient_poll_rate():
    assert scan_plan(horizon_seconds=3600)['keeps_up_with_chain_when_polled_every_minute'] is True
    assert scan_plan(horizon_seconds=3600, poll_seconds=180)['keeps_up_with_chain_when_polled_every_minute'] is False


def test_invalid_scan_configuration_fails_closed():
    with pytest.raises(ValueError):
        scan_plan(horizon_seconds=0)
    with pytest.raises(ValueError):
        scan_plan(horizon_seconds=3600, blocks_per_window=11)
