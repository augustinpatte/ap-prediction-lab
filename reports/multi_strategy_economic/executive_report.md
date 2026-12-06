# Multi-strategy recorded-market validation: executive report

Registration b22d91ee78deefd9346f023e58ef5cc1f364baecacfede8f40bc3fb1de3ba6d8. Private research, deterministic paper simulation, no order, wallet or key. A negative answer is a valid result.

## Status: REAL RESULTS PRESENT

Results below are generated from `portfolio_comparison.json` and `statistical_evaluation.json`. One UTC day of decisions, assumed fees, top of book only.

| Strategy | Acquired | Settled | Pending | Net P&L | Net / deployed | Screen |
|---|---:|---:|---:|---:|---:|---|
| B1-FAV-BENCH | 0 | 0 | 0 | unavailable | unavailable | NOT SHORTLISTED |
| C5-HIER-1H | 0 | 0 | 0 | unavailable | unavailable | NOT SHORTLISTED |
| C5-LOGISTIC-1H | 0 | 0 | 0 | unavailable | unavailable | NOT SHORTLISTED |
| CAL60-30D | 0 | 0 | 0 | unavailable | unavailable | NOT SHORTLISTED |
| CAL70-24H | 0 | 0 | 0 | unavailable | unavailable | NOT SHORTLISTED |
| CAL70-6H | 0 | 0 | 0 | unavailable | unavailable | NOT SHORTLISTED |
| EM1 | 0 | 0 | 0 | unavailable | unavailable | NOT SHORTLISTED |
| FAV90 | 0 | 0 | 0 | unavailable | unavailable | NOT SHORTLISTED |
| FAV98 | 0 | 0 | 0 | unavailable | unavailable | NOT SHORTLISTED |

**These tables cover the registered first-row execution rule only.** Four further simulated positions exist in the exploratory state-in-force sensitivity; they were filled from a quote carried past the end of the archive and are not evidence. Both resolutions, the position table, the 459 exclusions and the three-window coverage are in `recovery_report.md`.

## Portfolio allocation (amendment A1, registered before any outcome access)

Every executable strategy has two independent $1,000 hypothetical portfolios: the registered reference (S1-P0-T600) and TARGET50 (TARGET50-T600). TARGET50 sizes each acquisition from cost-basis equity (cash plus unsettled acquisition cost): at most 5% of equity per position, 5% per event (slug-family proxy, not a verified event), 10% per verified related-event group (inactive here: none exist), and it stops when committed cost reaches 50% of equity. It never forces an investment, never raises a price ceiling, never assumes unlimited depth. The limits are new experimental parameters, not proven optimal, and are not applied to any reference portfolio. Utilisation below 50% is a valid outcome and is not inferior performance.

Capital recycling: the frozen journals keep the registered conservative pending accounting. A separately labelled accounting replay (`ledger.py`) then merges verified settlements at their historical availability time (block time + 127) into the chronological stream, copying the frozen decisions byte for byte and never changing which opportunities qualified.

### Ledger-basis results (generated from `portfolio_ledgers.json`)

| Strategy | Policy | Acquired | Settled | Pending | Net P&L | Return on $1,000 | Mean utilisation | Status |
|---|---|---:|---:|---:|---:|---:|---:|---|
| B1-FAV-BENCH | REFERENCE | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| B1-FAV-BENCH | TARGET50 | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| C5-HIER-1H | REFERENCE | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| C5-HIER-1H | TARGET50 | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| C5-LOGISTIC-1H | REFERENCE | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| C5-LOGISTIC-1H | TARGET50 | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| CAL60-30D | REFERENCE | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| CAL60-30D | TARGET50 | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| CAL70-24H | REFERENCE | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| CAL70-24H | TARGET50 | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| CAL70-6H | REFERENCE | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| CAL70-6H | TARGET50 | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| EM1 | REFERENCE | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| EM1 | TARGET50 | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| FAV90 | REFERENCE | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| FAV90 | TARGET50 | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| FAV98 | REFERENCE | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |
| FAV98 | TARGET50 | 0 | 0 | 0 | unavailable | unavailable | unavailable | UNAVAILABLE: no simulated acquisition |

