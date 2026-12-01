import json

import pytest

from appl.config import Config
from appl.em1_paper.resources import estimate_acquisition, usage


def test_default_profile_preserves_original_five_gigabyte_budget(tmp_cfg):
    assert tmp_cfg.resource_profile_name == "baseline"
    assert tmp_cfg.budgets.max_download_gb == 5.0
    assert tmp_cfg.budgets.max_storage_gb == 5.0
    assert tmp_cfg.resource_profile["temporary_raw_retention_days"] is None
    assert usage(tmp_cfg)["profile"] == "baseline"


def test_research_profile_requires_explicit_confirmation(tmp_cfg):
    with pytest.raises(ValueError, match="explicit confirmation"):
        tmp_cfg.activate_resource_profile("research", confirm=False)
    assert not tmp_cfg.path("data", "resource_profile.json").exists()


def test_activation_changes_limits_without_resetting_download_ledger(tmp_cfg):
    ledger = tmp_cfg.path("data", "download_ledger.json")
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(json.dumps({"entries": [{"unix": 1, "label": "prior", "bytes": 1234, "note": ""}]}))
    before = ledger.read_bytes()
    record = tmp_cfg.activate_resource_profile("research", confirm=True)
    assert record["profile"] == "research" and record["max_download_gb"] == 50.0
    assert ledger.read_bytes() == before
    reloaded = Config(tmp_cfg.root)
    assert reloaded.resource_profile_name == "research"
    assert reloaded.budgets.max_download_gb == 50.0
    assert reloaded.budgets.max_storage_gb == 10.0
    assert reloaded.resource_profile["temporary_raw_retention_days"] == 30
    assert usage(reloaded)["cumulative_download_bytes"] == 1234


def test_estimate_refuses_expanded_acquisition_before_activation(tmp_cfg):
    result = estimate_acquisition(tmp_cfg, download_gb=6, storage_gb=1)
    assert not result["allowed"]
    assert result["requires_expanded_profile"] and not result["expanded_profile_activated"]
    assert "not activated" in result["reason"]


def test_estimate_distinguishes_download_from_storage_after_activation(tmp_cfg):
    tmp_cfg.activate_resource_profile("research", confirm=True)
    reloaded = Config(tmp_cfg.root)
    result = estimate_acquisition(reloaded, download_gb=6, storage_gb=1)
    assert result["allowed"]
    assert result["projected_cumulative_download_gb"] == pytest.approx(6)
    assert result["projected_active_storage_gb"] >= 1
    too_much = estimate_acquisition(reloaded, download_gb=51, storage_gb=1)
    assert not too_much["allowed"] and "download" in too_much["reason"]


def test_invalid_activation_record_fails_closed(tmp_cfg):
    path = tmp_cfg.path("data", "resource_profile.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    with pytest.raises(ValueError, match="activation record"):
        Config(tmp_cfg.root)


def test_daily_cap_is_enforced_under_the_ledger_lock_and_cumulative_total_is_kept(tmp_path):
    from appl.ingestion.storage import BudgetExceeded, DownloadLedger
    ledger = DownloadLedger(tmp_path / 'ledger.json')
    first = ledger.reserve('a', 600, 1.0, daily_cap_bytes=1000)
    with pytest.raises(BudgetExceeded, match='daily'):
        ledger.reserve('b', 600, 1.0, daily_cap_bytes=1000)
    ledger.finalize_reservation(first, 100)           # releasing unused bytes lowers today's count, never the history
    assert ledger.reserve('c', 600, 1.0, daily_cap_bytes=1000)
    assert ledger.total() == 600 + (100 - 600) + 600   # the original reservation entry is retained, not deleted


def test_yesterdays_bytes_do_not_count_toward_todays_cap_but_do_count_cumulatively(tmp_path):
    import time
    from appl.ingestion.storage import BudgetExceeded, DownloadLedger
    ledger = DownloadLedger(tmp_path / 'ledger.json')
    ledger.add('old', 900)
    data = json.loads((tmp_path / 'ledger.json').read_text())
    data['entries'][0]['unix'] = int(time.time()) - 2 * 86400
    (tmp_path / 'ledger.json').write_text(json.dumps(data))
    ledger = DownloadLedger(tmp_path / 'ledger.json')
    assert ledger.day_total() == 0 and ledger.total() == 900
    assert ledger.reserve('today', 800, 1.0, daily_cap_bytes=1000)
    with pytest.raises(BudgetExceeded):
        ledger.reserve('too much', 300, 1.0, daily_cap_bytes=1000)


def test_concurrent_reservations_cannot_jointly_exceed_the_daily_cap(tmp_path):
    import threading
    from appl.ingestion.storage import BudgetExceeded, DownloadLedger
    path = tmp_path / 'ledger.json'
    outcomes = []
    def worker():
        try:
            DownloadLedger(path).reserve('w', 300, 1.0, daily_cap_bytes=1000)
            outcomes.append('ok')
        except BudgetExceeded:
            outcomes.append('refused')
    threads = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert outcomes.count('ok') == 3 and outcomes.count('refused') == 5     # 3 x 300 <= 1000 < 4 x 300


def test_session_cap_refuses_an_oversized_reservation_before_any_request(tmp_cfg):
    from appl.ingestion import vike
    from appl.ingestion.storage import BudgetExceeded
    tmp_cfg.resource_profile['session_download_cap_gb'] = 0.001
    with pytest.raises(BudgetExceeded, match='per-session'):
        with vike.accounted_client(tmp_cfg, 'too big', 5_000_000):
            pass


def test_accounted_client_reconciles_actual_bytes_into_the_ledger(tmp_cfg):
    from appl.ingestion import vike
    from appl.ingestion.storage import DownloadLedger
    tmp_cfg.resource_profile['session_download_cap_gb'] = 1.0
    with vike.accounted_client(tmp_cfg, 'probe', 1_000_000) as client:
        client.bytes_downloaded = 1234
    ledger = DownloadLedger(tmp_cfg.path('data', 'download_ledger.json'))
    assert ledger.total() == 1234                    # reservation 1,000,000 reconciled down to the measured 1,234

