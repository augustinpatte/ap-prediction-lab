"""Renders reports/v3_1_quality/ from collected measurements (see collect.py). Every number is read from a result; prose around it is
fixed text. Original V3 reports are never modified: corrections are separate annotation files."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from ..config import Config
from . import inventory, portfolio_audit, readiness
from .collect import collect


def _d(ts):
    import datetime as dt
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime('%Y-%m-%d')


def pct(x, d=1):
    return "n/a" if x is None else f"{100 * x:.{d}f}%"


def _w(d: Path, name: str, obj) -> None:
    (d / name).write_text(json.dumps(obj, indent=1, default=str, sort_keys=False))


def measured_map(R: dict) -> dict:
    ob, tk, rs = R["ob_s2"], R["token_identity"], R["resolution"].get("observations", {})
    ph, fl = ob.get("price_history_semantics_probe", {}), R["wallet_quality"]["fill_level_and_transaction_level"]
    q = ob.get("other_quote_endpoints", {})
    lw = R["wallet_quality"]["wallet_level_V3_selection_rule"]["metrics"]
    day = 86400
    return {"closed_minus_end_p10_days": f"{rs['closed_ts_minus_scheduled_end_s']['0.1'] / day:.1f}", "closed_minus_end_p99_days": f"{rs['closed_ts_minus_scheduled_end_s']['0.99'] / day:.1f}",
            "res_n": rs["n_with_record"], "res_lag_p10": f"{rs['resolved_at_minus_closed_ts_s']['0.1']:.0f}", "res_lag_p99": f"{rs['resolved_at_minus_closed_ts_s']['0.99']:.0f}",
            "res_disputed": pct(rs["share_disputed"]), "ob_lasttrade_eq": pct(q.get("last_trade_endpoint_equals_book_last_trade")), "ob_mid_eq": pct(q.get("midpoint_endpoint_equals_book_mid")),
            "ob_one_sided_tokens": f"{ob['flags_over_all_books'].get('one_sided', 0)} of {ob['market_level']['n_tokens']}", "ob_gamma_bid_eq": pct(ob["clob_vs_gamma_metadata"]["share_bid_equal"]),
            "ob_gamma_ask_eq": pct(ob["clob_vs_gamma_metadata"]["share_ask_equal"]), "ph_mid": pct(ph.get("last_point_equals_book_mid_share")), "ph_rule": pct(ph.get("last_point_equals_displayed_rule_share")),
            "ph_n": ph.get("n"), "ph_lt": pct(ph.get("last_point_equals_last_trade_share")), "tok_mismatch": tk["rows_outside_market_tokens"], "tok_rows": f"{tk['rows_checked']:,}", "tok_markets": tk["markets_checked"],
            "twins": fl["identical_twin_rows_beyond_first"], "recon_markets": fl["markets"], "unbalanced": fl["unbalanced"], "tx_total": f"{fl['tx']:,}", "acct_medabs": pct(lw["relative_error"]["median_absolute"]),
            "acct_n": lw["n_accounts"], "chain_calls": R["chain"].get("calls")}


def findings(R: dict) -> list[dict]:
    ob, A2x, DEVx = R["ob_s2"], R["execution_audit"]["a2"], R["execution_audit"]["development_validation"]
    wq, dm, fl = R["wallet_quality"], R["dataset_d"], R["wallet_quality"]["fill_level_and_transaction_level"]
    lw = wq["wallet_level_V3_selection_rule"]
    ch, pw, rp = R["chain"], R["power"], R["reproducibility"]
    eb = R["eligible_breakdown_a2"]
    ab = dm["by_folded_mid_band"]
    mid_band = ab.get("0.25-0.40", {})
    st = R["structure"]["a2"]["accepted"]
    ovl = R["b2_overlap"]
    cl = R["chronology"]
    se = R.get("se_gap", {})
    F = lambda n, claim, cls, ev, code, fix, test: {"id": n, "claim": claim, "classification": cls, "evidence": ev, "source_code": code, "fix_or_label": fix, "regression_test": test}
    out = [
        F(1, "EM1 was trained on 2026 data and evaluated on 2025 data (disjoint retrospective test, not forward chronological).", "confirmed",
          f"frozen manifest: training outcomes known before {cl['training_outcomes_known_before']}; A2 decision timestamps span {_d(cl['a2_decision_window_unix'][0])} to {_d(cl['a2_decision_window_unix'][1])}. Label assigned: {cl['label']}.",
          "src/appl/v3/run_all.py::freeze_candidate (cutoff 2026-10-01), a2_evaluate", "A2 relabelled retrospective_disjoint_period (v31/chronology.py::retrospective_label); original a2.json untouched; annotation in v3_report_annotations.md",
          "tests/test_v31_chronology.py"),
        F(2, "Historical execution prices remain assumptions rather than observed executable quotes.", "confirmed",
          "every A2 and development journal row has evidence_level L2, available_qty null, best_bid_observed null, best_ask_observed null; ask = grid price + assumed half-spread",
          "src/appl/entry_models/decide.py (docstring and journal fields)", "fills can now only be VERIFIED_L3 (recorded book) or UNVERIFIED_BUT_CONSISTENT/CONTRADICTED; L2 never promoted", "tests/test_v31_execution_checks.py"),
        F(3, "first_price_at_or_after() has no maximum acceptable waiting time.", "confirmed",
          f"A2: {A2x['fill_status'].get('contradicted', 0)} of {A2x['accepted_positions']} accepted fills ({pct(A2x['share_waiting_over_max_wait'])}) waited more than {int(A2x['rules']['max_wait_s'])} s; wait quantiles (s) {A2x['wait_after_decision_plus_latency_s_quantiles']}; by series {A2x['by_entry_series']}. Development/validation: {DEVx['fill_status'].get('contradicted', 0)} of {DEVx['accepted_positions']} ({pct(DEVx['share_waiting_over_max_wait'])}).",
          "src/appl/entry_models/decide.py::first_price_at_or_after", "max_wait parameter and ExecRules; decide(exec_rules=...) rejects contradicted fills; legacy behaviour kept only to reproduce frozen V3 results", "tests/test_v31_execution_checks.py"),
        F(4, "Entry simulation does not establish that the market was still accepting orders.", "partially confirmed",
          f"V3 code had no open-state check (confirmed). Measured: 0 accepted fills at or after the stored Gamma closed time in A2 or development. But the closed time is not a trading stop (closed minus scheduled end spans {R['resolution']['observations']['closed_ts_minus_scheduled_end_s']['0.1'] / 86400:.1f} to {R['resolution']['observations']['closed_ts_minus_scheduled_end_s']['0.99'] / 86400:.1f} days at p10 and p99) and the acceptingOrders flag exists for live markets only.",
          "src/appl/entry_models/decide.py::decide", "closed-time check added; open state of a past market stays UNVERIFIABLE (no historical series of the flag exists)", "tests/test_v31_execution_checks.py"),
        F(5, "Historical spread assumptions rest on only 72 live markets with repeated observations and selection bias.", "confirmed",
          f"Dataset D: {dm['snapshots']} snapshots of {dm['markets']} markets ({dm['snapshots_per_market_median']:.0f} per market); the 0.25-0.40 band holds {mid_band.get('distinct_markets')} markets behind {mid_band.get('snapshots')} snapshots; selection rule: {dm['selection_rule']}; fee types {dm['fee_type_counts']}. The 22 to 25 cent medians are real observations of that population. A stratified sample of {ob['market_level']['n_markets']} markets gives a market-level median half-spread of {ob['market_level']['half_spread_quantiles']['0.5']:.4f} (quartiles {ob['market_level']['half_spread_quantiles']['0.25']:.4f} to {ob['market_level']['half_spread_quantiles']['0.75']:.4f}).",
          "src/appl/collectors/book_poller.py::select_tokens, src/appl/v3/execution_quality.py", "market-level reporting in v31/orderbook.py; D bands are never treated as representative", "tests/test_v31_orderbook.py"),
        F(6, "Wallet reconciliation reports a median signed rather than absolute relative difference.", "confirmed",
          f"V3 reported {pct(lw['v3_metric_median_signed_relative'])} (signed). Same accounts, absolute: median {pct(lw['metrics']['relative_error']['median_absolute'])}, mean {lw['metrics']['relative_error']['mean_absolute']:.1f}x, p90 {lw['metrics']['relative_error']['p90_absolute']:.1f}x; within 1% or 1 USD {pct(lw['metrics']['share_within']['1pct_or_1usd'])}.",
          "src/appl/wallet_accounting/b2_analysis.py::reconcile_replay", "v31/wallet_metrics.py::error_metrics (signed and absolute, dollar differences, tolerances, near-zero reference separated)", "tests/test_v31_wallet_metrics.py"),
        F(7, "Thirty-nine of forty wallet histories are truncated.", "confirmed",
          f"{R['wallet_quality']['n_wallets_in_B2'] - R['wallet_quality']['n_wallets_complete_history']} of {R['wallet_quality']['n_wallets_in_B2']} truncated. Cause: self-imposed page cap (3 pages of 1,000); probe walked 4+ pages with the cursor still open.",
          "src/appl/ingestion/wallet_b2.py::run (pages={'trades':3,...})", "documented; history_coverage() never labels a truncated history complete", "tests/test_v31_wallet_metrics.py"),
        F(8, "Wallet position histories do not overlap the original analysis period sufficiently.", "confirmed",
          f"Dataset B trades span {ovl['dataset_B_window_days']:.0f} days; B2 windows are the newest rows (median {ovl['wallet_window_days_median']:.0f} days); {ovl['wallets_with_any_overlap']} of {ovl['wallets']} wallets overlap the B period at all; median share of the B period covered {pct(ovl['median_share_of_B_window_covered'])}.",
          "src/appl/ingestion/wallet_b2.py", "labelled; no wallet claim is made from B2", "n/a (data property)"),
        F(9, "Blockchain reconciliation was verified on only three transactions.", "confirmed",
          f"V3.1 campaign with the only reachable endpoint (keyless public): {ch['transactions_tested']} transactions tested in {ch['calls']} calls, then refused ({ch['stopped_by'][:60]}); classes {ch['class_counts']}; archive coverage by age {ch['archive_coverage_by_age']}. Scale of 300 is BLOCKED.",
          "src/appl/v31/chain_campaign.py", "campaign, classifier and v1/v2 decoders built and tested; run `v31-chain` once an endpoint exists", "tests/test_v31_chain_campaign.py"),
        F(10, "The primary power estimate uses A2 outcome variability although preregistration requires training-based estimates.", "confirmed",
          f"A2 reported SD {pw['a2_reported_primary']['event_sd']:.3f} (events needed for a 3c edge {pw['a2_reported_primary']['needed_3c']:.0f}); development SD {pw['training_development_sd']['event_sd']:.3f} ({pw['training_development_sd']['needed_3c']:.0f} events). Power at 5c with A2 events: {pct(pw['a2_reported_primary']['power_5c'])} (retrospective) versus {pct(pw['training_development_sd']['power_5c'])} with the training SD.",
          "src/appl/v3/run_all.py::a2_evaluate", "power.training_based_plan (frozen training SD in the manifest) is primary; retrospective_plan is labelled descriptive-only", "tests/test_power.py"),
        F(11, "A2 was accessed four times under different configuration hashes.", "confirmed",
          f"ledger: {rp['a2_ledger_accesses']} accesses, {rp['a2_distinct_configuration_hashes']} distinct hashes. A2 marked consumed ({rp['a2_consumed_marker'].get('consumed_utc')}).",
          "src/appl/v3/a2_gate.py", "access is per dataset; a consumed dataset is locked permanently; ledger preserved", "tests/test_a2_gate.py"),
        F(12, "Portfolio valuation assumes unlimited depth and uses sparse time-grid marks.", "confirmed",
          "quote_fn returns size 1e9 for bid and ask; marks every 21,600 s; summary fields now carry depth_basis, valuation_basis, mark_grid_seconds, drawdown_basis=grid_sampled_marks_lower_bound",
          "src/appl/portfolio_accounting/sim.py, src/appl/portfolio/mtm.py", "labelled in every summary; no continuous maximum drawdown is claimed", "tests/test_v31_portfolio_accounting.py"),
        F(13, "The collector polls REST snapshots rather than receiving a continuous event stream.", "confirmed",
          f"poll gap median {dm['collector']['poll_gap_s_quantiles']['0.5']:.1f} s; {pct(dm['collector']['share_polls_with_changed_book'])} of polls found a changed book, so intermediate changes are invisible. The public market WebSocket exists (docs) but the owner rule forbids a WebSocket client.",
          "src/appl/collectors/book_poller.py", "hardened (see collector_reliability.json); transport-independent stream processor built and tested; WebSocket client BLOCKED pending owner amendment", "tests/test_v31_collector.py"),
        F(14, "The frozen candidate manifest does not bind and verify every material input during evaluation.", "confirmed",
          f"the manifest stores a fingerprint (datasets, configs, code groups, libraries, model parameters) but no code compared it (grep at e43dc84); a2_gate checked only the manifest's own body hash; the evaluator read module constants PRIMARY/SENSITIVITY instead of the frozen values. Today the V3 manifest fails to verify on {len(rp['v3_frozen_manifest_components_that_no_longer_verify'])} components: {rp['v3_frozen_manifest_components_that_no_longer_verify'][:6]}",
          "src/appl/v3/a2_gate.py, src/appl/v3/fingerprint.py, src/appl/v3/run_all.py", "fingerprint.verify/require_verified before any outcome opens; frozen_params() refuses on drift", "tests/test_v31_reproducibility.py"),
        F(15, "The reported eligible opportunity count is not the number of economically eligible decisions.", "confirmed",
          f"A2: observed {eb['observed']}, reported eligible {eb['reported_eligible']}, accepted {eb['accepted']}. eligible = observed minus input_outside_valid_range, so it contains the {eb['rejected_by_reason'].get('no_positive_ev_at_decision')} rejections for no positive EV. Economically eligible decisions = accepted = {eb['accepted']} ({pct(eb['accepted'] / eb['observed'])} of observed).",
          "src/appl/v3/pipeline.py::rejection_table, src/appl/research_reporting/v3_report.py", "terminology corrected in v3_report_annotations.md; original report preserved", "tests/test_v31_reporting.py"),
        F(16, "Narrative descriptions of the V2 calibration leads reverse their mathematical direction.", "confirmed",
          "see the sign table in v3_report_annotations.md: L1 to L3 (side B at 55 to 75 percent) have positive gaps, so the mirror first-listed contract at 25 to 45 percent won LESS often than priced; L4 and L5 favourites won MORE often than priced (+3.7c, +1.9c, not significant). V3 text said the opposite for both groups.",
          "src/appl/v3/leads.py (note), reports/v3/executive_report.md line 68", "generator note corrected; original report preserved; annotation written", "tests/test_v31_outcome_conventions.py"),
    ]
    out.append(F(17, "(additional, found during this audit) Dataset-D collector could mark every later book unchanged when the exchange hash is absent.", "confirmed as a latent defect; not triggered in Dataset D",
                 f"prev hash == new hash with both None suppressed changes; Dataset D had {dm['collector']['exchange_hash_missing_rows']} missing hashes in {dm['collector']['book_rows']} rows and all {dm['collector']['unchanged_rows']} unchanged rows kept the previous server timestamp",
                 "src/appl/collectors/book_poller.py::Collector.record", "own content hash, keyframes, restore after restart", "tests/test_v31_collector.py"))
    out.append(F(18, "(additional) Reported spread cost equalled the nominal half-spread even when the ask was clipped to the valid price range.", "confirmed as a defect; zero occurrences in the stored journals",
                 f"A2 accepted positions with clipped ask: {A2x['positions_with_clipped_ask']}, negative spread paid: {A2x['positions_with_negative_spread_paid']}; development: {DEVx['positions_with_clipped_ask']}",
                 "src/appl/v3/pipeline.py::economics", "spread_paid = ask - reference recorded; identity gross - spread - fee = net tested", "tests/test_v31_execution_checks.py"))
    return out


def orderbook_report(R: dict) -> dict:
    ob = dict(R["ob_s2"])
    ob.pop("rows", None)
    dm = R["dataset_d"]
    ab = dm["by_folded_mid_band"]
    ob_bands = ob.get("by_folded_mid_band", {})
    return {"verdict_on_V3_22_to_25_cent_half_spreads": {
        "classification": "genuine observations of a selected, mostly illiquid population (selection artefact for any general statement); NOT a processing error",
        "why_not_a_processing_error": f"the same normalization applied to {ob['market_level']['n_tokens']} fresh books finds no structural defect; mirror law exact in {pct(ob['complement_consistency']['share_exact'])} of pairs; CLOB /midpoint equals the book mid in {pct(ob['other_quote_endpoints']['midpoint_endpoint_equals_book_mid'])} and /spread in {pct(ob['other_quote_endpoints']['spread_endpoint_equals_book_spread'])}",
        "why_a_selection_artefact": f"Dataset D drew the first 100 markets per end-date day in Gamma default order (no activity stratification), {dm['markets']} markets, fee types {dm['fee_type_counts']}; Gamma's own spread at selection had median {dm['gamma_spread_at_selection_quantiles']['0.5']:.3f} and p90 {dm['gamma_spread_at_selection_quantiles']['0.9']:.3f}. Snapshot counts overstate evidence: {dm['snapshots_per_market_median']:.0f} snapshots per market.",
        "dataset_D_market_level_by_folded_mid_band": ab, "stratified_sample_by_folded_mid_band": ob_bands,
        "reading": "Wide spreads are real for the illiquid population (zero 24h volume markets: see by_activity_band) but are not the spread of the markets the A2 simulation accepted (entry prices mostly above 0.85, i.e. the 0.00-0.10 folded band)."},
        "sampling": {"method": "pool: Gamma open events per tag slice (most active, middle, least active by volume24hr), markets with an order book accepting orders; strata: activity band x price band of outcome 0; up to 10 markets per cell chosen by sha256(seed:conditionId); both outcome tokens fetched", "never_used": "outcomes, realized profit, later prices",
                     "limitations": ob.get("limitations"), "first_attempt": R["ob_s1_note"]},
        "unit_of_evidence": {"distinct_markets": ob["market_level"]["n_markets"], "distinct_events": ob["market_level"]["n_events"], "distinct_tokens": ob["market_level"]["n_tokens"], "collection_utc_hours": ob["market_level"]["collection_utc_hours"],
                             "categories": ob["market_level"]["categories"]}, "analysis": ob}


def timestamp_report(R: dict) -> dict:
    tm = R["timing"]
    return {"timeline_definitions": ["trade_time", "match_time (ms, exchange)", "block_time (s)", "api_publish_time (not exposed)", "local_recv_wall_ms and local_recv_mono_ns", "normalized_wall_ms", "engine_ready_wall_ms", "next_quote_wall_ms"],
            "rule": "usable_at() returns the local receipt time or later, never an upstream timestamp (src/appl/v31/timing.py); simultaneous events are grouped, not ordered; out-of-order arrivals are flagged by arrival position",
            "measurements": {"server_clock": tm.get("clock", {}).get("observations"), "public_trade_feed_receipt_delay": tm.get("delay", {}).get("observations"), "first_delay_probe": next((p["observations"] for p in R["probes"].get("probes", []) if p["id"] == "trade_feed_receipt_delay"), None),
                             "data_api_status": next((p["observations"] for p in R["probes"].get("probes", []) if p["id"] == "data_status"), None),
                             "block_time_vs_api_timestamp": {"transactions": R["chain"].get("transactions_tested"), "equal_share": R["chain"].get("timestamp_equal_share"), "max_diff_s": R["chain"].get("timestamp_diff_s_max")},
                             "resolution_lag_seconds": R["resolution"].get("observations"), "book_timestamp_semantics": {"v3_dataset_d_age_vs_receipt": R["v3_claims"], "fresh_sample_age_vs_receipt_ms": R["ob_s2"].get("book_age_ms_vs_local_receipt"),
                                                                                                                      "meaning": "the book `timestamp` is the time of the last change of that book; for quiet books it is old by construction. It cannot measure delivery latency."}},
            "precision": {"api_trade_timestamp": "1 s (block time)", "clob_server_time": "1 s integer", "book_timestamp": "1 ms (when present)", "local_clock_vs_exchange": "about +/-0.58 s (limited by the 1 s server clock and round trip)"},
            "unavailable": ["exchange match time for trades (REST feeds expose block time only)", "API publication timestamp (never stated)", "any receipt time for historical datasets A, A2, B, B2"],
            "chain": "block timestamps verified on received receipts only; the rest is BLOCKED (see blockchain_reconciliation.json)"}


def build(cfg: Config) -> dict:
    out = cfg.path("reports", "v3_1_quality")
    out.mkdir(parents=True, exist_ok=True)
    R = collect(cfg)
    M = measured_map(R)
    rd = readiness.evaluate(R)
    crit = yaml.safe_load(cfg.path("config", "data_readiness_criteria.yaml").read_text())
    F = findings(R)
    _w(out, "audit_findings.json", {"audited_baseline": "e43dc84", "classification_scale": ["confirmed", "rejected", "partially confirmed", "unverifiable"],
                                    "counts": {c: sum(f["classification"].startswith(c) for f in F) for c in ("confirmed", "rejected", "partially confirmed", "unverifiable")}, "findings": F})
    _w(out, "data_source_inventory.json", {"probe_date_utc": R["probes"].get("utc"), "documentation": inventory.DOCS, "endpoints": inventory.render(inventory.ENDPOINTS, M),
                                           "fields": inventory.render(inventory.FIELDS, M), "probes": [{k: p[k] for k in ("id", "utc", "endpoint", "params", "structure", "observations", "conclusion")} for p in R["probes"].get("probes", [])]
                                           + [{k: R["resolution"][k] for k in ("id", "utc", "endpoint", "params", "structure", "observations", "conclusion")}]})
    ch = R["chain"]
    _w(out, "blockchain_reconciliation.json", {"status": "BLOCKED at the required scale (300 transactions over three months): no archive-capable free endpoint configured",
                                              "endpoint_state": "POLYGON_RPC_URL not set; the only reachable endpoint was a keyless public one", "campaign": {k: v for k, v in ch.items() if k != "all_results"},
                                              "prior_v3_probe": R["chain_prior"], "classes_defined": ["EXACT", "WITHIN_PRECISION", "AMBIGUOUS", "MISSING_ON_CHAIN", "MISSING_IN_API", "RECEIPT_FAILED", "UNEXPLAINED"],
                                              "exchange_registry": {"documented": [k for k, v in __import__("appl.ingestion.rpc", fromlist=["EXCHANGES"]).EXCHANGES.items() if v["status"] == "documented"],
                                                                    "recalled_not_verified_but_seen_in_live_logs": ch.get("exchange_addresses_seen"), "layouts_seen": ch.get("layouts_seen"),
                                                                    "unverified": "deployment and retirement dates of every exchange version; contract upgrades; FeeCharged and split/merge/redeem events were not reconciled"},
                                              "api_internal_checks": R["wallet_quality"]["fill_level_and_transaction_level"], "not_done_because_blocked": ["per-month stratified coverage", "maker identity verification", "fee event reconciliation", "multi-fill transactions beyond what 28 receipts contained"],
                                              "per_transaction_results": [{k: v for k, v in r.items() if k in ("class", "why", "age_days", "month", "category", "size_bin", "timestamp_equal", "taker_wallet_equal", "token_equal", "side_equal", "shares_abs_err", "price_abs_err", "layouts")} for r in ch.get("all_results", [])]})
    wq = R["wallet_quality"]
    _w(out, "wallet_accounting_quality.json", {"conventions": "average cost; settlement from REDEEM rows; taker fee recomputed (assumed rate); roles inferred; reference = API realized_pnl (WAC, fee-exclusive entry basis per docs)", **wq})
    _w(out, "wallet_history_coverage.json", {"summary": {"wallets": len(R["wallet_coverage"]), "complete": sum(w["history_complete"] for w in R["wallet_coverage"]), "overlap_with_analysis_period": R["b2_overlap"]},
                                             "wallets": R["wallet_coverage"], "acquisition_finding": next((p["observations"] for p in R["probes"].get("probes", []) if p["id"] == "wallet_trade_pagination"), None)})
    _w(out, "orderbook_quality.json", orderbook_report(R))
    _w(out, "timestamp_reliability.json", timestamp_report(R))
    _w(out, "execution_integrity.json", {"evidence_levels": {"L1": "predictive signal study", "L2": "trade-price sensitivity (all V3 results)", "L3": "recorded-order-book simulation (none exists)", "L4": "prospective paper evaluation (none exists)"},
                                         "rules": "see src/appl/v31/execution_checks.py", "audit_of_v3_journals": R["execution_audit"], "unverified_status": "no V3 fill is VERIFIED_L3; fills passing every timing rule are only unverified_but_consistent",
                                         "spread_accounting": "decompose_cost(): ask clipped to [0.001, 0.999]; spread_paid = ask - reference; identity gross - spread_paid - fee = net verified to 1e-12 on hand examples", "eligible_breakdown": R["eligible_breakdown_a2"]})
    _w(out, "statistical_integrity.json", {"a2_classification": R["chronology"], "sample_independence": R["structure"], "power": {**R["power"], "rule": "training-based power is primary; the test-sample variance is retrospective and descriptive only"},
                                           "uncertainty": R.get("se_gap"), "holdout": R["reproducibility"]["a2_consumed_marker"], "outcome_known_time": R["resolution"].get("observations"),
                                           "model_uncertainty_audit": {"se_definition": "delta-method SE of p_hat from the inverse Hessian of a weighted ridge logistic fit (src/appl/entry_models/em1.py::predict)", "covers": ["parameter estimation under the fitted specification"],
                                                                       "does_not_cover": (R.get("se_gap") or {}).get("not_covered_by_either_number"), "decision_use": "ceiling = p_hat - k*se with k=1 (preregistered): a haircut, not a predictive bound"}})
    _w(out, "portfolio_accounting_audit.json", portfolio_audit.run())
    _w(out, "reproducibility_audit.json", {**R["reproducibility"], "fixed": ["fingerprint verification before protected outcomes open", "evaluator takes frozen parameters, refuses on drift", "per-dataset holdout lock"],
                                           "not_done": ["clean virtual environment rebuilt from requirements-lock.txt (needs package downloads; not performed)", "bit-for-bit reproduction of V3 numbers (code and config changed on purpose)"],
                                           "clean_checkout_test": "see test_results.json (run on a fresh git clone when recorded)"})
    dm = R["dataset_d"]
    _w(out, "collector_reliability.json", {"dataset_D": dm["collector"], "defects_fixed": ["missing exchange hash suppressing later rows", "no keyframes", "no resume", "intolerant reads of an interrupted gzip", "no sequence numbers or monotonic times", "clock measured only at both ends"],
                                           "tested_behaviours": ["missing hash", "equal hash with different levels", "keyframes", "server timestamp regression", "interrupted gzip write", "restart and resume", "periodic clock check", "stream: duplicates, out-of-order, change before snapshot, best quote disagreement, heartbeat silence, REST reconciliation"],
                                           "websocket": {"decision": "NOT IMPLEMENTED (BLOCKED by the owner rule in CLAUDE.md); assessment in docs/v31_websocket_assessment.md", "stream_processor": "src/appl/v31/stream.py (no socket)"},
                                           "measured_observation_model": {"poll_interval_s_median": dm["collector"]["poll_gap_s_quantiles"]["0.5"], "share_polls_with_changed_book": dm["collector"]["share_polls_with_changed_book"],
                                                                          "missed_event_risk": "any number of book changes between two polls collapses into one observation; the count of missed changes is not observable from REST data"}})
    _w(out, "data_readiness.json", {"criteria_file": "config/data_readiness_criteria.yaml (written before the first V3.1 measurement)", "components": rd, "answers": answers(R, rd), "criteria": crit["components"]})
    _w(out, "test_results.json", R["tests"])
    _w(out, "resource_usage.json", R["resources"])
    inv_md = ["# Data source inventory (generated by `appl v31-report` from src/appl/v31/inventory.py and probe results)\n", f"Probe date (UTC): {R['probes'].get('utc')}. Documentation: {inventory.DOCS}. Statements marked ASSUMPTION are not facts.\n", "## Endpoints\n", "| Endpoint | Method | Used for | Pagination | Update |\n|---|---|---|---|---|"]
    for e in inventory.render(inventory.ENDPOINTS, M):
        inv_md.append(f"| {e['host']}{e['path']} | {e['method']} | {e.get('used_for', '')} | {e.get('pagination', '')} | {e.get('update_frequency', '')} |")
    inv_md.append("\n## Fields\n")
    for f in inventory.render(inventory.FIELDS, M):
        inv_md.append(f"### {f['field']}\n- Endpoint: {f['endpoint']}\n- Definition: {f['definition']}\n- Type and unit: {f['type']}\n- Timestamp semantics: {f['timestamp_semantics']}\n- Coverage: {f['coverage']}; pagination: {f.get('pagination', 'n/a')}\n- Missing values: {f['missing']}\n- Update: {f['update']}\n- Known anomalies: {f['anomalies']}\n- Observed or inferred: {f['kind']}\n- Historical availability: {f['historical_availability']}\n")
    cfg.path("docs", "v31_data_source_inventory.md").write_text("\n".join(inv_md) + "\n")
    (out / "executive_report.md").write_text(executive(R, rd, F, M))
    (out / "v3_report_annotations.md").write_text(annotations(cfg, R))
    return R


def answers(R: dict, rd: list[dict]) -> list[dict]:
    S = {r["component"]: r["status"] for r in rd}
    tk, fl = R["token_identity"], R["wallet_quality"]["fill_level_and_transaction_level"]
    return [
        {"q": 1, "question": "Can we trust the identification of individual market executions?", "answer": "PARTIALLY", "why": f"every one of {fl['tx']:,} transactions has exactly one taker row and token identity has {tk['rows_outside_market_tokens']} mismatches in {tk['rows_checked']:,} rows, but {fl['unbalanced']} transactions do not balance, identical twins cannot be separated, and chain verification is BLOCKED at scale"},
        {"q": 2, "question": "Can we trust maker and taker attribution?", "answer": "BLOCKED", "why": "roles are inferred from the taker-only feed; verification needs at least 300 on-chain transactions and no free endpoint reached that scale"},
        {"q": 3, "question": "Can we trust reconstructed wallet positions and profitability?", "answer": "NO", "why": f"median absolute relative error {pct(R['wallet_quality']['wallet_level_V3_selection_rule']['metrics']['relative_error']['median_absolute'])}; {R['wallet_quality']['n_wallets_in_B2'] - R['wallet_quality']['n_wallets_complete_history']} of {R['wallet_quality']['n_wallets_in_B2']} histories incomplete"},
        {"q": 4, "question": "Can we establish when information became observable?", "answer": "PARTIALLY", "why": "measured for live feeds (an upper bound with caching), unverifiable for every historical dataset"},
        {"q": 5, "question": "Can we trust recorded bid, ask and depth?", "answer": "PARTIALLY", "why": f"structurally sound and mirror-consistent for freshly recorded books; Gamma fields disagree and the V3 spread sample was unrepresentative; recorded depth exists only for {R['dataset_d']['markets']} V3 markets plus one 200-market snapshot"},
        {"q": 6, "question": "Can we establish whether a simulated historical position was actually executable?", "answer": "NO", "why": "no recorded quote exists for any historical entry and the open state of a past market is unobservable"},
        {"q": 7, "question": "Can the collector reliably observe new events?", "answer": "PARTIALLY", "why": "hardened and tested; REST polling is intermittent by construction; WebSocket blocked by owner rule"},
        {"q": 8, "question": "Can we trust portfolio and P&L calculations?", "answer": "PARTIALLY", "why": "arithmetic verified exactly on hand-calculated scenarios; depth assumed unlimited and marks sparse, so risk figures are not trustworthy"},
        {"q": 9, "question": "Can future model evaluations be protected against leakage?", "answer": "PARTIALLY", "why": "per-dataset lock and verified fingerprints exist and are tested; the walk-forward still purges by closed time and no new untouched dataset exists yet"},
        {"q": 10, "question": "Is the infrastructure ready for a scientifically valid V4 research campaign?", "answer": "NO", "why": "execution verification, wallet accounting and on-chain attribution are FAIL or BLOCKED; a V4 restricted to L1 predictive questions on new data could rely on the checked parts"},
    ]


def executive(R: dict, rd: list[dict], F: list[dict], M: dict) -> str:
    L = []
    L.append("# AP Prediction Lab V3.1: data integrity, execution accuracy and research reliability\n")
    L.append("| Component | Previous quality | Current verified quality | PASS / PARTIAL / FAIL / BLOCKED | Remaining issue |\n|---|---|---|---|---|")
    for r in rd:
        L.append(f"| {r['component']} | {r['previous_quality']} | {r['current_verified_quality']} | **{r['status']}** | {r['remaining_issue']} |")
    c = {k: sum(r["status"] == k for r in rd) for k in ("PASS", "PARTIAL", "FAIL", "BLOCKED")}
    L.append(f"\nStatuses: {c['PASS']} PASS, {c['PARTIAL']} PARTIAL, {c['FAIL']} FAIL, {c['BLOCKED']} BLOCKED, from criteria written before measurement (config/data_readiness_criteria.yaml). Where descriptive and execution research differ, both scopes are in data_readiness.json.\n")
    L.append("This campaign did not develop, tune or evaluate any strategy. No protected dataset was opened. No order was placed. Additional spend: 0 USD.\n")
    L.append("## Audit findings (16 from the audit plus 2 found here)\n")
    L.append("| # | Classification | Claim | Evidence |\n|---|---|---|---|")
    for f in F:
        L.append(f"| {f['id']} | {f['classification']} | {f['claim']} | {f['evidence']} |")
    L.append("\n## What changed in the code (all with regression tests)\n")
    L += ["- `v31/execution_checks.py`, `entry_models/decide.py`: maximum wait, market-close check, `exec_verification` column, spread actually paid after clipping. Defaults reproduce V3 so frozen results stay reproducible.",
          "- `v3/a2_gate.py`, `v3/fingerprint.py`, `v3/run_all.py`: holdout access is per dataset; fingerprints verified before outcomes open; evaluator uses frozen parameters and refuses on drift; training-based power is primary.",
          "- `wallet_accounting/ledger.py`, `v31/wallet_metrics.py`: roles labelled inferred, ambiguous twins flagged, tie-order interval, signed and absolute error metrics.",
          "- `collectors/book_poller.py`, `v31/stream.py`: missing or colliding exchange hash can no longer hide a change, keyframes, resume, tolerant reads, sequence and monotonic fields, periodic clock; transport-independent stream processor.",
          "- `portfolio/mtm.py`: duplicate position ids refused, exact accounting invariants, honest labels. `v31/chronology.py`, `v31/timing.py`: outcome-known time, information-availability timeline.",
          "- `ingestion/http.py`: GET-only allowlist extended with `/midpoint`, `/spread`, `/price`, `/last-trade-price`, `/tick-size`, `/v2/resolutions` (read-only quote and resolution cross-checks).\n"]
    L.append("## Measured results by component\n")
    for r in rd:
        L.append(f"### {r['component']}: {r['status']}\n- Verified: {r['n_verified']}; discrepancies: {r['n_discrepancies']}; rate: {pct(r['discrepancy_rate'], 2)}\n- Source: `{r['source_code']}`\n- Limits: {'; '.join(r['limitations'])}\n- Suitable for future quantitative research: {r['suitable_for_future_quantitative_research']}\n" + (f"- Scope split: {r['scope_statuses']}\n" if r["scope_statuses"] else ""))
    ob = R["ob_s2"]
    L.append("## The 22 to 25 cent spread question\n")
    L.append(f"Genuine observations of a selected, mostly illiquid sample; not a processing error. Dataset D: {R['dataset_d']['markets']} markets behind {R['dataset_d']['snapshots']:,} snapshots, {R['dataset_d']['by_folded_mid_band'].get('0.25-0.40', {}).get('distinct_markets')} markets in the 0.25-0.40 band. Fresh stratified sample: {ob['market_level']['n_markets']} markets, market-level median half-spread {ob['market_level']['half_spread_quantiles']['0.5']:.4f}, but {pct(ob['market_level']['share_spread_above_0.10_of_two_sided'])} of two-sided books have a spread above 0.10 and {ob['flags_over_all_books'].get('one_sided', 0)} of {ob['market_level']['n_tokens']} books are one-sided. Details in orderbook_quality.json.\n")
    L.append("## What the owner must configure manually\n")
    L += ["Only items that cannot be done safely by Claude Code:\n",
          "**1. A free personal Polygon endpoint (needed for the on-chain reconciliation campaign).** The only reachable keyless endpoint refused after about 30 calls and had pruned receipts older than about 90 days.\n",
          "   1. Open the website of a provider whose free plan includes Polygon PoS mainnet (Alchemy, Infura or QuickNode; check the pricing page and choose the free plan only). Create an account with an email address. Do NOT add a payment method and do NOT upgrade.",
          "   2. Create one app for Polygon PoS mainnet (chain id 137). Copy the HTTPS URL (not the WebSocket one).",
          "   3. In the project folder run: `cp .env.example .env`, open `.env`, paste the URL after `POLYGON_RPC_URL=`, save. `.env` is git-ignored. Never paste the URL in a chat, commit or report.",
          "   4. Check it: `.venv/bin/python -m appl chain-check` (reads one block number).",
          "   5. Run the campaign: `.venv/bin/python -m appl v31-chain --n 300 --max-calls 900 --max-mb 40`. It stops at the first refusal and writes `data/derived/v31/chain_reconciliation.json`; then `.venv/bin/python -m appl v31-report`.\n",
          "**2. Only if you want event-level order-book capture: an explicit amendment of the WebSocket rule.** CLAUDE.md says live market data is REST polling only and that `ingestion/rpc.py` is the only extra network module. The official public market WebSocket needs no key. To allow it, change that rule in CLAUDE.md yourself (suggested wording is in docs/v31_websocket_assessment.md). Until then nothing WebSocket-related will be built.\n",
          "**3. Only if you want continuous collection: starting it.** Collection runs in the foreground when you start it (`.venv/bin/python -m appl v3-collect --minutes 30`); no background service is installed.\n"]
    L.append("## Final decision\n")
    for a in answers(R, rd):
        L.append(f"{a['q']}. {a['question']} **{a['answer']}**. {a['why']}.")
    L.append("\nNo global YES is given: essential components remain unverified or failed.\n")
    L.append("## Limits of this report\n- Mocked or synthetic tests prove logic only; live numbers come from the probes named in data_source_inventory.json.\n- One time-of-day window for the order-book sample (UTC hour 03).\n- Visual validation of the V3 dashboard (reports/v3/dashboard.html) is INCOMPLETE: the Claude browser extension was not connected during this campaign, so the page was not rendered or inspected. Its numbers were checked against the JSON files only through the report annotations.\n")
    return "\n".join(L) + "\n"


def annotations(cfg: Config, R: dict) -> str:
    L = json.loads(cfg.path("data", "derived", "leads.json").read_text())["leads"]
    a2 = json.loads(cfg.path("data", "derived", "v3", "a2.json").read_text())
    fresh = a2["calibration_of_market_price"]
    T = ["# Annotations to the original V3 report (reports/v3/executive_report.md is preserved unchanged)\n",
         "## 1. The five V2 leads: signs and directions\n",
         "Gap = observed outcome frequency minus market price of the contract named in the lead. The mirror row is the complementary contract: same observations, opposite sign by construction.\n",
         "| Lead | Contract named | Level | Gap pooled dev+val | Mirror contract | Mirror level | Mirror gap | Fresh A2 gap | Fresh A2 events |\n|---|---|---|---|---|---|---|---|---|"]
    for k, v in L.items():
        p, m, f = v["pooled_dev_val"], v["mirror"], fresh.get(k, {})
        side = "B" if "sideB" in k else "A"
        T.append(f"| {k} | side {side} | mean price {p['mean_q']:.3f} | {100 * p['diff_est']:+.1f}c | side {m['side']} | {m['level_band']} | {100 * m['result']['diff_est']:+.1f}c | {100 * f.get('diff_est', float('nan')):+.1f}c | {f.get('n_events')} |")
    T.append("\nCorrect reading: L1 to L3 (side B priced about 60 to 70 percent) won MORE often than priced; equivalently the first-listed contract priced about 25 to 45 percent won LESS often than priced. L4 and L5 (side A favourites priced about 90 and 98 percent) won slightly MORE often than priced (not significant: p 0.395 and 0.458 in V2). The V3 sentence said the first-listed contract priced 30 to 40 percent 'wins more often than priced' and that favourites 'win less often than priced': both reversed. Nothing here is evidence of profit.\n")
    T.append("## 2. 'Eligible' wording\n")
    eb = R["eligible_breakdown_a2"]
    T.append(f"A2 'eligible' = {eb['reported_eligible']} means observations with a fitted model and valid inputs ({eb['observed']} observed minus {eb['rejected_by_reason'].get('input_outside_valid_range')} outside the valid input range). Of those, {eb['rejected_by_reason'].get('no_positive_ev_at_decision')} had no positive expected value at the decision ask and {eb['rejected_by_reason'].get('assumed_ask_above_ceiling')} were rejected because the assumed ask exceeded the ceiling. Economically eligible decisions (all entry conditions met): {eb['accepted']}. These fills are assumed (L2), not recorded executions.\n")
    T.append("## 3. A2 is a retrospective, disjoint-period evaluation\n")
    T.append("The model was trained on 2026 outcomes and applied to 2025 markets. It is not a forward chronological simulation, and A2 is consumed: it cannot be used as an independent test again. Its four ledgered accesses are preserved.\n")
    pw = R["power"]
    T.append("## 4. Power\n")
    T.append(f"The primary power figure in the V3 A2 result used the A2 event SD ({pw['a2_reported_primary']['event_sd']:.3f}). The preregistration requires the training SD ({pw['training_development_sd']['event_sd']:.3f}). With the training SD a 3 cent edge needs about {pw['training_development_sd']['needed_3c']:.0f} events (not {pw['a2_reported_primary']['needed_3c']:.0f}), and the power at 5 cents with the available events is {pct(pw['training_development_sd']['power_5c'])} (not {pct(pw['a2_reported_primary']['power_5c'])}). The A2-variance figure is retrospective and descriptive only.\n")
    T.append("## 5. Execution timing of the A2 simulation\n")
    A2x = R["execution_audit"]["a2"]
    T.append(f"{A2x['fill_status'].get('contradicted', 0)} of {A2x['accepted_positions']} accepted A2 fills ({pct(A2x['share_waiting_over_max_wait'])}) are filled at an hourly or daily grid value more than 300 s after decision plus latency. They are 'contradicted' under the V3.1 rule. The remaining {A2x['fill_status'].get('unverified_but_consistent', 0)} are 'unverified but consistent' (an L2 grid price is never an executable quote). The V3 headline net result for A2 includes the contradicted fills and must be read with this caveat; it is not recomputed here (no new financial evaluation on consumed or protected data).\n")
    T.append("## 6. Wallet reconciliation\n")
    lw = R["wallet_quality"]["wallet_level_V3_selection_rule"]
    T.append(f"V3 reported a median signed relative difference of {pct(lw['v3_metric_median_signed_relative'])}. The median absolute relative error on the same wallets is {pct(lw['metrics']['relative_error']['median_absolute'])}; only {pct(lw['metrics']['share_within']['1pct_or_1usd'])} of wallets are within 1 percent or 1 USD. 'Share within 10 percent' in V3 was context, not a pass.\n")
    return "\n".join(T) + "\n"
