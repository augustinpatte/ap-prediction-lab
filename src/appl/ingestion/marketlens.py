"""Fetch the public CC-BY-4.0 Marketlens sample at a pinned commit, and reconcile it with its manifest.

Only data files are read. No code from the downloaded repository is ever executed.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pyarrow.parquet as pq

from ..config import Config
from .storage import Checkpoint, check_budget, dir_size_bytes, sha256_file


def raw_dir(cfg: Config) -> Path:
    return cfg.path("data", "raw", "marketlens")


def ingest(cfg: Config, local_clone: Path | None = None) -> dict:
    src = cfg.sources["marketlens_sample"]
    dest = raw_dir(cfg)
    if not (dest / "manifest.json").exists():
        check_budget(cfg.path("data"), cfg.budgets.max_storage_gb, extra_bytes=400_000_000)
        if dest.exists():
            shutil.rmtree(dest)
        origin = str(local_clone) if local_clone else src["repo"]
        env_flags = ["-c", "core.hooksPath=/dev/null"]
        subprocess.run(["git", *env_flags, "init", "-q", str(dest)], check=True)
        subprocess.run(["git", *env_flags, "-C", str(dest), "fetch", "-q", "--depth", "1", origin,
                        src["commit"]], check=True, env={**_env(), "GIT_LFS_SKIP_SMUDGE": "1"})
        subprocess.run(["git", *env_flags, "-C", str(dest), "checkout", "-q", "FETCH_HEAD"], check=True,
                       env={**_env(), "GIT_LFS_SKIP_SMUDGE": "1"})
        shutil.rmtree(dest / ".git")  # history is not needed and doubles the storage
    check_budget(cfg.path("data"), cfg.budgets.max_storage_gb)
    return reconcile(cfg)


def _env() -> dict:
    import os

    return dict(os.environ)


def reconcile(cfg: Config) -> dict:
    """Compare row and market counts on disk with the publisher's manifest, and checksum files."""
    dest = raw_dir(cfg)
    manifest = json.loads((dest / "manifest.json").read_text())
    ck = Checkpoint(cfg.path("data", "cache", "marketlens_checksums.json"))
    chapters = []
    for ch in manifest["chapters"]:
        folder = dest / ch["folder"]
        files = sorted(folder.glob("history-*.parquet"))
        rows = sum(pq.ParquetFile(f).metadata.num_rows for f in files)
        for f in files:
            key = f"{ch['folder']}/{f.name}"
            if not ck.done(key):
                ck.data[key] = sha256_file(f)
        chapters.append({
            "folder": ch["folder"], "markets_manifest": ch["markets"], "market_files": len(files),
            "rows_manifest": ch["rows"], "rows_on_disk": rows,
            "match": len(files) == ch["markets"] and rows == ch["rows"],
        })
    ck.mark("__complete__", True)
    out = {
        "commit": cfg.sources["marketlens_sample"]["commit"],
        "bytes_on_disk": dir_size_bytes(dest),
        "all_match": all(c["match"] for c in chapters),
        "chapters": chapters,
    }
    cfg.path("experiments", "manifests").mkdir(parents=True, exist_ok=True)
    cfg.path("experiments", "manifests", "marketlens_reconciliation.json").write_text(json.dumps(out, indent=2))
    return out
