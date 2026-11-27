"""Configuration loading with schema validation."""
from __future__ import annotations

import hashlib
import json
import os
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
        self.budgets = Budgets(**self.research["budgets"])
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
