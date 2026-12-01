"""Dashboard data and rendering. All fixtures are SYNTHETIC and labelled; none is written to the results directory."""
import json
import re
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

from appl.multi_strategy import amendment, dashboard, dashboard_data, runner

import ms_fixture as F

CHROME = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
needs_chrome = pytest.mark.skipif(not CHROME.exists(), reason='no local Chrome to execute the dashboard script')


@pytest.fixture(scope='module')
def settled_root(tmp_path_factory):
    return F.build_fixture_root(tmp_path_factory.mktemp('settled'), settle=True)


@pytest.fixture(scope='module')
def pending_root(tmp_path_factory):
    return F.build_fixture_root(tmp_path_factory.mktemp('pending'), settle=False)


def dom(root, tmp_path, data=None):
    data = data or F.fixture_data(root)
    page = dashboard.write(root, tmp_path / 'page.html', data=data)
    r = subprocess.run([str(CHROME), '--headless=new', '--disable-gpu', '--no-sandbox', f'--user-data-dir={tmp_path / "prof"}', '--virtual-time-budget=4000', '--dump-dom',
                        f'file://{page}'], capture_output=True, text=True, timeout=90)
    return re.sub(r'<script.*?</script>', '', r.stdout, flags=re.S)          # the rendered page, not the script source


def portfolio(data, sid, arm):
    return next(p for p in data['portfolios'] if p['strategy'] == sid and p['arm'] == arm)


# ---------------------------------------------------------------------------------------------------------------- data
def test_zero_position_portfolio_holds_cash_and_has_no_performance_numbers(settled_root):
    p = portfolio(F.fixture_data(settled_root), 'B1-FAV-BENCH', runner.TARGET_ARM)
    m = p['m']
    assert m['acquisitions'] == 0 and m['available_cash'] == 1000. and m['cost_basis_equity'] == 1000.
    assert m['net_realized_pnl'] is None and m['return_on_initial_capital'] is None and m['win_rate'] is None      # N/A, never 0
    assert m['economic_results'].startswith('UNAVAILABLE') and m['drawdown'] is None or m['drawdown']['value'] == 0


def test_pending_results_are_none_and_positions_stay_committed(pending_root):
    data = F.fixture_data(pending_root)
    p = portfolio(data, 'CAL70-24H', runner.TARGET_ARM)['m']
    assert p['acquisitions'] == 10 and p['settled_positions'] == 0 and p['pending_positions'] == 10
    assert p['net_realized_pnl'] is None and p['return_on_initial_capital'] is None and p['economic_results'].startswith('PENDING')
    assert p['committed_acquisition_cost'] == pytest.approx(500.) and p['available_cash'] == pytest.approx(500.)
    assert all(r['status'] == 'PENDING' for r in portfolio(data, 'CAL70-24H', runner.TARGET_ARM)['positions'] if r['status'] != 'REJECTED')
    assert data['meta']['status'] == 'INCOMPLETE'


def test_winning_and_losing_positions_are_both_present_with_consistent_totals(settled_root):
    p = portfolio(F.fixture_data(settled_root), 'CAL70-24H', runner.REFERENCE_ARM)
    rows = p['positions']
    won = [r for r in rows if r['status'] == 'WON']
    lost = [r for r in rows if r['status'] == 'LOST']
    assert won and lost and len(won) + len(lost) == p['m']['settled_positions']
    assert sum(r['pnl'] for r in rows if r['pnl'] is not None) == pytest.approx(p['m']['net_realized_pnl'])
    assert p['m']['wins'] == len(won) and p['m']['mean_losing_position'] < 0 < p['m']['mean_winning_position']
    for r in won + lost:
        assert r['payout'] is not None and r['settlement_ts'] >= r['acquisition_ts'] and r['holding_seconds'] >= 0
        assert r['pnl'] == pytest.approx(r['payout'] - r['cost'])
    assert p['m']['winners_needed_to_offset_one_loser'] == pytest.approx(-p['m']['mean_losing_position'] / p['m']['mean_winning_position'])


