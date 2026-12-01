# Multi-strategy recorded-market validation: executive report

Registration b22d91ee78deefd9346f023e58ef5cc1f364baecacfede8f40bc3fb1de3ba6d8. Private research, deterministic paper simulation, no order, wallet or key. A negative answer is a valid result.

## Status: NO REAL ECONOMIC RESULT YET

No genuine recorded-market comparison exists yet. Every economic cell in the dashboard and in the JSON result files is labelled PENDING; no synthetic number is shown as evidence.

The blocker is external and measured: the Vike free plan allows 400 requests per UTC day, the quota reads 0, and the provider reset header is "2026-12-02" (read as 2026-12-02T00:00:00Z). The replay needs one end date per condition (509 of 509 outstanding), which takes two quota days before settlement hints can start.

## Portfolio allocation (amendment A1, registered before any outcome access)

Every executable strategy has two independent $1,000 hypothetical portfolios: the registered reference (S1-P0-T600) and TARGET50 (TARGET50-T600). TARGET50 sizes each acquisition from cost-basis equity (cash plus unsettled acquisition cost): at most 5% of equity per position, 5% per event (slug-family proxy, not a verified event), 10% per verified related-event group (inactive here: none exist), and it stops when committed cost reaches 50% of equity. It never forces an investment, never raises a price ceiling, never assumes unlimited depth. The limits are new experimental parameters, not proven optimal, and are not applied to any reference portfolio. Utilisation below 50% is a valid outcome and is not inferior performance.

Capital recycling: the frozen journals keep the registered conservative pending accounting. A separately labelled accounting replay (`ledger.py`) then merges verified settlements at their historical availability time (block time + 127) into the chronological stream, copying the frozen decisions byte for byte and never changing which opportunities qualified.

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
* **118 of 509 archive conditions have token ids that are not ordinary USDC.e binary position ids** and cannot be settled by the supported mechanism; they will be excluded and counted. Every unmatched condition equals the position ids derived from a wrapped-collateral address, which is consistent with neg-risk markets (the Vike neg_risk flag decides). The exact matches show the ids are CTF position ids under that collateral, but the address provenance and the way neg-risk conditions resolve are UNVERIFIED and not part of the registered protocol, so these conditions stay excluded and counted. Covering them would need an on-chain check of the address and a new amendment BEFORE any outcome is read; nothing was changed.
* **Block time is 1.5 s, not 2.1 s.** The default cursor cadence (40 blocks/min) only matches chain growth, so retrospective settlement uses provider hints or a burst scan.
* **The Hugging Face v2 archive is not usable for economic evaluation:** its reported November 13 to 15 coverage lies inside the protected V2 window, and upstream data terms are not stated (see `data_source_assessment.md`).

## Not claimed

No profitability, income or confirmation is claimed. One day of decisions supports no significance statement and no daily, monthly or annual extrapolation. Fees are an assumed schedule, tops of book are not complete order books, and event identity is unavailable. Provider-listed archive gaps are not available, so every book carries gap_status "no_gap_detected", which is not a verification that no gap exists. Market acceptance of orders is inferred from a two-sided quote, not observed.

## Next

After 2026-12-02T00:00:00Z: `.venv/bin/python scripts/multi_strategy_pilot.py run`, repeated until it reports completion (see `operational_commands.md`).

Tests: 741 passed, 5 skipped in 103.57s (0:01:43).
