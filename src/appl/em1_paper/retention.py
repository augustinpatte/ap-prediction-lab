"""Safe, project-owned research-data retention.

Age alone never authorizes deletion. A file is eligible only when it is old
enough, outside the protected set, and either duplicated or a finalized raw
observation segment. Removal is staged in a quarantine directory and rolled
back if any portfolio database fails its integrity check.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import time
import uuid
from pathlib import Path
from urllib.parse import quote

TARGET_DIRS = ("data/raw", "data/market_ws", "data/prospective", "logs")
# data/archive holds licensed archive partitions and the digest records that results are bound to; it is never
# removed automatically. Cleaning it is a manual owner decision after the dependent results are frozen.
PROTECTED_DIRS = ("reports", "experiments", "config", "data/protected", "data/processed", "data/v4_em1", "data/archive")
PROTECTED_FILES = ("data/download_ledger.json", "data/resource_profile.json", "data/confirmatory_authorization.json")
TEXT_REFERENCE_DIRS = ("reports", "experiments", "config")
REMOVABLE_SUFFIXES = (".jsonl", ".json", ".csv", ".parquet", ".bin", ".log", ".gz")
COMPRESSIBLE_SUFFIXES = (".jsonl", ".log")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _reference_tokens(root: Path) -> set[str]:
    """Collect path-like tokens from manifests, reports and configuration."""
    tokens: set[str] = set()
    for name in TEXT_REFERENCE_DIRS:
        base = root / name
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in (".json", ".jsonl", ".yaml", ".yml", ".md", ".txt"):
                continue
            try:
                text = path.read_text(errors="ignore")
            except OSError:
                continue
            for token in text.replace('"', " ").replace("'", " ").replace(",", " ").split():
                token = token.strip("()[]{}:;")
                if "/" in token or token.startswith("data/") or token.endswith(REMOVABLE_SUFFIXES):
                    tokens.add(token)
                    tokens.add(Path(token).name)
    return tokens


def portfolio_databases(root: Path) -> list[Path]:
    """Every portfolio or session database under data/, wherever a runner put it (never the retention trash)."""
    base = Path(root) / "data"
    if not base.exists():
        return []
    return sorted(p for p in base.rglob("*.db") if ".retention_trash" not in p.parts and p.is_file())


def _db_open_state(root: Path) -> dict:
    """Inspect portfolio databases read-only for records that must be protected."""
    result = {"databases": [], "open_markets": set(), "open_events": set(),
              "open_positions": 0, "pending_decisions": 0, "pending_schedules": 0,
              "pending_executions": 0, "unresolved_markets": 0}
    for path in portfolio_databases(root):
        result["databases"].append(path)
        try:
            db = sqlite3.connect("file:" + quote(str(path.resolve())) + "?mode=ro", uri=True)
            db.row_factory = sqlite3.Row
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "positions" in tables:
                for row in db.execute("SELECT market,event_id,payload,settled FROM positions WHERE settled=0"):
                    result["open_positions"] += 1
                    result["open_markets"].add(str(row["market"]))
                    result["open_events"].add(str(row["event_id"]))
            if "decisions" in tables and "executions" in tables:
                result["pending_decisions"] += db.execute(
                    "SELECT count(*) FROM decisions WHERE id NOT IN (SELECT id FROM executions)").fetchone()[0]
            if "schedules" in tables:
                result["pending_schedules"] += db.execute(
                    "SELECT count(*) FROM schedules WHERE status='pending'").fetchone()[0]
            if "execution_windows" in tables:
                result["pending_executions"] += db.execute(
                    "SELECT count(*) FROM execution_windows WHERE status IN ('in_flight','observed','gap')").fetchone()[0]
            if "markets" in tables:
                result["unresolved_markets"] += db.execute(
                    "SELECT count(*) FROM markets WHERE id IN (SELECT market FROM positions WHERE settled=0)").fetchone()[0]
            db.close()
        except (sqlite3.DatabaseError, OSError):
            # An unreadable database is itself protected and cannot authorize cleanup.
            result["unreadable_database"] = str(path)
    return result


def _protect_reason(relative: str, root: Path, references: set[str], open_state: dict) -> str | None:
    path = root / relative
    if relative in PROTECTED_FILES or any(relative == item for item in PROTECTED_FILES):
        return "permanent_accounting_record"
    if any(relative == name or relative.startswith(name.rstrip("/") + "/") for name in PROTECTED_DIRS):
        return "protected_research_dataset"
    if path.suffix in (".db", ".db-wal", ".db-shm"):
        return "portfolio_database"
    if relative in references or path.name in references:
        return "referenced_by_report_or_manifest"
    if path.parent == root / "data" / "market_ws":
        for market in open_state["open_markets"]:
            if market in path.name:
                return "referenced_by_open_position"
    if path.parent == root / "data" / "prospective":
        if open_state["open_markets"]:
            try:
                with path.open("rb") as handle:
                    sample = handle.read(4 << 20)
                if any(market.encode() in sample for market in open_state["open_markets"]):
                    return "referenced_by_open_position"
            except OSError:
                return "unreadable_observation_segment"
    return None


def plan_retention(root, *, days: int = 30, now: float | None = None) -> dict:
    """Build a dry-run plan without modifying any file."""
    root = Path(root)
    if not isinstance(days, int) or isinstance(days, bool) or days <= 0:
        raise ValueError("retention days must be a positive integer")
    now = time.time() if now is None else float(now)
    cutoff = now - days * 86400
    references = _reference_tokens(root)
    open_state = _db_open_state(root)
    candidates, protected, skipped_recent = [], [], []
    seen_hashes: dict[str, str] = {}
    for name in TARGET_DIRS:
        base = root / name
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            reason = _protect_reason(relative, root, references, open_state)
            if reason:
                protected.append({"path": relative, "reason": reason, "size": path.stat().st_size})
                continue
            try:
                stat = path.stat()
            except OSError:
                protected.append({"path": relative, "reason": "unreadable_file", "size": 0})
                continue
            if stat.st_mtime >= cutoff:
                skipped_recent.append({"path": relative, "size": stat.st_size})
                continue
            if path.suffix.lower() not in REMOVABLE_SUFFIXES:
                protected.append({"path": relative, "reason": "unsupported_file_type", "size": stat.st_size})
                continue
            digest = _sha256(path)
            action = "compress" if path.suffix.lower() in COMPRESSIBLE_SUFFIXES else "remove"
            if digest in seen_hashes:
                action = "remove"
                reason = f"duplicate_of:{seen_hashes[digest]}"
            else:
                seen_hashes[digest] = relative
                reason = "older_than_retention"
            candidate = {"path": relative, "size": stat.st_size, "sha256": digest,
                         "action": action, "reason": reason, "mtime": stat.st_mtime}
            candidates.append(candidate)
            if action == "remove" and reason.startswith("duplicate_of:"):
                # Keep one copy of a duplicated non-compressible segment. The
                # retained copy is not deleted merely because it is old.
                keep = next((item for item in candidates
                             if item["sha256"] == digest and item is not candidate), None)
                if keep is not None and keep["action"] == "remove" and not keep["reason"].startswith("duplicate_of:"):
                    keep["action"] = "keep"
                    keep["reason"] = "retained_copy_for_duplicate_set"
    estimated = sum(item["size"] for item in candidates if item["action"] == "remove")
    estimated += sum(int(item["size"] * 0.7) for item in candidates if item["action"] == "compress")
    return {
        "mode": "dry-run",
        "root": str(root),
        "retention_days": days,
        "cutoff_unix": cutoff,
        "eligible": candidates,
        "protected": protected,
        "recent_not_eligible": skipped_recent,
        "estimated_reclaimed_bytes": estimated,
        "protected_records": {
            "databases": [str(path.relative_to(root)) for path in open_state["databases"]],
            "open_positions": open_state["open_positions"],
            "pending_decisions": open_state["pending_decisions"],
            "pending_schedules": open_state["pending_schedules"],
            "pending_executions": open_state["pending_executions"],
            "unresolved_markets": open_state["unresolved_markets"],
            "open_markets": sorted(open_state["open_markets"]),
        },
        "remaining_research_dependencies": [item["path"] for item in protected],
        "note": "Age alone never authorizes deletion. Apply requires --apply and a successful integrity check.",
    }


def _verify_databases(root: Path) -> dict:
    errors = []
    for path in portfolio_databases(root):
        try:
            db = sqlite3.connect("file:" + quote(str(path.resolve())) + "?mode=ro", uri=True)
            check = [row[0] for row in db.execute("PRAGMA quick_check")]
            db.close()
            if check != ["ok"]:
                errors.append({"path": str(path), "result": check[:3]})
        except sqlite3.DatabaseError as exc:
            errors.append({"path": str(path), "error": str(exc)})
    return {"passed": not errors, "errors": errors}


def _restore(quarantine: Path, manifest: list[dict]) -> None:
    for item in reversed(manifest):
        original = Path(item["original"])
        staged = quarantine / item["staged"]
        if staged.exists():
            original.parent.mkdir(parents=True, exist_ok=True)
            if original.exists():
                original.unlink()
            shutil.move(str(staged), str(original))


def apply_retention(root, plan: dict) -> dict:
    """Apply a plan transactionally; a failed integrity check restores every file."""
    root = Path(root)
    if plan.get("mode") != "dry-run":
        raise ValueError("apply requires a dry-run plan")
    eligible = plan.get("eligible") or []
    if not eligible:
        return {"status": "applied", "removed": [], "compressed": [], "reclaimed_bytes": 0,
                "integrity": _verify_databases(root), "note": "nothing eligible"}
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:8]
    quarantine = root / "data" / ".retention_trash" / run_id
    quarantine.mkdir(parents=True, exist_ok=False)
    manifest: list[dict] = []
    removed, compressed = [], []
    try:
        for index, item in enumerate(eligible):
            if item.get("action") not in ("remove", "compress"):
                continue
            original = root / item["path"]
            if not original.exists() or _sha256(original) != item["sha256"]:
                raise RuntimeError(f"retention input changed: {item['path']}")
            staged_rel = f"{index:05d}-{original.name}"
            staged = quarantine / staged_rel
            shutil.move(str(original), str(staged))
            manifest.append({"original": str(original), "staged": staged_rel,
                             "sha256": item["sha256"], "action": item["action"]})
            if item["action"] == "compress":
                target = original.with_name(original.name + ".gz")
                tmp = target.with_name(target.name + ".tmp")
                with staged.open("rb") as source, gzip.open(tmp, "wb") as destination:
                    shutil.copyfileobj(source, destination)
                with gzip.open(tmp, "rb") as check:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: check.read(1 << 20), b""):
                        digest.update(chunk)
                if digest.hexdigest() != item["sha256"]:
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError(f"compression verification failed: {item['path']}")
                tmp.replace(target)
                compressed.append({"path": item["path"] + ".gz", "source": item["path"],
                                   "size": target.stat().st_size, "source_size": item["size"]})
            else:
                removed.append({"path": item["path"], "size": item["size"], "reason": item["reason"]})
        integrity = _verify_databases(root)
        if not integrity["passed"]:
            raise RuntimeError("database integrity check failed after retention")
    except BaseException as exc:
        _restore(quarantine, manifest)
        # Compression outputs are removed before restoring the original bytes.
        for item in manifest:
            if item["action"] == "compress":
                Path(str(item["original"]) + ".gz").unlink(missing_ok=True)
        _restore(quarantine, manifest)
        shutil.rmtree(quarantine, ignore_errors=True)
        return {"status": "rolled_back", "error": f"{type(exc).__name__}: {exc}",
                "removed": [], "compressed": [], "reclaimed_bytes": 0,
                "integrity": _verify_databases(root)}
    shutil.rmtree(quarantine, ignore_errors=True)
    reclaimed = sum(item["size"] for item in removed)
    reclaimed += sum(max(0, item["source_size"] - item["size"]) for item in compressed)
    return {"status": "applied", "removed": removed, "compressed": compressed,
            "reclaimed_bytes": reclaimed, "integrity": integrity,
            "quarantine": str(quarantine), "note": "quarantine committed after integrity check"}