def test_cost_basis_equity_series_ends_at_the_ledger_equity(settled_root):
    for r in F.fixture_data(settled_root)['portfolios']:
        if r.get('m') and r['m']['acquisitions']:
            assert r['series'][-1]['equity'] == pytest.approx(r['m']['cost_basis_equity'])
            assert all(pt['cash'] >= -1e-9 for pt in r['series'])


def test_unbuilt_portfolios_are_pending_never_filled_with_placeholder_numbers(tmp_path):
    root = tmp_path / 'r'
    F.copy_registration(root)
    amendment.write(root)
    data = dashboard_data.build(root)
    assert data['meta']['data_kind'] == 'RECORDED' and data['meta']['status'] == 'INCOMPLETE'
    assert all('m' not in p and p['state'] == 'PENDING' for p in data['portfolios'])
    assert {p['group'] for p in data['portfolios']} == {'REFERENCE', 'TARGET50', 'EM1-RESEARCH', 'STAGE-B'}
    assert len([p for p in data['portfolios'] if p['group'] == 'TARGET50']) == len(data['strategies'])        # one TARGET50 portfolio per strategy
    assert data['stages'][0]['status'] in ('NOT STARTED', 'IN PROGRESS') and data['stages'][-1]['status'] == 'PENDING'
    assert 'reachability' in data['strategies']['FAV90'] and 'cannot qualify' in data['strategies']['FAV98']['reachability']


def test_experiment_is_never_complete_while_settlement_or_positions_are_pending():
    lookup = {'pool': 4, 'looked_up': 4, 'remaining': 0}
    manifest = {'markets_eligible': 4, 'candidate_decisions': 10}
    ledgers = {'journals_verified_unchanged_utc': 'x', 'portfolios': {'S': {runner.REFERENCE_ARM: {'pending_positions': 2}, runner.TARGET_ARM: {'pending_positions': 0}}}}
    done = {'verified': 3, 'pending': {}, 'stopped': None, 'to_fetch_or_apply': 0}
    st = dashboard_data._stage_status(None, None, lookup, manifest, ledgers, done, {'x': 1})
    assert st[4]['status'] == 'IN PROGRESS'                                   # a pending position keeps settlement open
    ledgers['portfolios']['S'][runner.REFERENCE_ARM]['pending_positions'] = 0
    st = dashboard_data._stage_status(None, None, lookup, manifest, ledgers, done, {'x': 1})
    assert [s['status'] for s in st] == ['COMPLETE'] * 6
    st = dashboard_data._stage_status(None, None, lookup, manifest, ledgers, {'verified': 1, 'pending': {}, 'stopped': 'quota', 'to_fetch_or_apply': 5}, {'x': 1})
    assert st[4]['status'] == 'IN PROGRESS' and st[5]['status'] != 'COMPLETE'


def test_synthetic_fixture_can_never_be_written_into_the_results_directory(settled_root, tmp_path):
    root = tmp_path / 'r2'
    shutil.copytree(settled_root, root)
    data = F.fixture_data(root)
    assert data['meta']['data_kind'] == 'SYNTHETIC-FIXTURE'
    with pytest.raises(SystemExit, match='never be written into the results directory'):
        dashboard.write(root, data=data)
    dashboard.write(root, tmp_path / 'elsewhere.html', data=data)


