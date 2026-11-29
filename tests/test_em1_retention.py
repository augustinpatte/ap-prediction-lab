import gzip
import json
import os
import sqlite3

from appl.em1_paper import retention


def old(path, when=1000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("one\ntwo\n")
    os.utime(path, (when, when))
    return path


def test_dry_run_never_deletes_and_apply_compresses_verified_content(tmp_cfg):
    path = old(tmp_cfg.path("data", "raw", "segment.jsonl"))
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 31 * 86400)
    assert any(item["path"] == "data/raw/segment.jsonl" and item["action"] == "compress"
               for item in plan["eligible"])
    assert path.exists()
    result = retention.apply_retention(tmp_cfg.root, plan)
    assert result["status"] == "applied"
    assert not path.exists()
    compressed = path.with_name(path.name + ".gz")
    assert compressed.exists()
    with gzip.open(compressed, "rt") as handle:
        assert handle.read() == "one\ntwo\n"


def test_open_position_protects_matching_raw_segment(tmp_cfg):
    db_path = tmp_cfg.path("data", "em1_paper", "state.db")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(db_path)
    db.executescript("""
        CREATE TABLE positions (id TEXT, arm TEXT, market TEXT, event_id TEXT, payload TEXT, settled INTEGER);
        CREATE TABLE decisions (id TEXT);
        CREATE TABLE executions (id TEXT);
        CREATE TABLE schedules (market TEXT, status TEXT);
        CREATE TABLE markets (id TEXT);
        CREATE TABLE execution_windows (status TEXT);
    """)
    db.execute("INSERT INTO positions VALUES ('p','P0-T300','0xabc','e','{}',0)")
    db.execute("INSERT INTO markets VALUES ('0xabc')")
    db.commit(); db.close()
    raw = old(tmp_cfg.path("data", "market_ws", "market_0xabc.jsonl"))
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 31 * 86400)
    assert any(item["path"] == "data/market_ws/market_0xabc.jsonl"
               and item["reason"] == "referenced_by_open_position" for item in plan["protected"])
    assert not any(item["path"] == "data/market_ws/market_0xabc.jsonl" for item in plan["eligible"])
    assert raw.exists()


def test_duplicate_segments_keep_one_copy(tmp_cfg):
    first = old(tmp_cfg.path("data", "raw", "a.bin"))
    second = old(tmp_cfg.path("data", "raw", "b.bin"))
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 31 * 86400)
    actions = {item["path"]: item["action"] for item in plan["eligible"]}
    assert actions["data/raw/a.bin"] == "keep"
    assert actions["data/raw/b.bin"] == "remove"
    result = retention.apply_retention(tmp_cfg.root, plan)
    assert result["status"] == "applied"
    assert first.exists() and not second.exists()


def test_manifest_reference_protects_file(tmp_cfg):
    report = tmp_cfg.path("reports", "evidence.json")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps({"source": "data/raw/keep.jsonl"}))
    raw = old(tmp_cfg.path("data", "raw", "keep.jsonl"))
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 31 * 86400)
    assert any(item["path"] == "data/raw/keep.jsonl"
               and item["reason"] == "referenced_by_report_or_manifest" for item in plan["protected"])
    assert raw.exists()


def test_failed_integrity_check_rolls_back_every_change(tmp_cfg, monkeypatch):
    path = old(tmp_cfg.path("data", "raw", "rollback.jsonl"))
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 31 * 86400)
    monkeypatch.setattr(retention, "_verify_databases", lambda root: {"passed": False, "errors": [{"path": "x"}]})
    result = retention.apply_retention(tmp_cfg.root, plan)
    assert result["status"] == "rolled_back"
    assert path.exists() and path.read_text() == "one\ntwo\n"
    assert not path.with_name(path.name + ".gz").exists()


def test_recent_file_is_not_eligible(tmp_cfg):
    path = old(tmp_cfg.path("data", "raw", "recent.jsonl"), when=1000 + 30 * 86400)
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 31 * 86400)
    assert any(item["path"] == "data/raw/recent.jsonl" for item in plan["recent_not_eligible"])
    assert not any(item["path"] == "data/raw/recent.jsonl" for item in plan["eligible"])
    assert path.exists()
