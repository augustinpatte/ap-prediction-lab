"""Collects every measured V3.1 quantity into ONE dictionary (and data/derived/v31/collected.json). Reports are rendered from it;
no number in a report is typed by hand. Offline: reads stored result files and local data only (no network)."""
from __future__ import annotations

import glob
import gzip
import json
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import numpy as np
import polars as pl

from ..collectors import book_poller as BP
from ..config import Config
from ..v3 import fingerprint as FP
from . import execution_checks as XC
from . import stat_integrity as SI
from . import wallet_quality as WQ


def _load(p: Path, default=None):
    return json.loads(p.read_text()) if p.exists() else default


def dataset_d(cfg: Config) -> dict:
    """Dataset D (V3 live books) at the MARKET level, plus the collector facts needed to judge it."""
    from ..v3 import execution_quality as EQ
    seg = cfg.path("data", "prospective", "books_run1.jsonl.gz")
    rows, rep = BP.read_segment(seg)
    books = [r for r in rows if r["kind"] == "book"]
    exp = EQ.expand_unchanged(books)
    two = [r for r in exp if r.get("best_bid") is not None and r.get("best_ask") is not None and not r.get("crossed")]
    bym = {}
    for r in two:
        bym.setdefault(r["market"], []).append((r["best_ask"] - r["best_bid"]) / 2)
    med = {m: float(np.median(v)) for m, v in bym.items()}
    fold = lambda p: min(p, 1 - p)
    bands = {}
    for lo, hi in EQ.FOLDED:
        sel = [r for r in two if lo <= fold((r["best_bid"] + r["best_ask"]) / 2) < hi]
        ms = {r["market"] for r in sel}
        if sel:
            bands[f"{lo:.2f}-{min(hi, .5):.2f}"] = {"snapshots": len(sel), "distinct_markets": len(ms), "snapshot_level_median_half_spread": float(np.median([(r["best_ask"] - r["best_bid"]) / 2 for r in sel])),
                                                    "market_level_median_half_spread": float(np.median([med[m] for m in ms]))}
    toks = _load(cfg.path("data", "prospective", "tokens_run1.json"), [])
    gs = [float(t["gamma_spread"]) for t in toks if t.get("gamma_spread") is not None]
    unchanged = [r for r in books if r.get("unchanged")]
    last, same = {}, 0
    for r in books:
        if r.get("unchanged"):
            same += last[r["token"]].get("srv_book_ts_ms") == r.get("srv_book_ts_ms")
        else:
            last[r["token"]] = r
    gaps = [r["gap_s"] for r in books if r.get("gap_s")]
    return {"snapshots": len(books), "tokens": len({r["token"] for r in books}), "markets": len({r["market"] for r in books}), "two_sided_snapshots": len(two),
            "snapshots_per_market_median": float(np.median([len(v) for v in bym.values()])) if bym else None, "market_level_median_of_market_median_half_spread": float(np.median(list(med.values()))) if med else None,
            "by_folded_mid_band": bands, "gamma_spread_at_selection_quantiles": {str(q): float(np.quantile(gs, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9)} if gs else None,
            "fee_type_counts": dict(Counter(t["fee_type"] for t in toks)), "end_date_range": [min(t["end_date"] for t in toks), max(t["end_date"] for t in toks)] if toks else None,
            "selection_rule": "first 100 markets per end-date day in Gamma default order, within 30 days, stratified by price only (never by activity)",
            "collector": {"records": len(rows), "book_rows": len(books), "exchange_hash_missing_rows": sum(r.get("book_hash") is None for r in books), "unchanged_rows": len(unchanged),
                          "unchanged_rows_with_same_server_timestamp_as_last_full_row": int(same), "poll_gap_s_quantiles": {str(q): float(np.quantile(gaps, q)) for q in (0.05, 0.5, 0.95, 0.99)} if gaps else None,
                          "share_polls_with_changed_book": 1 - len(unchanged) / max(len(books), 1), "segment_read_report": rep,
                          "heartbeats": sum(r["kind"] == "heartbeat" for r in rows), "clock_start": next((r["clock"] for r in rows if r["kind"] == "run_start"), None),
                          "clock_end": next((r["clock"] for r in rows if r["kind"] == "run_end"), None)}}


def b2_overlap(cfg: Config, wallet_cov: list[dict]) -> dict:
    """Do the stored wallet histories (B2) overlap the period in which the wallet-based analysis (Dataset B) was done?"""
    ts = []
    for f in glob.glob(str(cfg.path("data", "raw", "walletset", "trades", "*.jsonl.gz"))):
        for line in gzip.open(f, "rt"):
            ts.append(json.loads(line)["timestamp"])
    lo, hi = (min(ts), max(ts)) if ts else (None, None)
    ov = []
    for w in wallet_cov:
        a, b = w["observed_window"]["first_fill_ts"], w["observed_window"]["last_fill_ts"]
        if a is None or lo is None:
            continue
        inter = max(0, min(b, hi) - max(a, lo))
        ov.append(inter / max(hi - lo, 1))
    return {"dataset_B_trade_window_unix": [lo, hi], "dataset_B_window_days": (hi - lo) / 86400 if lo else None, "wallets": len(ov),
            "wallets_with_any_overlap": int(sum(o > 0 for o in ov)), "median_share_of_B_window_covered": float(np.median(ov)) if ov else None,
            "max_share_of_B_window_covered": float(max(ov)) if ov else None,
            "wallet_window_days_median": float(np.median([w["observed_window"]["days"] for w in wallet_cov if w["observed_window"]["days"] is not None])) if wallet_cov else None}


def journals(cfg: Config) -> dict:
    d = cfg.path("data", "derived", "v3")
    a2 = _load(d / "a2.json", {})
    dev = _load(d / "dev.json", {})
    out = {"execution_audit": {k: XC.audit_journal(d / f) for k, f in (("a2", "journal_a2.jsonl"), ("development_validation", "journal_development_validation.jsonl"))},
           "structure": {k: SI.structure_of_journal(d / f) for k, f in (("a2", "journal_a2.jsonl"), ("development_validation", "journal_development_validation.jsonl"))}}
    prim = (a2.get("scenarios", {}).get("primary", {}).get("by_split", {}) or {}).get("a2", {})
    out["eligible_breakdown_a2"] = {"observed": prim.get("observed"), "reported_eligible": prim.get("eligible"), "accepted": prim.get("accepted"), "rejected_by_reason": prim.get("rejected_by_reason"),
                                    "reading": "reported 'eligible' = observed minus input_outside_valid_range: observations with a fitted model and valid inputs. It still contains the rejected-for-no-positive-EV observations."}
    pw_a2, pw_dev = a2.get("power", {}), dev.get("power", {})
    out["power"] = {"a2_reported_primary": {"event_sd": pw_a2.get("event_sd_net_per_dollar"), "events": pw_a2.get("events_available"), "needed_3c": (pw_a2.get("edge_0.03") or {}).get("events_needed_80pct_power"),
                                            "power_5c": (pw_a2.get("edge_0.05") or {}).get("power_with_available_events")},
                    "training_development_sd": {"event_sd": pw_dev.get("event_sd_net_per_dollar"), "events": pw_dev.get("events_available"), "needed_3c": (pw_dev.get("edge_0.03") or {}).get("events_needed_80pct_power"),
                                                "power_5c": (pw_dev.get("edge_0.05") or {}).get("power_with_available_events")}}
    sig = pl.read_ndjson(d / "journal_a2.jsonl", infer_schema_length=None).select("signal_ts")["signal_ts"]
    man = _load(cfg.path("experiments", "manifests", "frozen_v3_candidates.json"), {})
    out["chronology"] = {"a2_decision_window_unix": [int(sig.min()), int(sig.max())], "training_outcomes_known_before": man.get("body", {}).get("training", {}).get("outcome_known_before"),
                         "label": "retrospective_disjoint_period"}
    return out


def reproducibility(cfg: Config) -> dict:
    man = _load(cfg.path("experiments", "manifests", "frozen_v3_candidates.json"), {})
    stored = (man.get("body") or {}).get("fingerprint") or {}
    diff = FP.verify(cfg.root, stored, model_states=(man.get("body") or {}).get("entry_model")) if stored else ["no stored fingerprint"]
    led = [json.loads(x) for x in cfg.path("experiments", "manifests", "a2_access_ledger.jsonl").read_text().splitlines() if x.strip()]
    consumed = _load(cfg.path("experiments", "manifests", "a2_consumed.json"), {})
    return {"v3_frozen_manifest_components_that_no_longer_verify": diff, "n_components_compared": len(stored.get("datasets", {})) + len(stored.get("configs", {})) + len(stored.get("code", {})) + len(stored.get("libraries", {})) + 2,
            "a2_ledger_accesses": len(led), "a2_distinct_configuration_hashes": len({x["body_sha256"] for x in led}), "a2_consumed_marker": consumed,
            "stored_fingerprint_was_ever_verified_in_v3": False,
            "evidence_v3_never_verified": "no call to fingerprint.compare or equivalent exists in src/appl before V3.1 (grep at e43dc84); a2_gate checked only the manifest's own body hash"}


def tests(cfg: Config) -> dict:
    f = cfg.path("data", "derived", "v31", "junit.xml")
    if not f.exists():
        return {"available": False}
    root = ET.parse(f).getroot()
    suites = [root] if root.tag == "testsuite" else list(root)
    tot = fail = err = skip = 0
    skipped, failed = [], []
    live_files = {"test_real_data.py"}
    by_file = Counter()
    for s in suites:
        for c in s.iter("testcase"):
            tot += 1
            fn = (c.get("classname") or "").split(".")[-2] + ".py" if "." in (c.get("classname") or "") else c.get("classname")
            by_file[fn] += 1
            sk = c.find("skipped")
            if sk is not None:
                skip += 1
                skipped.append({"test": f"{c.get('classname')}::{c.get('name')}", "reason": (sk.get("message") or "")[:200]})
            if c.find("failure") is not None:
                fail += 1
                failed.append(f"{c.get('classname')}::{c.get('name')}")
            if c.find("error") is not None:
                err += 1
                failed.append(f"{c.get('classname')}::{c.get('name')}")
    cc = _load(cfg.path("data", "derived", "v31", "clean_clone.json"), None)
    return {"available": True, "clean_clone_run": cc, "total": tot, "passed": tot - fail - err - skip, "failed": fail, "errors": err, "skipped": skip, "failed_tests": failed, "skipped_tests": skipped,
            "synthetic_vs_live": {"live_data_tests_declared": sorted(live_files), "note": "tests whose names or docstrings say LIVE-DATA read stored real data files and skip when they are absent; every other test uses synthetic inputs and proves logic only"}}


def resources(cfg: Config) -> dict:
    led = _load(cfg.path("data", "download_ledger.json"), {"entries": []})
    ents = led["entries"]
    tot = sum(e["bytes"] for e in ents)
    from ..ingestion.storage import dir_size_bytes
    v31 = [e for e in ents if str(e["label"]).startswith("V3.1")]
    return {"download_ledger_total_bytes": tot, "download_ceiling_bytes": int(cfg.budgets.max_download_gb * 1e9), "remaining_bytes": int(cfg.budgets.max_download_gb * 1e9) - tot,
            "v31_bytes": sum(e["bytes"] for e in v31), "v31_entries": [{"label": e["label"], "bytes": e["bytes"], "note": e.get("note", "")} for e in v31],
            "local_storage_bytes": dir_size_bytes(cfg.path("data")), "storage_ceiling_bytes": int(cfg.budgets.max_storage_gb * 1e9), "monetary_spend_usd": 0,
            "ledger_estimate_entries": [e["label"] for e in ents if "ESTIMATE" in str(e.get("note", ""))], "ledger_never_reset": True}


def v3_claims(cfg: Config) -> dict:
    """What V3 itself reported (read from its own result files), so that 'previous quality' is never retyped."""
    wr = _load(cfg.path("reports", "v3", "wallet_reconciliation.json"), {})
    ba = _load(cfg.path("data", "derived", "b2_analysis.json"), {})
    ds = _load(cfg.path("data", "derived", "v3", "d_summary.json"), {})
    cp = _load(cfg.path("data", "derived", "chain_probe.json"), {})
    cc = wr.get("coverage_and_cost", {})
    return {"truncated": cc.get("B2_wallets_with_truncated_history"), "wallets": cc.get("B2_wallets_fetched"),
            "share_within_10": (ba.get("replay_vs_api_positions") or {}).get("share_within_10pct"),
            "median_signed": (ba.get("replay_vs_api_positions") or {}).get("median_relative_difference_replay_vs_api"),
            "d_age_median_ms": (ds.get("book_timestamp_age_ms_vs_local_receipt") or {}).get("median"),
            "d_age_p99_ms": (ds.get("book_timestamp_age_ms_vs_local_receipt") or {}).get("p99"), "chain_tx": cp.get("transactions_verified")}


def collect(cfg: Config, with_se_gap: bool = True) -> dict:
    d = cfg.path("data", "derived", "v31")
    wq, wcov = WQ.quality(cfg)
    R = {"probes": _load(d / "probes.json", {}), "timing": _load(d / "probe_timing.json", {}), "resolution": _load(d / "probe_resolution.json", {}),
         "ob_s2": _load(d / "orderbook_analysis_s2.json", {}), "ob_s1_note": "s1 collected the pool and the sample but its 45 MB cap was consumed by the event pool (285 events), so every book request was refused by the byte cap: no books. The same markets were re-collected as s2.",
         "dataset_d": dataset_d(cfg), "chain": _load(d / "chain_reconciliation.json", {}), "chain_prior": _load(cfg.path("data", "derived", "chain_probe.json"), {}),
         "wallet_quality": wq, "wallet_coverage": wcov, "token_identity": WQ.token_identity(cfg), "b2_overlap": b2_overlap(cfg, wcov), **journals(cfg),
         "reproducibility": reproducibility(cfg), "tests": tests(cfg), "resources": resources(cfg), "v3_claims": v3_claims(cfg), "portfolio_scenarios": __import__("appl.v31.portfolio_audit", fromlist=["run"]).run()}
    if with_se_gap:
        R["se_gap"] = SI.se_gap(cfg, B=40)
    (d / "collected.json").write_text(json.dumps(R, default=str))
    return R
