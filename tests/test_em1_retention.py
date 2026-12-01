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


def _db(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE positions (id TEXT, arm TEXT, market TEXT, event_id TEXT, payload TEXT, settled INTEGER);
        CREATE TABLE decisions (id TEXT); CREATE TABLE executions (id TEXT);
        CREATE TABLE schedules (market TEXT, status TEXT); CREATE TABLE markets (id TEXT);
        CREATE TABLE execution_windows (status TEXT);
    """)
    for market, settled in rows:
        db.execute("INSERT INTO positions VALUES (?,?,?,?,?,?)", (market + 'p', 'P0-T300', market, 'e', '{}', settled))
        db.execute("INSERT INTO markets VALUES (?)", (market,))
    db.commit(); db.close()


def test_open_position_in_a_session_database_outside_em1_paper_still_protects_raw_data(tmp_cfg):
    _db(tmp_cfg.path("data", "confirmatory", "session.db"), [('0xdef', 0)])
    raw = old(tmp_cfg.path("data", "market_ws", "market_0xdef.jsonl"))
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 31 * 86400)
    assert any(i["path"].endswith("market_0xdef.jsonl") and i["reason"] == "referenced_by_open_position" for i in plan["protected"])
    assert plan["protected_records"]["open_positions"] == 1 and raw.exists()


def test_settled_positions_do_not_protect_old_raw_data_but_their_database_is_never_a_candidate(tmp_cfg):
    _db(tmp_cfg.path("data", "em1_paper", "done.db"), [('0x111', 1)])
    old(tmp_cfg.path("data", "market_ws", "market_0x111.jsonl"))
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 31 * 86400)
    assert any(i["path"].endswith("market_0x111.jsonl") for i in plan["eligible"])
    assert not any(i["path"].endswith(".db") for i in plan["eligible"])


def test_licensed_archive_and_digest_records_are_protected_even_when_old(tmp_cfg):
    for rel in ("data/archive/vike/l1_quotes__2026-11-16__politics.parquet", "data/archive/vike/_records_discovery_a.json"):
        old(tmp_cfg.path(*rel.split('/')))
    protected = retention._protect_reason("data/archive/vike/l1_quotes__2026-11-16__politics.parquet", tmp_cfg.root, set(),
                                          retention._db_open_state(tmp_cfg.root))
    assert protected == "protected_research_dataset"
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 400 * 86400)
    assert not any("archive" in i["path"] for i in plan["eligible"])


def test_frozen_config_reports_and_authorization_are_protected(tmp_cfg):
    state = retention._db_open_state(tmp_cfg.root)
    for rel in ("config/preregistration_em1_economic.yaml", "reports/em1_economic/independence_audit.json",
                "experiments/manifests/frozen_v3_candidates.json", "data/protected/holdout.parquet",
                "data/processed/priceset/observations.parquet", "data/confirmatory_authorization.json",
                "data/download_ledger.json", "data/resource_profile.json"):
        assert retention._protect_reason(rel, tmp_cfg.root, set(), state), rel


def test_apply_with_no_eligible_files_deletes_nothing_and_checks_every_database(tmp_cfg):
    _db(tmp_cfg.path("data", "confirmatory", "session.db"), [('0xaaa', 0)])
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000)
    result = retention.apply_retention(tmp_cfg.root, plan)
    assert result["removed"] == [] and result["integrity"]["passed"]
    assert tmp_cfg.path("data", "confirmatory", "session.db").exists()


def test_integrity_failure_in_a_database_outside_em1_paper_rolls_back(tmp_cfg, monkeypatch):
    _db(tmp_cfg.path("data", "confirmatory", "session.db"), [('0xbbb', 1)])
    path = old(tmp_cfg.path("data", "raw", "segment.jsonl"))
    plan = retention.plan_retention(tmp_cfg.root, days=30, now=1000 + 31 * 86400)
    monkeypatch.setattr(retention, "_verify_databases", lambda root: {"passed": False, "errors": [{"path": "x"}]})
    result = retention.apply_retention(tmp_cfg.root, plan)
    assert result["status"] == "rolled_back" and path.exists() and not path.with_name(path.name + ".gz").exists()
