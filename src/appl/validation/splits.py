"""Strictly chronological, cluster-grouped splits and the protected final holdout.

Protection is PROCEDURAL, not cryptographic: whoever can read the filesystem can read the
holdout (and final order-book prices reveal outcomes). What the mechanism does guarantee is that
the normal research path never loads final-period outcomes, and that every sanctioned access is
recorded in an append-only ledger.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

from ..config import Config
from ..ingestion.storage import sha256_file

SPLITS = ("development", "validation", "final")


def assign_splits(markets: pl.DataFrame, outcomes: pl.DataFrame, fractions: dict) -> pl.DataFrame:
    """Order clusters by their LAST resolution time, then cut by cluster count.

    Every market of a cluster lands in the same split.
    """
    j = markets.join(outcomes.select("market_id", "resolved_ms"), on="market_id", how="left")
    clusters = (j.group_by("cluster_id")
                .agg(pl.col("resolved_ms").max().alias("cluster_resolved_ms"),
                     pl.col("open_ms").min().alias("cluster_open_ms"))
                .sort(["cluster_resolved_ms", "cluster_id"]))
    n = clusters.height
    n_dev = int(round(n * fractions["development"]))
    n_val = int(round(n * fractions["validation"]))
    labels = ["development"] * n_dev + ["validation"] * n_val + ["final"] * (n - n_dev - n_val)
    return clusters.with_columns(pl.Series("split", labels))


def purge_for_training(rows: pl.DataFrame, cutoff_ms: int) -> pl.DataFrame:
    """Keep only rows whose label (resolution) was already known at the cutoff."""
    return rows.filter(pl.col("resolved_ms") < cutoff_ms)


def build_split_manifest(cfg: Config, processed: Path, protected: Path, manifest_path: Path) -> dict:
    markets = pl.read_parquet(processed / "markets.parquet")
    all_out = processed / "outcomes_all.parquet"
    protected.mkdir(parents=True, exist_ok=True)
    final_file = protected / "outcomes_final.parquet"
    open_file = processed / "outcomes_research.parquet"
    if all_out.exists():
        outcomes = pl.read_parquet(all_out)
        clusters = assign_splits(markets, outcomes, cfg.research["splits"])
        ms = markets.join(clusters.select("cluster_id", "split"), on="cluster_id", how="left")
        final_ids = ms.filter(pl.col("split") == "final")["market_id"]
        outcomes.filter(~pl.col("market_id").is_in(final_ids.implode())).write_parquet(open_file)
        outcomes.filter(pl.col("market_id").is_in(final_ids.implode())).write_parquet(final_file)
        all_out.unlink()  # the research path must not see final outcomes
        ms.select("market_id", "cluster_id", "split").write_parquet(processed / "splits.parquet")
        starts = {}
        for s in SPLITS:
            sub = clusters.filter(pl.col("split") == s)
            starts[s] = {
                "clusters": sub.height,
                "first_cluster_open_ms": sub["cluster_open_ms"].min(),
                "last_cluster_resolved_ms": sub["cluster_resolved_ms"].max(),
                "markets_by_category": dict(ms.filter(pl.col("split") == s).group_by("category").len().iter_rows()),
            }
        manifest = {
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "splits": starts,
            "markets_sha256": sha256_file(processed / "markets.parquet"),
            "holdout_sha256": sha256_file(final_file),
            "dataset_version": dataset_version(processed),
        }
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True))
    return json.loads(manifest_path.read_text())


def dataset_version(processed: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(processed.glob("orders_*.parquet")) + [processed / "markets.parquet"]:
        h.update(p.name.encode())
        h.update(sha256_file(p).encode())
    return h.hexdigest()[:16]


class HoldoutLocked(PermissionError):
    pass


class Holdout:
    def __init__(self, protected: Path, ledger: Path):
        self.file = protected / "outcomes_final.parquet"
        self.ledger = ledger

    def accesses(self) -> list[dict]:
        if not self.ledger.exists():
            return []
        return [json.loads(x) for x in self.ledger.read_text().splitlines() if x.strip()]

    def release(self, frozen_file: Path, expected_sha256: str) -> pl.DataFrame:
        """Release final outcomes ONCE, only for a non-empty frozen candidate list."""
        if not frozen_file.exists():
            raise HoldoutLocked("no frozen candidate file")
        frozen = json.loads(frozen_file.read_text())
        if not frozen.get("candidates"):
            raise HoldoutLocked("frozen candidate list is empty: holdout stays sealed")
        body = json.dumps(frozen["candidates"], sort_keys=True).encode()
        if hashlib.sha256(body).hexdigest() != frozen.get("candidates_sha256"):
            raise HoldoutLocked("frozen candidates were modified after freezing")
        if self.accesses():
            raise HoldoutLocked("holdout was already used once; it is no longer a protected test set")
        if sha256_file(self.file) != expected_sha256:
            raise HoldoutLocked("holdout file does not match the split manifest")
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger.open("a") as f:
            f.write(json.dumps({"utc": datetime.now(timezone.utc).isoformat(),
                                "candidates_sha256": frozen["candidates_sha256"],
                                "n": len(frozen["candidates"])}) + "\n")
        return pl.read_parquet(self.file)


def freeze(candidates: list[dict], path: Path, meta: dict) -> dict:
    body = json.dumps(candidates, sort_keys=True).encode()
    doc = {"frozen_utc": datetime.now(timezone.utc).isoformat(), "candidates": candidates,
           "candidates_sha256": hashlib.sha256(body).hexdigest(), **meta}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, sort_keys=True))
    return doc