# ------------------------------------------------------------------------------------------------------- safety of the file
def test_dashboard_makes_no_network_request_and_loads_no_external_asset(settled_root, tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError('network access attempted')
    monkeypatch.setattr(socket.socket, 'connect', refuse)
    page = dashboard.write(settled_root, tmp_path / 'p.html', data=F.fixture_data(settled_root)).read_text()
    assert "default-src 'none'" in page                                       # the browser itself forbids any request
    for banned in ('<link', '<script src', 'fetch(', 'XMLHttpRequest', 'WebSocket', 'sendBeacon', '@import', 'http://', 'https://'):
        assert banned not in page, banned


def test_embedded_data_cannot_break_out_of_the_script_element(tmp_path):
    data = {'meta': {'x': '</script><script>alert(1)</script>'}}
    blob = dashboard.render(data)
    assert '</script><script>alert' not in blob and '\\u003c/script' in blob


def test_no_credential_or_private_configuration_in_the_dataset(settled_root):
    text = json.dumps(F.fixture_data(settled_root), default=str)
    for needle in ('VIKE_API_KEY', 'POLYGON_RPC_URL', 'api_key', 'alchemy', '.env'):
        assert needle not in text


def test_script_is_syntactically_valid_javascript(tmp_path):
    node = shutil.which('node')
    if not node:
        pytest.skip('node not installed')
    html = dashboard.TEMPLATE.read_text()
    js = re.findall(r'<script>(.*?)</script>', html, flags=re.S)[-1]
    f = tmp_path / 'd.js'
    f.write_text(js)
    r = subprocess.run([node, '--check', str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ------------------------------------------------------------------------------- rendering in a real browser engine
@needs_chrome
def test_rendered_page_labels_synthetic_fixture_and_shows_pending_and_na(pending_root, tmp_path):
    out = dom(pending_root, tmp_path)
    assert 'SYNTHETIC TEST FIXTURE' in out and 'Data kind: RECORDED' not in out
    assert 'PENDING' in out and 'N/A' in out
    for section in ('id="overview"', 'id="progress"', 'id="leaderboard"', 'id="detail"', 'id="charts"', 'id="capital"', 'id="risk"', 'id="limits"'):
        assert section in out


@needs_chrome
def test_rendered_numbers_equal_the_ledger_numbers(settled_root, tmp_path):
    data = F.fixture_data(settled_root)
    m = portfolio(data, 'CAL70-24H', runner.REFERENCE_ARM)['m']
    out = dom(settled_root, tmp_path, data)
    net = f"-${abs(m['net_realized_pnl']):,.2f}" if m['net_realized_pnl'] < 0 else f"${m['net_realized_pnl']:,.2f}"
    assert net in out
    assert f"{m['win_rate'] * 100:.2f}%" in out
    assert f"${m['cost_basis_equity']:,.2f}" in out
    assert out.count('<svg') >= 9                                              # the nine charts were drawn


@needs_chrome
def test_missing_risk_marks_do_not_stop_the_page_from_rendering(settled_root, tmp_path):
    data = F.fixture_data(settled_root)
    for p in data['portfolios']:
        m = p.get('m')
        if m:
            m['drawdown'] = None
            m['utilization_acquisition_window'] = None
            m['utilization_through_observation_end'] = None
            m['max_exposure'] = {'position': None, 'event_simultaneous': None, 'condition_simultaneous': None, 'related_group': None, 'related_group_note': 'n/a'}
            m['profit_concentration'] = {'share_of_net_profit': None, 'net_excluding_top5_clusters': None, 'clusters_settled': 0}
            m['breakeven_win_frequency'] = None
            p['series'] = []
    out = dom(settled_root, tmp_path, data)
    assert 'id="risk"' in out and 'id="limits"' in out                         # the script ran to the last section
    assert 'No portfolio in this view has a ledger yet' in out


@needs_chrome
def test_every_strategy_has_a_reachable_detail_view_with_the_registered_rule(settled_root, tmp_path):
    out = dom(settled_root, tmp_path)
    for sid in ('EM1', 'CAL60-30D', 'FAV98', 'C5-HIER-1H', 'B1-FAV-BENCH'):
        assert f'<option>{sid}</option>' in out or f'<option selected="">{sid}</option>' in out
    assert 'Registered decision rule' in out and 'Allocation rule' in out
