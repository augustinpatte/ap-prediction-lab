"""Configuration loading with schema validation."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator


def project_root() -> Path:
    env = os.environ.get("APPL_ROOT")
    return Path(env).resolve() if env else Path(__file__).resolve().parents[2]


class Budgets(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_storage_gb: float = Field(gt=0)
    max_download_gb: float = Field(gt=0)
    max_experiments: int = Field(gt=0, le=1000)
    max_workers: int = Field(gt=0)
    max_runtime_minutes: int = Field(gt=0)


class ExecutionBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latency_seconds: float = Field(gt=0)
    max_wait_seconds: float = Field(gt=0)
    max_spread: float = Field(gt=0, le=1)
    limit_offset: float = Field(ge=0, le=1)
    reference_stake_usd: float = Field(gt=0)
    min_shares: float = Field(ge=0)
    liquidity_factor: float = Field(gt=0, le=1)
    book_levels: int = Field(gt=0)
    fee_multiplier: float = Field(ge=0)


class ExecutionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unknown keys (e.g. credentials) are an error
    mode: str
    base: ExecutionBase
    latency_scenarios_seconds: list[float]
    fee_multiplier_scenarios: list[float]
    liquidity_scenarios: list[float]
    fee_rates: dict[str, float]
    no_book: dict[str, float]

    @field_validator("mode")
    @classmethod
    def only_simulated(cls, v: str) -> str:
        if v != "simulated":
            raise ValueError("Only simulated execution exists. Real-money execution is not authorized.")
        return v


class Config:
    def __init__(self, root: Path | None = None):
        self.root = root or project_root()
        c = self.root / "config"
        self.research = yaml.safe_load((c / "research.yaml").read_text())
        self.resource_profiles = yaml.safe_load((c / "resource_profiles.yaml").read_text())
        self.resource_profile_name, self.resource_profile = self._select_resource_profile()
        budget_values = dict(self.research["budgets"])
        budget_values["max_download_gb"] = self.resource_profile["max_download_gb"]
        budget_values["max_storage_gb"] = self.resource_profile["max_storage_gb"]
        self.budgets = Budgets(**budget_values)
        self.execution = ExecutionConfig(**yaml.safe_load((c / "execution.yaml").read_text()))
        self.risk = yaml.safe_load((c / "risk.yaml").read_text())
        self.sources = yaml.safe_load((c / "data_sources.yaml").read_text())
        self.prereg = yaml.safe_load((c / "preregistration.yaml").read_text())
        v2 = c / "preregistration_v2.yaml"
        self.prereg_v2 = yaml.safe_load(v2.read_text()) if v2.exists() else {}
        self.prereg_v2_hash = hashlib.sha256(v2.read_bytes()).hexdigest()[:16] if v2.exists() else None
        v3 = c / "preregistration_v3.yaml"
        self.prereg_v3 = yaml.safe_load(v3.read_text()) if v3.exists() else {}
        self.prereg_v3_hash = hashlib.sha256(v3.read_bytes()).hexdigest()[:16] if v3.exists() else None
        self.seed = int(self.research["seed"])

    def _select_resource_profile(self):
        """Default to the original budget; activate the research profile only on request."""
        profiles = self.resource_profiles.get("profiles")
        default = self.resource_profiles.get("default_profile")
        if not isinstance(profiles, dict) or default not in profiles:
            raise ValueError("invalid resource profile configuration")
        name = os.environ.get("APPL_RESOURCE_PROFILE")
        record_path = self.root / self.resource_profiles["activation"]["record"]
        if name is None and record_path.exists():
            try:
                record = json.loads(record_path.read_text())
                name = record["profile"]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise ValueError("invalid resource profile activation record") from exc
        name = name or default
        if name not in profiles:
            raise ValueError(f"unknown resource profile: {name}")
        profile = dict(profiles[name])
        for key in ("max_download_gb", "max_storage_gb"):
            value = profile.get(key)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"invalid resource profile value: {key}")
        retention = profile.get("temporary_raw_retention_days")
        if retention is not None and (not isinstance(retention, int) or isinstance(retention, bool) or retention <= 0):
            raise ValueError("invalid resource profile retention days")
        for key in ("daily_download_cap_gb", "session_download_cap_gb"):
            value = profile.get(key)
            if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0):
                raise ValueError(f"invalid resource profile value: {key}")
        if profile.get("additional_usd") != 0:
            raise ValueError("additional monetary expenditure must remain zero")
        profile["name"] = name
        return name, profile

    def activate_resource_profile(self, name: str, *, confirm: bool = False) -> dict:
        """Record an explicit profile choice without touching the download ledger."""
        if confirm is not True:
            raise ValueError("resource profile activation requires explicit confirmation")
        profiles = self.resource_profiles.get("profiles") or {}
        if name not in profiles:
            raise ValueError(f"unknown resource profile: {name}")
        profile = dict(profiles[name])
        record = {
            "profile": name,
            "activated_utc": datetime.now(timezone.utc).isoformat(),
            "max_download_gb": profile["max_download_gb"],
            "max_storage_gb": profile["max_storage_gb"],
            "temporary_raw_retention_days": profile.get("temporary_raw_retention_days"),
            "additional_usd": profile.get("additional_usd"),
            "explicit_confirmation": True,
            "note": "Activation records a maximum allowance. It does not authorize a download or spend.",
        }
        record["record_sha256"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
        path = self.root / self.resource_profiles["activation"]["record"]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        tmp.replace(path)
        return record

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    def config_hash(self) -> str:
        blob = json.dumps(
            [self.research, self.execution.model_dump(), self.risk, self.prereg], sort_keys=True
        )
        return hashlib.sha256(blob.encode()).hexdigest()[:16]


@lru_cache(maxsize=1)
def load() -> Config:
    return Config()
