from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from appl.config import Config, project_root
from appl.features.build import build_features
from appl.synthetic.generator import generate


@pytest.fixture(scope="session")
def cfg():
    return Config()


@pytest.fixture()
def tmp_cfg(tmp_path):
    shutil.copytree(project_root() / "config", tmp_path / "config")
    return Config(tmp_path)


@pytest.fixture(scope="session")
def syn():
    markets, orders, obs, outcomes = generate(7, n_clusters=8, orders_per_market=300, skill_q=0.3)
    features = build_features(markets, orders, obs)
    return {"markets": markets, "orders": orders, "obs": obs, "outcomes": outcomes, "features": features}


REPO = Path(__file__).resolve().parents[1]
