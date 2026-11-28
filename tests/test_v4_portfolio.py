"""Regression for simultaneous positions competing for the same cash."""
import importlib.util
from pathlib import Path
import pytest

spec = importlib.util.spec_from_file_location('v4_retrospective', Path(__file__).resolve().parents[1] / 'scripts/v4_em1_retrospective.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_portfolio_never_spends_committed_cash_twice():
    positions = [dict(y=1, closed_ts=1000, entry_grid_ts=100, market_id=f'm{i}', horizon='1h',
                      assumed_ask=.5, fee=.0125, event_id=f'e{i}', side='A', reference=.49)
                 for i in range(120)]
    result = module.portfolio(positions, 500)
    assert result['executed'] == 97
    assert result['refused']['cash'] == 23
    assert result['max_concurrent_positions'] == 97
    assert result['final_cash'] == pytest.approx(500 + 97 * (10 - 5.125))
    assert min(p['cash'] for p in result['daily_curve']) >= 0
