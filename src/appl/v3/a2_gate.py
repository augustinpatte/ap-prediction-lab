"""The only reader of dataset A2 outcomes. A2 is the independent test: it is evaluated ONCE per frozen configuration.

Rules enforced here (tested):
  * a frozen manifest must exist, and its content hash must match the hash stored inside it (nothing edited after freezing)
  * the manifest must have been written BEFORE the A2 outcome file's first access (ledger order)
  * one access per manifest hash; a second request with the same hash is refused (a bug fix means a NEW freeze, recorded
    as an amendment, not a silent re-run)
Protection is procedural, not cryptographic: whoever can read the filesystem can read the file. What the gate guarantees
is that the normal research path never loads it and that every sanctioned access is ledgered."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from ..config import Config
from ..priceset.build import OUTCOME_FILE, processed_dir

NAME = "priceset_a2"


class A2Locked(PermissionError):
    pass


def manifest_hash(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def freeze(cfg: Config, body: dict, path: Path | None = None) -> dict:
    path = path or cfg.path("experiments", "manifests", "frozen_v3_candidates.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"frozen_utc": datetime.now(timezone.utc).isoformat(), "body": body, "body_sha256": manifest_hash(body),
           "prereg_v3_hash": cfg.prereg_v3_hash}
    path.write_text(json.dumps(doc, indent=1, sort_keys=True))
    return doc


def ledger_path(cfg: Config) -> Path:
    return cfg.path("experiments", "manifests", "a2_access_ledger.jsonl")


def read_outcomes(cfg: Config, manifest: Path | None = None, outcomes_dir: Path | None = None) -> pl.DataFrame:
    manifest = manifest or cfg.path("experiments", "manifests", "frozen_v3_candidates.json")
    if not manifest.exists():
        raise A2Locked("no frozen candidate manifest: A2 outcomes stay locked")
    doc = json.loads(manifest.read_text())
    if not doc.get("body") or manifest_hash(doc["body"]) != doc.get("body_sha256"):
        raise A2Locked("frozen manifest is empty or was modified after freezing")
    led = ledger_path(cfg)
    prior = [json.loads(x) for x in led.read_text().splitlines() if x.strip()] if led.exists() else []
    if any(p["body_sha256"] == doc["body_sha256"] for p in prior):
        raise A2Locked("A2 was already evaluated for this frozen configuration. A change needs a new freeze and an amendment.")
    f = (outcomes_dir or processed_dir(cfg, NAME)) / OUTCOME_FILE
    if not f.exists():
        raise FileNotFoundError(f)
    led.parent.mkdir(parents=True, exist_ok=True)
    with led.open("a") as fh:
        fh.write(json.dumps({"utc": datetime.now(timezone.utc).isoformat(), "body_sha256": doc["body_sha256"],
                             "frozen_utc": doc["frozen_utc"]}) + "\n")
    return pl.read_parquet(f, columns=["cid", "y_first", "status"])
