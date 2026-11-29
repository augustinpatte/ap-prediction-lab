"""Configurable research resource profiles, usage accounting and cost estimates.

The profile is a maximum allowance, never a target. Cumulative network bytes and
current active storage are deliberately separate quantities: deleting local data
does not restore already consumed download budget.
"""
from __future__ import annotations

from pathlib import Path

from appl.ingestion.storage import DownloadLedger, dir_size_bytes


def _ledger_bytes(root: Path) -> int:
    path = Path(root) / "data" / "download_ledger.json"
    return DownloadLedger(path).total() if path.exists() else 0


def usage(cfg) -> dict:
    """Report cumulative download consumption and current active storage."""
    download_bytes = _ledger_bytes(cfg.root)
    storage_bytes = dir_size_bytes(cfg.path("data"))
    return {
        "profile": cfg.resource_profile_name,
        "profile_status": cfg.resource_profile.get("status"),
        "max_download_gb": cfg.budgets.max_download_gb,
        "max_storage_gb": cfg.budgets.max_storage_gb,
        "cumulative_download_bytes": download_bytes,
        "cumulative_download_gb": download_bytes / 1e9,
        "remaining_download_bytes": max(0, int(cfg.budgets.max_download_gb * 1e9) - download_bytes),
        "active_storage_bytes": storage_bytes,
        "active_storage_gb": storage_bytes / 1e9,
        "remaining_storage_bytes": max(0, int(cfg.budgets.max_storage_gb * 1e9) - storage_bytes),
        "temporary_raw_retention_days": cfg.resource_profile.get("temporary_raw_retention_days"),
        "additional_usd": cfg.resource_profile.get("additional_usd"),
        "distinction": "cumulative network consumption is not reduced by local retention cleanup",
    }


def estimate_acquisition(cfg, download_gb: float, storage_gb: float, *, purpose: str = "") -> dict:
    """Estimate whether a proposed acquisition fits the active profile.

    A request that needs more than the baseline allowance is refused until the
    owner explicitly activates the research profile. No download is started.
    """
    if not isinstance(download_gb, (int, float)) or isinstance(download_gb, bool) or download_gb < 0:
        raise ValueError("download estimate must be a nonnegative number")
    if not isinstance(storage_gb, (int, float)) or isinstance(storage_gb, bool) or storage_gb < 0:
        raise ValueError("storage estimate must be a nonnegative number")
    current = usage(cfg)
    projected_download = current["cumulative_download_bytes"] + int(download_gb * 1e9)
    projected_storage = current["active_storage_bytes"] + int(storage_gb * 1e9)
    download_ok = projected_download <= cfg.budgets.max_download_gb * 1e9
    storage_ok = projected_storage <= cfg.budgets.max_storage_gb * 1e9
    baseline = cfg.resource_profiles.get("profiles", {}).get("baseline", {})
    needs_expanded = (download_gb > baseline.get("max_download_gb", 0) or
                      storage_gb > baseline.get("max_storage_gb", 0))
    activated = cfg.resource_profile_name != "baseline"
    reason = None
    if needs_expanded and not activated:
        reason = "expanded profile is not activated; run em1-resources --activate research --confirm"
    elif not download_ok:
        reason = "projected cumulative download exceeds the active profile"
    elif not storage_ok:
        reason = "projected active storage exceeds the active profile"
    return {
        "purpose": purpose,
        "estimated_download_gb": download_gb,
        "estimated_storage_gb": storage_gb,
        "projected_cumulative_download_gb": projected_download / 1e9,
        "projected_active_storage_gb": projected_storage / 1e9,
        "download_within_profile": download_ok,
        "storage_within_profile": storage_ok,
        "requires_expanded_profile": needs_expanded,
        "expanded_profile_activated": activated,
        "allowed": reason is None,
        "reason": reason,
        "note": "Estimate only. Approval to spend a byte still requires an explicit acquisition decision.",
    }
