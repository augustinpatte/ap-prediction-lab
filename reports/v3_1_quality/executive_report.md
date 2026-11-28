# AP Prediction Lab V3.1: data integrity, execution accuracy and research reliability

| Component | Previous quality | Current verified quality | PASS / PARTIAL / FAIL / BLOCKED | Remaining issue |
|---|---|---|---|---|
| Token identity | assumed correct (V2 normalization and tests) | 202,475 stored trade rows over 252 markets: token in own market 100.000%, outcome_index agrees 100.000% | **PASS** | condition-filtered Dataset B only; the global feed (sentinel outcome_index 999) and the second position system (PositionManager ids) were not tested |
| Transaction uniqueness (unique market executions) | taker rows counted once; chain check on 3 transactions | API-internal: 14,058 transactions in 30 markets each with exactly one taker row (100.0%), volume counted once; on chain: 28 receipts requested, 3 comparable and matching | **PARTIAL** | identical twin rows cannot be separated without log indexes; on-chain verification at the required scale (300 transactions over 3 months) is BLOCKED for lack of an archive-capable free endpoint |
| Participant attribution (maker and taker) | roles recovered by multiset matching, stated as verified (exact sub-multiset in 3 markets) | roles are INFERRED (no role field exists); 13,722 of 14,058 transactions balance (97.6%); on chain 3 exact taker matches among 28 receipts requested | **BLOCKED** | needs OrdersMatched/OrderFilled logs for at least 300 transactions across months: the keyless endpoint refused after about 30 calls and prunes old receipts; owner must configure a free-tier personal endpoint |
| Wallet-history completeness | 39 of 40 histories flagged truncated, described as a partial sample | 1 of 40 complete; truncation was a self-imposed 3-page cap, not an API limit (cursor continued past page 3 in the probe); B2 windows cover median 4.8% of the Dataset B period | **FAIL** | re-acquisition from the first event needs a download plan within the remaining budget; start=1 plus the keyset cursor gives full history for one wallet at a time |
| Wallet accounting reconciliation | median signed relative difference 41.8%, 'share within 10 percent' 20.5% reported as context | 39 wallets: median absolute relative error 94.6%, mean 19.2x, p90 15.6x; within 1% or 1 USD 5.3%; median absolute dollar difference 817 USD | **FAIL** | cause only partly understood (unobserved starting inventory in 29 wallets, split/merge in 25, settlement of losers not in the fill feed); the API's WAC realized P&L is itself a reference, not truth |
| Price-history semantics (/prices-history) | 'not documented (trade-derived versus midpoint)', labelled an assumption | documented displayed-price rule (midpoint unless spread above 0.10, then last trade); live probe n=37: last point equals midpoint 75.7%, rule 79.4%, last trade 29.6% | **PARTIAL** | below the 95 percent criterion on probes whose instants differ; past (closed-market) series cannot be compared with a book that no longer exists |
| Quote freshness | book timestamp treated as freshness (Dataset D age median 72 s, p99 10.9 days, reported as a staleness finding) | exchange book timestamp is the time of the LAST CHANGE of the book, not a delivery time: age vs receipt p50 5.5s, p90 335s, p99 6067s; true fetch latency is only the local round trip | **PARTIAL** | the preregistered descriptive criterion (p99 age below the polling interval) is NOT met as written because the timestamp measures idleness; execution research has no historical quote at all |
| Bid/ask correctness | best prices never depend on list order (tested); spread numbers questioned in the audit | 191 markets, 382 books: structural defects 0, crossed 0, locked 0, one-sided 100, empty 29; mirror law exact 96.0%, within one tick 99.2% over 126 pairs | **PASS** | Gamma bestBid/bestAsk disagree with the CLOB book in many markets (different instant): preserved, never merged |
| Depth accuracy | complement ladder assumed equal to 1 minus the other ladder (MIRROR ASSUMPTION); unmeasured | mirror reconstruction measured on 126 two-sided pairs: ratio ask-ladder/mirror-bid-ladder within 5c has p10 1.0 and p90 1.0 | **PARTIAL** | recorded books exist only for live markets; historical simulations still assume unlimited depth (no ladder) |
| Timestamp precision | block timestamp equals API timestamp (3 transactions); clock offset +/-0.5 s | server clock 1 s resolution, offset uncertainty +/-577 ms; API timestamp equals block time in 100.0% of 3 comparable receipts (max difference 0 s) | **PARTIAL** | exchange match time (ms) is not exposed by any REST feed used; sub-second order inside one second cannot be established |
| Information availability | block time and API time treated as equal; D 'age' reported | public trade feed: newest row age at receipt median 71 s (min 3, max 138) over 45 polls; only 20 distinct rows in 45 polls: the feed repeats responses | **PARTIAL** | fewer than 100 independent observations; every historical dataset (A, A2, B, B2) has no receipt time at all: information availability unverifiable |
| Historical execution verification | L2 trade-price sensitivity, 'first accessible price' with no maximum wait | A2: 203 of 331 accepted fills (61.3%) waited longer than 300 s after decision plus latency (median wait 3008 s); development/validation: 82.6%; zero at or after Gamma closed time; none is VERIFIED_L3 | **FAIL** | no recorded executable quote exists for any historical entry; the open/closed state of a past market is unobservable |
| Portfolio accounting | settled P&L plus mark-to-market on a 6-hour grid, 'executable equity' | hand-calculated scenarios reproduce cash, realized P&L and quantity flows to 1e-9; identifier collisions refused; invariants exported in every summary; depth is ASSUMED unlimited and marks are 6-hourly (labelled, drawdown is a sampled lower bound) | **PARTIAL** | unlimited assumed depth and sparse marks cannot be removed without recorded books |
| Chronological integrity | V3 walk-forward purged by closed time plus 2-day embargo; A2 described as an independent test | A2 is a retrospective disjoint-period test (trained on outcomes known up to 2026-10-01, decisions made earlier); outcome known time measured: resolved_at minus closed time p10 48 s, p99 361 s, disputed 0.7% of 150 | **PARTIAL** | outcome-known time is implemented and tested (chronology.py) but the V3 walk-forward still uses closed time plus embargo; no forward chronological evaluation exists yet |
| Holdout protection | one access per configuration hash; A2 opened 4 times under 4 hashes | access is per DATASET: any ledgered access locks it permanently (A2 now marked consumed), every frozen input is verified by recomputed hash before opening, refusal precedes the ledger entry; V2 final holdout untouched | **PASS** | protection remains procedural (a file reader can open the parquet): the gate guarantees the sanctioned path is ledgered, not that nobody can read the file |
| Reproducibility | fingerprint stored, never verified; evaluator read mutable module constants | fingerprints are recomputed and compared before a protected dataset opens; evaluator takes frozen parameters and refuses on drift; the original V3 manifest no longer verifies on 3 components (code and config changed since e43dc84: expected, and the refusal is the point) | **PARTIAL** | a clean-clone test run was done but a from-scratch virtual environment was not rebuilt (no package downloads); results of V3 cannot be reproduced bit-for-bit from the current code by design |
| Collector reliability | REST poller every 30 s with heartbeats, dedup by exchange hash, checkpoints | hardened and tested: missing/equal exchange hash can no longer suppress a changed book, keyframes every 20 polls, resume from a segment, tolerant reads of interrupted gzip, sequence numbers and monotonic times, periodic clock checks; Dataset D had 0 missing hashes and all 3545 of 3545 unchanged rows kept the previous server timestamp (the latent defect did not affect D) | **PARTIAL** | REST polling at 30 s is not event-level coverage (38.5% of polls found a changed book; changes between polls are invisible); the public WebSocket would improve this but is blocked by the owner rule |

