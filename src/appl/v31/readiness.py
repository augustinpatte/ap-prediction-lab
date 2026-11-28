"""Data-readiness evaluation: applies config/data_readiness_criteria.yaml (written BEFORE any V3.1 measurement) to the collected
measurements. Statuses come from rules in this file that mirror the criteria text; none is chosen to make a dataset pass.

Each component returns: status (PASS, PARTIAL, FAIL, BLOCKED), scope statuses where descriptive and execution research differ,
the measurements it rests on (n verified, discrepancies, rate), the source-code location and the remaining limitation."""
from __future__ import annotations

ORDER = {"PASS": 0, "PARTIAL": 1, "FAIL": 2, "BLOCKED": 3}


def worst(*s):
    return max(s, key=lambda x: ORDER[x])


def pct(x, d=1):
    return "n/a" if x is None else f"{100 * x:.{d}f}%"


def evaluate(R: dict) -> list[dict]:
    out = []
    ob, wq, tk, ch = R["ob_s2"], R["wallet_quality"], R["token_identity"], R["chain"]
    fl = wq["fill_level_and_transaction_level"]
    A2x, DEVx = R["execution_audit"]["a2"], R["execution_audit"]["development_validation"]
    ph = ob.get("price_history_semantics_probe", {})
    cc = ob.get("complement_consistency", {})
    flags = ob.get("flags_over_all_books", {})
    dm = R["dataset_d"]
    col = dm["collector"]
    chain_tested = ch.get("transactions_tested", 0)
    chain_exact = (ch.get("class_counts") or {}).get("EXACT", 0) + (ch.get("class_counts") or {}).get("WITHIN_PRECISION", 0)
    tst = R["tests"]
    V3 = R["v3_claims"]

    def add(component, previous, current, status, remaining, n, disc, rate, source, limits, suitable, scopes=None, criteria=None):
        out.append({"component": component, "previous_quality": previous, "current_verified_quality": current, "status": status, "remaining_issue": remaining,
                    "scope_statuses": scopes or {}, "n_verified": n, "n_discrepancies": disc, "discrepancy_rate": rate, "source_code": source, "limitations": limits,
                    "suitable_for_future_quantitative_research": suitable, "criterion": criteria})

    # 1 token identity
    mism = tk["rows_outside_market_tokens"] + (tk["outcome_index_rows_compared"] - tk["outcome_index_agrees_with_token_position"])
    st = "PASS" if tk["rows_checked"] >= 1000 and tk["markets_checked"] >= 30 and tk["token_mismatch_rate"] <= 0.001 else "PARTIAL"
    add("Token identity", "assumed correct (V2 normalization and tests)", f"{tk['rows_checked']:,} stored trade rows over {tk['markets_checked']} markets: token in own market {pct(1 - tk['token_mismatch_rate'], 3)}, outcome_index agrees {pct(1 - tk['outcome_index_disagreement_rate'], 3)}",
        st, "condition-filtered Dataset B only; the global feed (sentinel outcome_index 999) and the second position system (PositionManager ids) were not tested", tk["rows_checked"], mism, mism / max(tk["rows_checked"], 1),
        "src/appl/v31/wallet_quality.py::token_identity; src/appl/normalization/polymarket.py", ["CTF tokens only", "token_id decides, outcome_index never trusted"], "yes, for CTF markets", criteria="token_identity")

    # 2 transaction uniqueness
    multi, tx = fl["transactions_with_not_exactly_one_taker_row_share"], fl["tx"]
    add("Transaction uniqueness (unique market executions)", f"taker rows counted once; chain check on {V3['chain_tx']} transactions",
        f"API-internal: {tx:,} transactions in {fl['markets']} markets each with exactly one taker row ({pct(1 - multi)}), volume counted once; on chain: {chain_tested} receipts requested, {chain_exact} comparable and matching",
        "PARTIAL", "identical twin rows cannot be separated without log indexes; on-chain verification at the required scale (300 transactions over 3 months) is BLOCKED for lack of an archive-capable free endpoint",
        tx, fl["unbalanced"], fl["unbalanced"] / max(tx, 1), "src/appl/wallet_accounting/ledger.py::unique_executions, src/appl/v31/chain_campaign.py",
        [f"{fl['identical_twin_rows_beyond_first']} identical twin rows kept as separate fills (never merged)", f"{fl['unbalanced']} transactions do not balance (unexplained)"], "partly: descriptive volume yes; exact fill identity no", criteria="transaction_uniqueness")

    # 3 participant attribution
    add("Participant attribution (maker and taker)", "roles recovered by multiset matching, stated as verified (exact sub-multiset in 3 markets)",
        f"roles are INFERRED (no role field exists); {fl['balanced']:,} of {tx:,} transactions balance ({pct(fl['transactions_balanced_share'])}); on chain {chain_exact} exact taker matches among {chain_tested} receipts requested",
        "BLOCKED", "needs OrdersMatched/OrderFilled logs for at least 300 transactions across months: the keyless endpoint refused after about 30 calls and prunes old receipts; owner must configure a free-tier personal endpoint",
        chain_tested, fl["unbalanced"], fl["unbalanced"] / max(tx, 1), "src/appl/wallet_accounting/ledger.py::assign_roles, src/appl/v31/chain_campaign.py::classify_tx",
        ["role_source field marks every row as inferred", "maker identity cannot be verified without chain logs"], "no, until chain verification at scale", criteria="participant_attribution_maker_taker")

    # 4 wallet history completeness
    n_w, n_c = wq["n_wallets_in_B2"], wq["n_wallets_complete_history"]
    add("Wallet-history completeness", f"{V3['truncated']} of {V3['wallets']} histories flagged truncated, described as a partial sample",
        f"{n_c} of {n_w} complete; truncation was a self-imposed 3-page cap, not an API limit (cursor continued past page 3 in the probe); B2 windows cover median {pct(R['b2_overlap']['median_share_of_B_window_covered'])} of the Dataset B period",
        "FAIL", "re-acquisition from the first event needs a download plan within the remaining budget; start=1 plus the keyset cursor gives full history for one wallet at a time", n_w, n_w - n_c, (n_w - n_c) / max(n_w, 1),
        "src/appl/ingestion/wallet_b2.py::paged (max_pages cap), src/appl/v31/wallet_metrics.py::history_coverage", ["transfers of outcome tokens between wallets are not observable from the Data API"], "no", criteria="wallet_history_completeness")

    # 5 wallet accounting reconciliation
    lw = wq["wallet_level_V3_selection_rule"]["metrics"]
    rel = lw["relative_error"]
    add("Wallet accounting reconciliation", f"median signed relative difference {pct(wq['wallet_level_V3_selection_rule']['v3_metric_median_signed_relative'])}, 'share within 10 percent' {pct(V3['share_within_10'])} reported as context",
        f"{lw['n_accounts']} wallets: median absolute relative error {pct(rel['median_absolute'])}, mean {rel['mean_absolute']:.1f}x, p90 {rel['p90_absolute']:.1f}x; within 1% or 1 USD {pct(lw['share_within']['1pct_or_1usd'])}; median absolute dollar difference {lw['absolute_dollar_difference']['median']:,.0f} USD",
        "FAIL", "cause only partly understood (unobserved starting inventory in 29 wallets, split/merge in 25, settlement of losers not in the fill feed); the API's WAC realized P&L is itself a reference, not truth", lw["n_accounts"], int(round((1 - lw["share_within"]["1pct_or_1usd"]) * lw["n_relative"])),
        1 - lw["share_within"]["1pct_or_1usd"], "src/appl/wallet_accounting/ledger.py::replay, src/appl/v31/wallet_metrics.py::error_metrics", ["complete histories: only 1 wallet, itself far off", "tie-order ambiguity adds an interval, median width 0"], "no", criteria="wallet_accounting_reconciliation")

    # 6 price history semantics
    n_ph = ph.get("n", 0)
    rule = ph.get("last_point_equals_displayed_rule_share") or 0
    add("Price-history semantics (/prices-history)", "'not documented (trade-derived versus midpoint)', labelled an assumption",
        f"documented displayed-price rule (midpoint unless spread above 0.10, then last trade); live probe n={n_ph}: last point equals midpoint {pct(ph.get('last_point_equals_book_mid_share'))}, rule {pct(rule)}, last trade {pct(ph.get('last_point_equals_last_trade_share'))}",
        "PARTIAL", "below the 95 percent criterion on probes whose instants differ; past (closed-market) series cannot be compared with a book that no longer exists", n_ph, None, None,
        "src/appl/v31/orderbook.py::analyze", ["history last point is 10 s to 6 min old at fetch time (median ~80 s)", "no price in the series is an executable quote"], "L1 yes; execution never", criteria="price_history_semantics")

    # 7 quote freshness
    age = ob.get("book_age_ms_vs_local_receipt") or {}
    add("Quote freshness", f"book timestamp treated as freshness (Dataset D age median {V3['d_age_median_ms'] / 1000:.0f} s, p99 {V3['d_age_p99_ms'] / 86400000:.1f} days, reported as a staleness finding)",
        f"exchange book timestamp is the time of the LAST CHANGE of the book, not a delivery time: age vs receipt p50 {age.get('0.5', 0) / 1000:.1f}s, p90 {age.get('0.9', 0) / 1000:.0f}s, p99 {age.get('0.99', 0) / 1000:.0f}s; true fetch latency is only the local round trip",
        "PARTIAL", "the preregistered descriptive criterion (p99 age below the polling interval) is NOT met as written because the timestamp measures idleness; execution research has no historical quote at all", ob.get("market_level", {}).get("n_markets", 0) * 2, None, None,
        "src/appl/v31/orderbook.py::normalize_book (age_ms), src/appl/collectors/book_poller.py", ["a quiet book looks stale by construction"], "descriptive yes; execution no",
        scopes={"descriptive": "PARTIAL", "execution": "FAIL"}, criteria="quote_freshness")

    # 8 bid/ask correctness
    defects = sum(v for k, v in flags.items() if k.startswith(("duplicate", "unparseable", "bid_", "ask_")))
    n_pairs = cc.get("n_comparable_two_sided_both", 0)
    st = "PASS" if (ob.get("market_level", {}).get("n_markets", 0) >= 100 and defects == 0 and (cc.get("share_within_one_tick") or 0) >= 0.95) else "PARTIAL"
    add("Bid/ask correctness", "best prices never depend on list order (tested); spread numbers questioned in the audit",
        f"{ob['market_level']['n_markets']} markets, {ob['market_level']['n_tokens']} books: structural defects {defects}, crossed {flags.get('crossed', 0)}, locked {flags.get('locked', 0)}, one-sided {flags.get('one_sided', 0)}, empty {flags.get('empty', 0)}; mirror law exact {pct(cc.get('share_exact'))}, within one tick {pct(cc.get('share_within_one_tick'))} over {n_pairs} pairs",
        st, "Gamma bestBid/bestAsk disagree with the CLOB book in many markets (different instant): preserved, never merged", ob["market_level"]["n_tokens"], defects, defects / max(ob["market_level"]["n_tokens"], 1),
        "src/appl/v31/orderbook.py::normalize_book, complement_check", ["one collection window (time of day 03 UTC, a Friday night in the US)"], "yes", criteria="bid_ask_correctness")

    # 9 depth accuracy
    dr = (ob.get("depth_complement_reconstruction") or {})
    q = dr.get("ratio_ask0_over_mirror_bid1_within_5c_quantiles") or {}
    add("Depth accuracy", "complement ladder assumed equal to 1 minus the other ladder (MIRROR ASSUMPTION); unmeasured",
        f"mirror reconstruction measured on {dr.get('n', 0)} two-sided pairs: ratio ask-ladder/mirror-bid-ladder within 5c has p10 {q.get('0.1')} and p90 {q.get('0.9')}", "PARTIAL",
        "recorded books exist only for live markets; historical simulations still assume unlimited depth (no ladder)", dr.get("n", 0), None, None, "src/appl/v31/orderbook.py::analyze",
        ["depth within 5 cents of the touch only", "size at exchange minimum order granularity not tested"], "recorded books yes; historical no",
        scopes={"recorded_live_books": "PASS", "historical_L2_simulation": "FAIL"}, criteria="depth_accuracy")

    # 10 timestamp precision
    clk = R["timing"].get("clock", {}).get("observations", {})
    add("Timestamp precision", f"block timestamp equals API timestamp ({V3['chain_tx']} transactions); clock offset +/-0.5 s",
        f"server clock 1 s resolution, offset uncertainty +/-{clk.get('offset_uncertainty_ms', 0):.0f} ms; API timestamp equals block time in {pct(ch.get('timestamp_equal_share'))} of {ch.get('class_counts', {}).get('EXACT', 0) + ch.get('class_counts', {}).get('AMBIGUOUS', 0)} comparable receipts (max difference {ch.get('timestamp_diff_s_max')} s)",
        "PARTIAL", "exchange match time (ms) is not exposed by any REST feed used; sub-second order inside one second cannot be established", ch.get("transactions_tested", 0), 0, None,
        "src/appl/v31/timing.py", ["local receipt time is wall clock plus monotonic clock; wall clock can jump"], "partly", criteria="timestamp_precision")

    # 11 information availability
    nd = R["timing"].get("delay", {}).get("observations", {})
    add("Information availability", "block time and API time treated as equal; D 'age' reported",
        f"public trade feed: newest row age at receipt median {nd.get('newest_row_age_s', {}).get('median', 0):.0f} s (min {nd.get('newest_row_age_s', {}).get('min', 0):.0f}, max {nd.get('newest_row_age_s', {}).get('max', 0):.0f}) over {nd.get('n_polls', 0)} polls; only {nd.get('distinct_rows_seen')} distinct rows in 45 polls: the feed repeats responses",
        "PARTIAL", "fewer than 100 independent observations; every historical dataset (A, A2, B, B2) has no receipt time at all: information availability unverifiable", nd.get("n_polls", 0), None, None,
        "src/appl/v31/timing.py::usable_at", ["publication delay is an upper bound that includes block-to-API lag and response caching"], "live yes; historical no",
        scopes={"live_feeds": "PARTIAL", "historical_datasets": "FAIL"}, criteria="information_availability")

    # 12 historical execution verification
    sh = A2x["share_waiting_over_max_wait"]
    add("Historical execution verification", "L2 trade-price sensitivity, 'first accessible price' with no maximum wait",
        f"A2: {A2x['fill_status'].get('contradicted', 0)} of {A2x['accepted_positions']} accepted fills ({pct(sh)}) waited longer than {int(A2x['rules']['max_wait_s'])} s after decision plus latency (median wait {A2x['wait_after_decision_plus_latency_s_quantiles']['0.5']:.0f} s); development/validation: {pct(DEVx['share_waiting_over_max_wait'])}; zero at or after Gamma closed time; none is VERIFIED_L3",
        "FAIL", "no recorded executable quote exists for any historical entry; the open/closed state of a past market is unobservable", A2x["accepted_positions"] + DEVx["accepted_positions"], A2x["fill_status"].get("contradicted", 0) + DEVx["fill_status"].get("contradicted", 0),
        (A2x["fill_status"].get("contradicted", 0) + DEVx["fill_status"].get("contradicted", 0)) / max(A2x["accepted_positions"] + DEVx["accepted_positions"], 1),
        "src/appl/entry_models/decide.py::first_price_at_or_after, src/appl/v31/execution_checks.py", ["L2 results can never be promoted to L3"], "no", criteria="historical_execution_verification")

    # 13 portfolio accounting
    add("Portfolio accounting", "settled P&L plus mark-to-market on a 6-hour grid, 'executable equity'",
        "hand-calculated scenarios reproduce cash, realized P&L and quantity flows to 1e-9; identifier collisions refused; invariants exported in every summary; depth is ASSUMED unlimited and marks are 6-hourly (labelled, drawdown is a sampled lower bound)",
        "PARTIAL", "unlimited assumed depth and sparse marks cannot be removed without recorded books", R["portfolio_scenarios"]["n"], 0, 0.0, "src/appl/portfolio/mtm.py, src/appl/portfolio_accounting/sim.py, tests/test_v31_portfolio_accounting.py",
        ["exit fees are inside net proceeds, not separately counted in fees_paid", "complementary positions are accounted separately"], "arithmetic yes; risk numbers no", criteria="portfolio_accounting")

    # 14 chronological integrity
    rl = R["resolution"].get("observations", {})
    add("Chronological integrity", "V3 walk-forward purged by closed time plus 2-day embargo; A2 described as an independent test",
        f"A2 is a retrospective disjoint-period test (trained on outcomes known up to {R['chronology']['training_outcomes_known_before']}, decisions made earlier); outcome known time measured: resolved_at minus closed time p10 {rl.get('resolved_at_minus_closed_ts_s', {}).get('0.1'):.0f} s, p99 {rl.get('resolved_at_minus_closed_ts_s', {}).get('0.99'):.0f} s, disputed {pct(rl.get('share_disputed'))} of {rl.get('n_with_record')}",
        "PARTIAL", "outcome-known time is implemented and tested (chronology.py) but the V3 walk-forward still uses closed time plus embargo; no forward chronological evaluation exists yet", rl.get("n_with_record", 0), None, None,
        "src/appl/v31/chronology.py, src/appl/v3/pipeline.py::train_bundle", ["a dispute can delay the outcome by days: handled by a margin when resolved_at is unknown"], "yes for future code paths", criteria="chronological_integrity")

    # 15 holdout protection
    rp = R["reproducibility"]
    add("Holdout protection", f"one access per configuration hash; A2 opened {rp['a2_ledger_accesses']} times under {rp['a2_distinct_configuration_hashes']} hashes",
        "access is per DATASET: any ledgered access locks it permanently (A2 now marked consumed), every frozen input is verified by recomputed hash before opening, refusal precedes the ledger entry; V2 final holdout untouched",
        "PASS", "protection remains procedural (a file reader can open the parquet): the gate guarantees the sanctioned path is ledgered, not that nobody can read the file", None, None, None,
        "src/appl/v3/a2_gate.py, src/appl/v3/fingerprint.py::verify, tests/test_a2_gate.py, tests/test_v31_reproducibility.py", ["A2 itself is consumed and can never again count as independent"], "yes, for new datasets", criteria="holdout_protection")

    # 16 reproducibility
    nd_ = len(rp["v3_frozen_manifest_components_that_no_longer_verify"])
    add("Reproducibility", "fingerprint stored, never verified; evaluator read mutable module constants",
        f"fingerprints are recomputed and compared before a protected dataset opens; evaluator takes frozen parameters and refuses on drift; the original V3 manifest no longer verifies on {nd_} components (code and config changed since e43dc84: expected, and the refusal is the point)",
        "PARTIAL", "a clean-clone test run was done but a from-scratch virtual environment was not rebuilt (no package downloads); results of V3 cannot be reproduced bit-for-bit from the current code by design", rp["n_components_compared"], nd_, nd_ / max(rp["n_components_compared"], 1),
        "src/appl/v3/fingerprint.py, src/appl/v3/run_all.py::frozen_params", ["code fingerprint covers ingestion/execution/models groups only"], "yes", criteria="reproducibility")

    # 17 collector reliability
    add("Collector reliability", "REST poller every 30 s with heartbeats, dedup by exchange hash, checkpoints",
        f"hardened and tested: missing/equal exchange hash can no longer suppress a changed book, keyframes every 20 polls, resume from a segment, tolerant reads of interrupted gzip, sequence numbers and monotonic times, periodic clock checks; Dataset D had {col['exchange_hash_missing_rows']} missing hashes and all {col['unchanged_rows_with_same_server_timestamp_as_last_full_row']} of {col['unchanged_rows']} unchanged rows kept the previous server timestamp (the latent defect did not affect D)",
        "PARTIAL", f"REST polling at {col['poll_gap_s_quantiles']['0.5']:.0f} s is not event-level coverage ({pct(col['share_polls_with_changed_book'])} of polls found a changed book; changes between polls are invisible); the public WebSocket would improve this but is blocked by the owner rule", col["book_rows"], 0, 0.0,
        "src/appl/collectors/book_poller.py, src/appl/v31/stream.py", ["never run as a daemon", "stream processor is tested with synthetic messages only"], "descriptive yes; event-level no", criteria="collector_reliability")
    return out
