"""Complete run fingerprints (audit defect G): data, code, config, sampling rules, features, model parameters.

A fingerprint is a dictionary of content hashes. Two runs are the same experiment only when every material
component matches. File hashes are SHA-256 of bytes. Nothing here reads outcomes."""
from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from pathlib import Path

CODE_GROUPS = {
    "features": ["src/appl/features", "src/appl/calibration/observations.py", "src/appl/wallets"],
    "models": ["src/appl/calibration/models.py", "src/appl/v3"],
    "sampling": ["src/appl/ingestion", "src/appl/priceset"],
    "execution": ["src/appl/execution_simulation", "src/appl/portfolio"],
}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_hash(root: Path, paths: list[str]) -> str:
    h = hashlib.sha256()
    for rel in paths:
        base = root / rel
        files = [base] if base.is_file() else sorted(base.rglob("*.py")) if base.exists() else []
        for f in files:
            h.update(str(f.relative_to(root)).encode())
            h.update(sha256_file(f).encode())
    return h.hexdigest()


def git_state(root: Path) -> dict:
    def run(*a):
        try:
            return subprocess.run(["git", *a], cwd=root, capture_output=True, text=True, timeout=20).stdout.strip()
        except Exception:
            return ""
    return {"commit": run("rev-parse", "HEAD"), "dirty": bool(run("status", "--porcelain"))}


def fingerprint(root: Path, datasets: list[Path], configs: list[Path], model_states: dict | None = None,
                sampling_rules: dict | None = None) -> dict:
    import numpy
    import polars
    import scipy
    import sklearn
    return {
        "git": git_state(root),
        "datasets": {str(p.relative_to(root)): sha256_file(p) for p in datasets if p.exists()},
        "configs": {str(p.relative_to(root)): sha256_file(p) for p in configs if p.exists()},
        "code": {k: tree_hash(root, v) for k, v in CODE_GROUPS.items()},
        "sampling_rules_sha256": sha256_bytes(json.dumps(sampling_rules or {}, sort_keys=True).encode()),
        "model_parameters_sha256": sha256_bytes(json.dumps(model_states or {}, sort_keys=True).encode()),
        "libraries": {"python": platform.python_version(), "numpy": numpy.__version__, "polars": polars.__version__,
                      "scipy": scipy.__version__, "sklearn": sklearn.__version__},
    }


def compare(a: dict, b: dict) -> list[str]:
    """Names of the components that differ between two fingerprints (empty list: identical experiment)."""
    diff = []
    for k in ("datasets", "configs", "code", "libraries"):
        for name in sorted(set(a.get(k, {})) | set(b.get(k, {}))):
            if a.get(k, {}).get(name) != b.get(k, {}).get(name):
                diff.append(f"{k}:{name}")
    for k in ("sampling_rules_sha256", "model_parameters_sha256"):
        if a.get(k) != b.get(k):
            diff.append(k)
    if a.get("git", {}).get("commit") != b.get("git", {}).get("commit"):
        diff.append("git:commit")
    return diff
