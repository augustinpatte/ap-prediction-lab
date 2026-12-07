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


class A2Consumed(A2Locked):
    """The dataset itself (not a configuration) has been evaluated. Statistical independence cannot be restored by changing
    a configuration hash, so no further access is ever granted (audit finding 11: A2 was opened four times under four hashes)."""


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


def consumed_path(cfg: Config) -> Path:
    return cfg.path("experiments", "manifests", "a2_consumed.json")


def mark_consumed(cfg: Config, reason: str) -> dict:
    """Record (once) that the dataset has been used. The ledger is never rewritten; this file only states the consequence."""
    led = ledger_path(cfg)
    prior = [json.loads(x) for x in led.read_text().splitlines() if x.strip()] if led.exists() else []
    doc = {"dataset": NAME, "consumed_utc": datetime.now(timezone.utc).isoformat(), "reason": reason, "n_ledgered_accesses": len(prior),
           "distinct_configuration_hashes": len({p["body_sha256"] for p in prior}), "ledger_sha256": hashlib.sha256(led.read_bytes()).hexdigest() if led.exists() else None,
           "rule": "one evaluation per DATASET; a new configuration hash does not make seen outcomes independent again"}
    path = consumed_path(cfg)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, indent=1, sort_keys=True))
    return json.loads(path.read_text())


def read_outcomes(cfg: Config, manifest: Path | None = None, outcomes_dir: Path | None = None, verify_inputs: bool = True,
                  model_states: dict | None = None, sampling_rules: dict | None = None, *, legacy_v3: bool = False) -> pl.DataFrame:
    """Open the outcomes of the independent test set ONCE PER DATASET. Refuses when: no frozen manifest, the manifest was edited,
    the dataset is already consumed (any earlier ledgered access, whatever its configuration hash), or any frozen input
    (datasets, configs, code groups, library versions, model parameters) no longer matches the fingerprint stored at freezing."""
    manifest = manifest or cfg.path("experiments", "manifests", "frozen_v3_candidates.json")
    if consumed_path(cfg).exists():
        raise A2Consumed("dataset A2 is consumed: its outcomes have been evaluated and cannot serve as an independent test again")
    if not manifest.exists():
        raise A2Locked("no frozen candidate manifest: A2 outcomes stay locked")
    doc = json.loads(manifest.read_text())
    if not doc.get("body") or manifest_hash(doc["body"]) != doc.get("body_sha256"):
        raise A2Locked("frozen manifest is empty or was modified after freezing")
    led = ledger_path(cfg)
    prior = [json.loads(x) for x in led.read_text().splitlines() if x.strip()] if led.exists() else []
    if prior:
        mark_consumed(cfg, "ledger already contains an access")
        raise A2Consumed(f"dataset A2 was already accessed {len(prior)} time(s) (configuration hashes: {len({p['body_sha256'] for p in prior})}); "
                         "a new freeze does not restore independence")
    if not legacy_v3 and (not verify_inputs or not doc['body'].get('fingerprint') or model_states is None or sampling_rules is None):
        raise A2Locked('strict evaluation requires a fingerprint, model state, sampling rules and input verification')
    if not legacy_v3:
        fp = doc['body']['fingerprint']
        required_data = {f'data/processed/{dataset}/{name}.parquet' for dataset in ('priceset', 'priceset_a2')
                         for name in ('observations', 'markets', 'series_daily', 'series_hourly', 'series_five')}
        required_data.add('data/processed/priceset/outcomes_research.parquet')
        research_markets = cfg.path('data', 'processed', 'priceset', 'markets.parquet')
        if research_markets.exists() and 'outcome_known_ts' not in pl.read_parquet_schema(research_markets):
            required_data.add('data/processed/priceset/outcome_availability.parquet')
        required_configs = {f'config/{name}.yaml' for name in ('research', 'execution', 'preregistration_v2', 'preregistration_v3')}
        if not required_data <= set(fp.get('datasets', {})) or not required_configs <= set(fp.get('configs', {})):
            raise A2Locked('strict fingerprint omits required material datasets or configuration')
    if verify_inputs and doc["body"].get("fingerprint"):
        from . import fingerprint as FP
        try:
            FP.require_verified(cfg.root, doc["body"]["fingerprint"], model_states, sampling_rules)   # None: that component is not checked
        except FP.FingerprintMismatch as e:
            raise A2Locked(str(e)) from e
    f = (outcomes_dir or processed_dir(cfg, NAME)) / OUTCOME_FILE
    if not f.exists():
        raise FileNotFoundError(f)
    led.parent.mkdir(parents=True, exist_ok=True)
    with led.open("a") as fh:
        fh.write(json.dumps({"utc": datetime.now(timezone.utc).isoformat(), "body_sha256": doc["body_sha256"],
                             "frozen_utc": doc["frozen_utc"]}) + "\n")
    mark_consumed(cfg, "outcomes opened")
    return pl.read_parquet(f, columns=["cid", "y_first", "status"])


def exploratory_ledger_path(cfg: Config) -> Path:
    return cfg.path("experiments", "manifests", "a2_exploratory_ledger.jsonl")


def read_outcomes_exploratory(cfg: Config, purpose: str) -> pl.DataFrame:
    """Re-use of the CONSUMED dataset as development data. Owner instruction of 2026-12-07 (EM2 brief, section 10): "Previously
    consumed evaluation datasets may be used for explicitly labelled exploratory development, but never again as independent
    confirmation."

    It cannot consume anything fresh: it refuses unless the dataset is already marked consumed. It does not reopen
    read_outcomes(), which still refuses. Every use is appended to its own ledger, and the rows carry the label."""
    if not consumed_path(cfg).exists():
        raise A2Locked("exploratory re-use is only for an already consumed dataset; a fresh one goes through read_outcomes")
    if not isinstance(purpose, str) or not purpose.startswith("EXPLORATORY DEVELOPMENT"):
        raise A2Locked("the purpose must start with 'EXPLORATORY DEVELOPMENT'")
    f = processed_dir(cfg, NAME) / OUTCOME_FILE
    if not f.exists():
        raise FileNotFoundError(f)
    led = exploratory_ledger_path(cfg)
    led.parent.mkdir(parents=True, exist_ok=True)
    with led.open("a") as fh:
        fh.write(json.dumps({"utc": datetime.now(timezone.utc).isoformat(), "purpose": purpose, "independent_evidence": False}) + "\n")
    return pl.read_parquet(f, columns=["cid", "y_first", "status"]).with_columns(pl.lit("consumed_exploratory").alias("evidence_class"))