Statuses: 3 PASS, 10 PARTIAL, 3 FAIL, 1 BLOCKED, from criteria written before measurement (config/data_readiness_criteria.yaml). Where descriptive and execution research differ, both scopes are in data_readiness.json.

This campaign did not develop, tune or evaluate any strategy. No protected dataset was opened. No order was placed. Additional spend: 0 USD.

## Audit findings (16 from the audit plus 2 found here)

| # | Classification | Claim | Evidence |
|---|---|---|---|
| 1 | confirmed | EM1 was trained on 2026 data and evaluated on 2025 data (disjoint retrospective test, not forward chronological). | frozen manifest: training outcomes known before 2026-10-01; A2 decision timestamps span 2024-12-07 to 2025-12-31. Label assigned: retrospective_disjoint_period. |
| 2 | confirmed | Historical execution prices remain assumptions rather than observed executable quotes. | every A2 and development journal row has evidence_level L2, available_qty null, best_bid_observed null, best_ask_observed null; ask = grid price + assumed half-spread |
| 3 | confirmed | first_price_at_or_after() has no maximum acceptable waiting time. | A2: 203 of 331 accepted fills (61.3%) waited more than 300 s; wait quantiles (s) {'0.1': 5.0, '0.5': 3008.0, '0.9': 85806.0, '0.99': 85817.7}; by series {'h': {'n': 107, 'contradicted': 107}, 'd': {'n': 96, 'contradicted': 96}, 'm': {'n': 128, 'contradicted': 0}}. Development/validation: 308 of 373 (82.6%). |
| 4 | partially confirmed | Entry simulation does not establish that the market was still accepting orders. | V3 code had no open-state check (confirmed). Measured: 0 accepted fills at or after the stored Gamma closed time in A2 or development. But the closed time is not a trading stop (closed minus scheduled end spans -7.7 to 21.9 days at p10 and p99) and the acceptingOrders flag exists for live markets only. |
| 5 | confirmed | Historical spread assumptions rest on only 72 live markets with repeated observations and selection bias. | Dataset D: 5760 snapshots of 72 markets (80 per market); the 0.25-0.40 band holds 12 markets behind 960 snapshots; selection rule: first 100 markets per end-date day in Gamma default order, within 30 days, stratified by price only (never by activity); fee types {'tech_fees': 5, 'sports_fees_v3': 44, 'culture_fees': 5, 'none': 1, 'economics_fees': 8, 'finance_prices_fees': 3, 'politics_elections_fees': 4, 'politics_fees': 1, 'weather_fees': 1}. The 22 to 25 cent medians are real observations of that population. A stratified sample of 191 markets gives a market-level median half-spread of 0.0050 (quartiles 0.0050 to 0.0200). |
| 6 | confirmed | Wallet reconciliation reports a median signed rather than absolute relative difference. | V3 reported 41.8% (signed). Same accounts, absolute: median 94.6%, mean 19.2x, p90 15.6x; within 1% or 1 USD 5.3%. |
| 7 | confirmed | Thirty-nine of forty wallet histories are truncated. | 39 of 40 truncated. Cause: self-imposed page cap (3 pages of 1,000); probe walked 4+ pages with the cursor still open. |
| 8 | confirmed | Wallet position histories do not overlap the original analysis period sufficiently. | Dataset B trades span 526 days; B2 windows are the newest rows (median 36 days); 25 of 40 wallets overlap the B period at all; median share of the B period covered 4.8%. |
| 9 | confirmed | Blockchain reconciliation was verified on only three transactions. | V3.1 campaign with the only reachable endpoint (keyless public): 28 transactions tested in 32 calls, then refused (refused: HTTP 403 from https://1rpc.io/<redacted>. Not retri); classes {'MISSING_ON_CHAIN': 25, 'EXACT': 3}; archive coverage by age {'180d+': {'tested': 20, 'receipt_available': 2}, '30-90d': {'tested': 2, 'receipt_available': 1}, '90-180d': {'tested': 6, 'receipt_available': 0}}. Scale of 300 is BLOCKED. |
| 10 | confirmed | The primary power estimate uses A2 outcome variability although preregistration requires training-based estimates. | A2 reported SD 0.217 (events needed for a 3c edge 411); development SD 0.935 (7618 events). Power at 5c with A2 events: 84.3% (retrospective) versus 12.3% with the training SD. |
| 11 | confirmed | A2 was accessed four times under different configuration hashes. | ledger: 4 accesses, 4 distinct hashes. A2 marked consumed (2026-11-28T03:07:52.589665+00:00). |
| 12 | confirmed | Portfolio valuation assumes unlimited depth and uses sparse time-grid marks. | quote_fn returns size 1e9 for bid and ask; marks every 21,600 s; summary fields now carry depth_basis, valuation_basis, mark_grid_seconds, drawdown_basis=grid_sampled_marks_lower_bound |
| 13 | confirmed | The collector polls REST snapshots rather than receiving a continuous event stream. | poll gap median 30.1 s; 38.5% of polls found a changed book, so intermediate changes are invisible. The public market WebSocket exists (docs) but the owner rule forbids a WebSocket client. |
| 14 | confirmed | The frozen candidate manifest does not bind and verify every material input during evaluation. | the manifest stores a fingerprint (datasets, configs, code groups, libraries, model parameters) but no code compared it (grep at e43dc84); a2_gate checked only the manifest's own body hash; the evaluator read module constants PRIMARY/SENSITIVITY instead of the frozen values. Today the V3 manifest fails to verify on 3 components: ['code:execution', 'code:models', 'code:sampling'] |
| 15 | confirmed | The reported eligible opportunity count is not the number of economically eligible decisions. | A2: observed 12005, reported eligible 7489, accepted 331. eligible = observed minus input_outside_valid_range, so it contains the 7017 rejections for no positive EV. Economically eligible decisions = accepted = 331 (2.8% of observed). |
| 16 | confirmed | Narrative descriptions of the V2 calibration leads reverse their mathematical direction. | see the sign table in v3_report_annotations.md: L1 to L3 (side B at 55 to 75 percent) have positive gaps, so the mirror first-listed contract at 25 to 45 percent won LESS often than priced; L4 and L5 favourites won MORE often than priced (+3.7c, +1.9c, not significant). V3 text said the opposite for both groups. |
| 17 | confirmed as a latent defect; not triggered in Dataset D | (additional, found during this audit) Dataset-D collector could mark every later book unchanged when the exchange hash is absent. | prev hash == new hash with both None suppressed changes; Dataset D had 0 missing hashes in 5760 rows and all 3545 unchanged rows kept the previous server timestamp |
| 18 | confirmed as a defect; zero occurrences in the stored journals | (additional) Reported spread cost equalled the nominal half-spread even when the ask was clipped to the valid price range. | A2 accepted positions with clipped ask: 0, negative spread paid: 0; development: 0 |

## What changed in the code (all with regression tests)

- `v31/execution_checks.py`, `entry_models/decide.py`: maximum wait, market-close check, `exec_verification` column, spread actually paid after clipping. Defaults reproduce V3 so frozen results stay reproducible.
- `v3/a2_gate.py`, `v3/fingerprint.py`, `v3/run_all.py`: holdout access is per dataset; fingerprints verified before outcomes open; evaluator uses frozen parameters and refuses on drift; training-based power is primary.
- `wallet_accounting/ledger.py`, `v31/wallet_metrics.py`: roles labelled inferred, ambiguous twins flagged, tie-order interval, signed and absolute error metrics.
- `collectors/book_poller.py`, `v31/stream.py`: missing or colliding exchange hash can no longer hide a change, keyframes, resume, tolerant reads, sequence and monotonic fields, periodic clock; transport-independent stream processor.
- `portfolio/mtm.py`: duplicate position ids refused, exact accounting invariants, honest labels. `v31/chronology.py`, `v31/timing.py`: outcome-known time, information-availability timeline.
- `ingestion/http.py`: GET-only allowlist extended with `/midpoint`, `/spread`, `/price`, `/last-trade-price`, `/tick-size`, `/v2/resolutions` (read-only quote and resolution cross-checks).

## Measured results by component

### Token identity: PASS
- Verified: 202475; discrepancies: 0; rate: 0.00%
- Source: `src/appl/v31/wallet_quality.py::token_identity; src/appl/normalization/polymarket.py`
- Limits: CTF tokens only; token_id decides, outcome_index never trusted
- Suitable for future quantitative research: yes, for CTF markets

### Transaction uniqueness (unique market executions): PARTIAL
- Verified: 14058; discrepancies: 336; rate: 2.39%
- Source: `src/appl/wallet_accounting/ledger.py::unique_executions, src/appl/v31/chain_campaign.py`
- Limits: 350 identical twin rows kept as separate fills (never merged); 336 transactions do not balance (unexplained)
- Suitable for future quantitative research: partly: descriptive volume yes; exact fill identity no

### Participant attribution (maker and taker): BLOCKED
- Verified: 28; discrepancies: 336; rate: 2.39%
- Source: `src/appl/wallet_accounting/ledger.py::assign_roles, src/appl/v31/chain_campaign.py::classify_tx`
- Limits: role_source field marks every row as inferred; maker identity cannot be verified without chain logs
- Suitable for future quantitative research: no, until chain verification at scale

### Wallet-history completeness: FAIL
- Verified: 40; discrepancies: 39; rate: 97.50%
- Source: `src/appl/ingestion/wallet_b2.py::paged (max_pages cap), src/appl/v31/wallet_metrics.py::history_coverage`
- Limits: transfers of outcome tokens between wallets are not observable from the Data API
- Suitable for future quantitative research: no

### Wallet accounting reconciliation: FAIL
- Verified: 39; discrepancies: 36; rate: 94.74%
- Source: `src/appl/wallet_accounting/ledger.py::replay, src/appl/v31/wallet_metrics.py::error_metrics`
- Limits: complete histories: only 1 wallet, itself far off; tie-order ambiguity adds an interval, median width 0
- Suitable for future quantitative research: no

### Price-history semantics (/prices-history): PARTIAL
- Verified: 37; discrepancies: None; rate: n/a
- Source: `src/appl/v31/orderbook.py::analyze`
- Limits: history last point is 10 s to 6 min old at fetch time (median ~80 s); no price in the series is an executable quote
- Suitable for future quantitative research: L1 yes; execution never

### Quote freshness: PARTIAL
- Verified: 382; discrepancies: None; rate: n/a
- Source: `src/appl/v31/orderbook.py::normalize_book (age_ms), src/appl/collectors/book_poller.py`
- Limits: a quiet book looks stale by construction
- Suitable for future quantitative research: descriptive yes; execution no
- Scope split: {'descriptive': 'PARTIAL', 'execution': 'FAIL'}

### Bid/ask correctness: PASS
- Verified: 382; discrepancies: 0; rate: 0.00%
- Source: `src/appl/v31/orderbook.py::normalize_book, complement_check`
- Limits: one collection window (time of day 03 UTC, a Friday night in the US)
- Suitable for future quantitative research: yes

### Depth accuracy: PARTIAL
- Verified: 126; discrepancies: None; rate: n/a
- Source: `src/appl/v31/orderbook.py::analyze`
- Limits: depth within 5 cents of the touch only; size at exchange minimum order granularity not tested
- Suitable for future quantitative research: recorded books yes; historical no
- Scope split: {'recorded_live_books': 'PASS', 'historical_L2_simulation': 'FAIL'}

### Timestamp precision: PARTIAL
- Verified: 28; discrepancies: 0; rate: n/a
- Source: `src/appl/v31/timing.py`
- Limits: local receipt time is wall clock plus monotonic clock; wall clock can jump
- Suitable for future quantitative research: partly

### Information availability: PARTIAL
- Verified: 45; discrepancies: None; rate: n/a
- Source: `src/appl/v31/timing.py::usable_at`
- Limits: publication delay is an upper bound that includes block-to-API lag and response caching
- Suitable for future quantitative research: live yes; historical no
- Scope split: {'live_feeds': 'PARTIAL', 'historical_datasets': 'FAIL'}

### Historical execution verification: FAIL
- Verified: 704; discrepancies: 511; rate: 72.59%
- Source: `src/appl/entry_models/decide.py::first_price_at_or_after, src/appl/v31/execution_checks.py`
- Limits: L2 results can never be promoted to L3
- Suitable for future quantitative research: no

### Portfolio accounting: PARTIAL
- Verified: 12; discrepancies: 0; rate: 0.00%
- Source: `src/appl/portfolio/mtm.py, src/appl/portfolio_accounting/sim.py, tests/test_v31_portfolio_accounting.py`
- Limits: exit fees are inside net proceeds, not separately counted in fees_paid; complementary positions are accounted separately
- Suitable for future quantitative research: arithmetic yes; risk numbers no

### Chronological integrity: PARTIAL
- Verified: 150; discrepancies: None; rate: n/a
- Source: `src/appl/v31/chronology.py, src/appl/v3/pipeline.py::train_bundle`
- Limits: a dispute can delay the outcome by days: handled by a margin when resolved_at is unknown
- Suitable for future quantitative research: yes for future code paths

### Holdout protection: PASS
- Verified: None; discrepancies: None; rate: n/a
- Source: `src/appl/v3/a2_gate.py, src/appl/v3/fingerprint.py::verify, tests/test_a2_gate.py, tests/test_v31_reproducibility.py`
- Limits: A2 itself is consumed and can never again count as independent
- Suitable for future quantitative research: yes, for new datasets

### Reproducibility: PARTIAL
- Verified: 16; discrepancies: 3; rate: 18.75%
- Source: `src/appl/v3/fingerprint.py, src/appl/v3/run_all.py::frozen_params`
- Limits: code fingerprint covers ingestion/execution/models groups only
- Suitable for future quantitative research: yes

### Collector reliability: PARTIAL
- Verified: 5760; discrepancies: 0; rate: 0.00%
- Source: `src/appl/collectors/book_poller.py, src/appl/v31/stream.py`
- Limits: never run as a daemon; stream processor is tested with synthetic messages only
- Suitable for future quantitative research: descriptive yes; event-level no

## The 22 to 25 cent spread question

Genuine observations of a selected, mostly illiquid sample; not a processing error. Dataset D: 72 markets behind 5,760 snapshots, 12 markets in the 0.25-0.40 band. Fresh stratified sample: 191 markets, market-level median half-spread 0.0050, but 15.7% of two-sided books have a spread above 0.10 and 100 of 382 books are one-sided. Details in orderbook_quality.json.

## What the owner must configure manually

Only items that cannot be done safely by Claude Code:

**1. A free personal Polygon endpoint (needed for the on-chain reconciliation campaign).** The only reachable keyless endpoint refused after about 30 calls and had pruned receipts older than about 90 days.

   1. Open the website of a provider whose free plan includes Polygon PoS mainnet (Alchemy, Infura or QuickNode; check the pricing page and choose the free plan only). Create an account with an email address. Do NOT add a payment method and do NOT upgrade.
   2. Create one app for Polygon PoS mainnet (chain id 137). Copy the HTTPS URL (not the WebSocket one).
   3. In the project folder run: `cp .env.example .env`, open `.env`, paste the URL after `POLYGON_RPC_URL=`, save. `.env` is git-ignored. Never paste the URL in a chat, commit or report.
   4. Check it: `.venv/bin/python -m appl chain-check` (reads one block number).
   5. Run the campaign: `.venv/bin/python -m appl v31-chain --n 300 --max-calls 900 --max-mb 40`. It stops at the first refusal and writes `data/derived/v31/chain_reconciliation.json`; then `.venv/bin/python -m appl v31-report`.

**2. Only if you want event-level order-book capture: an explicit amendment of the WebSocket rule.** CLAUDE.md says live market data is REST polling only and that `ingestion/rpc.py` is the only extra network module. The official public market WebSocket needs no key. To allow it, change that rule in CLAUDE.md yourself (suggested wording is in docs/v31_websocket_assessment.md). Until then nothing WebSocket-related will be built.

**3. Only if you want continuous collection: starting it.** Collection runs in the foreground when you start it (`.venv/bin/python -m appl v3-collect --minutes 30`); no background service is installed.

## Final decision

1. Can we trust the identification of individual market executions? **PARTIALLY**. every one of 14,058 transactions has exactly one taker row and token identity has 0 mismatches in 202,475 rows, but 336 transactions do not balance, identical twins cannot be separated, and chain verification is BLOCKED at scale.
2. Can we trust maker and taker attribution? **BLOCKED**. roles are inferred from the taker-only feed; verification needs at least 300 on-chain transactions and no free endpoint reached that scale.
3. Can we trust reconstructed wallet positions and profitability? **NO**. median absolute relative error 94.6%; 39 of 40 histories incomplete.
4. Can we establish when information became observable? **PARTIALLY**. measured for live feeds (an upper bound with caching), unverifiable for every historical dataset.
5. Can we trust recorded bid, ask and depth? **PARTIALLY**. structurally sound and mirror-consistent for freshly recorded books; Gamma fields disagree and the V3 spread sample was unrepresentative; recorded depth exists only for 72 V3 markets plus one 200-market snapshot.
6. Can we establish whether a simulated historical position was actually executable? **NO**. no recorded quote exists for any historical entry and the open state of a past market is unobservable.
7. Can the collector reliably observe new events? **PARTIALLY**. hardened and tested; REST polling is intermittent by construction; WebSocket blocked by owner rule.
8. Can we trust portfolio and P&L calculations? **PARTIALLY**. arithmetic verified exactly on hand-calculated scenarios; depth assumed unlimited and marks sparse, so risk figures are not trustworthy.
9. Can future model evaluations be protected against leakage? **PARTIALLY**. per-dataset lock and verified fingerprints exist and are tested; the walk-forward still purges by closed time and no new untouched dataset exists yet.
10. Is the infrastructure ready for a scientifically valid V4 research campaign? **NO**. execution verification, wallet accounting and on-chain attribution are FAIL or BLOCKED; a V4 restricted to L1 predictive questions on new data could rely on the checked parts.

No global YES is given: essential components remain unverified or failed.

## Limits of this report
- Mocked or synthetic tests prove logic only; live numbers come from the probes named in data_source_inventory.json.
- One time-of-day window for the order-book sample (UTC hour 03).
- Visual validation of the V3 dashboard (reports/v3/dashboard.html) is INCOMPLETE: the Claude browser extension was not connected during this campaign, so the page was not rendered or inspected. Its numbers were checked against the JSON files only through the report annotations.

