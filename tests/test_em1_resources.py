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