A portfolio without positions holds its $1,000 in cash; that is not evidence of profit or loss. No strategy is ranked or declared a winner.

## What was built and verified (all tested, none of it evidence)

1. A common deterministic strategy interface. The input type has no outcome or clock field; EM1 through the interface is proven identical to the legacy path.
2. Eight registered strategies and two controls run through one engine, one observation table and one outcome-blind universe, each with its own $1,000 portfolio.
3. Recovered lead orientation: the gap is outcome frequency minus the price of the NAMED contract, so a positive gap means acquiring the named side. The V3 prose that said the opposite was already corrected in the V3.1 annotations; the code was never wrong.
4. Frozen parameters from pre-2026-10-01 training data only; original C5 betas reused after a bit-level refit match; registration hash-verified at every stage.
5. A persistent quota state that refuses to poll an exhausted endpoint, a resumable checkpointed lookup, a shared resolution-proof cache with one proof per condition applied idempotently to every portfolio, and historical capital availability kept apart from verification time.
6. A Polygon access audit and settlement capacity analysis (measured and extrapolated numbers are labelled).
7. TARGET50 dynamic allocation inside the shared engine, the settlement-merged accounting replay, and a self-contained local dashboard that makes no network request.

## Findings that matter now

* **The leads are calibration gaps, not acquisition rules.** No original economic rule was ever frozen for them (EM1 is the only one). The rules here are new and exploratory: ceiling = frozen training frequency minus a margin of 2 standard errors minus fee.
* **Calibrated favourite rules cannot be eligible.** With the conservative margin the FAV90 ceiling is 0.819 against a region of 0.875 to 0.925, and FAV98 0.914 against 0.975 to 0.985 (politics fee rate). A perfect training record does not make a 98 cent price attractive. Whether buying favourites pays is answered by the B1 benchmark, with breakeven frequency, loss size and tail reported.
* **No low-price hypothesis was recoverable.** V1 S13 (favourite-longshot) failed 7 of 8; V2 longshot cells have negative gaps. The recollection of promising cheap contracts most plausibly traces to the reversed V3 sentence about the first-listed contract priced 30 to 40 percent. It wins LESS often than priced; the profitable orientation is the complement, which CAL60-30D already covers.
* **118 of 509 archive conditions have token ids that are not ordinary USDC.e binary position ids** and cannot be settled by the supported mechanism; they will be excluded and counted. Every unmatched condition equals the position ids derived from the wrapped collateral of neg-risk markets (address verified on chain 2026-12-06, after this universe was frozen). They stay excluded here; the separately registered experiment 2 supports them with its own settlement adapter. Most conditions the neg_risk rule excluded are NOT these: see recovery_report.md.
* **Block time is 1.5 s, not 2.1 s.** The default cursor cadence (40 blocks/min) only matches chain growth, so retrospective settlement uses provider hints or a burst scan.
* **The Hugging Face v2 archive is not usable for economic evaluation:** its reported November 13 to 15 coverage lies inside the protected V2 window, and upstream data terms are not stated (see `data_source_assessment.md`).

## Not claimed

No profitability, income or confirmation is claimed. One day of decisions supports no significance statement and no daily, monthly or annual extrapolation. Fees are an assumed schedule, tops of book are not complete order books, and event identity is unavailable. Provider-listed archive gaps are not available, so every book carries gap_status "no_gap_detected", which is not a verification that no gap exists. Market acceptance of orders is inferred from a two-sided quote, not observed.

## Next

The experiment has reached outcome access and its journals are frozen. Larger samples belong to separately registered experiments (see `reports/multi_strategy_2/report.md`).

Tests: 741 passed, 5 skipped in 103.57s (0:01:43).
