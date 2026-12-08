# Research log

## 2026-11-26
(Run ids use UTC and may show the following date.)

1. Environment: 2 vCPU, 7.8 GB RAM, Python 3.12. Data hosts blocked by network policy; GitHub allowed.
2. Chose the pinned Marketlens sample. Found: `volume_usd` unreliable; a type-guessing CSV reader
   turned "Yes"/"No" winners into booleans; book deltas carry the next trade's timestamp.
3. Pre-registered the primary hypothesis and gates (commit before any strategy result).
4. Synthetic calibration showed the pre-registered estimator was biased (momentum "significant" in
   58% of efficient-market seeds). Amendment A1. Regression test added.
5. First real campaign: 132 executed, no candidate, holdout sealed.
6. Fixed the Deflated Sharpe benchmark. Added positive control: knowing the outcome yields about
   +39c per share, its mirror about -44c, so scoring and outcome joins are wired correctly.
7. Built portfolio simulation, paper trading, reports, CLI, tests, reconciliation.

8. Independent recomputation of the best development rule first disagreed by 1c (gross). Cause: two
   crossed-book filters that were not written down. With them applied, gross and net match exactly.
   Now documented.

## Findings worth remembering
- Development gross edge: raw p < 0.05 in 7 of 124 tests, about what chance gives. None survives BH.
- The market price beat every model out of sample; several models were significantly worse.
- Primary: gross +0.9c, net -0.8c in development; interaction near zero with a wide interval.
- S18: apparent bucket arbitrage of about 1c is smaller than fees on the legs and the price at
  execution. Complete baskets lost money.
- The portfolio simulation of the primary rule shows a small development profit despite a negative
  per-share edge. It is noise: wide interval, negative without the best event, better with a slower
  fill.

## Post hoc, exploratory (not evidence)
Three rules had net BH q about 0.09 on validation: S04-pct95-rv300, S04-pct95-rv1800 and
S10-n10-w60 (about +9c to +12c, 9 to 10 matches). All three failed development. On development
**esports matches only**, over overlapping hours, they lost 2.6c, 5.3c and 3.7c (15 to 18 matches).
The simplest reading is noise. A different idea, that in-play order flow sometimes leads esports
prices, could be tested only with a new pre-registration on new days.

## Final verification (2026-11-26)

- Found while writing the report: the command-line path for trades-only data (official API) crashed.
  Fixed, with an end-to-end command test against a fake server. Lesson: test the commands a user
  runs, not only the functions behind them.
- Fresh clone, setup script, `research-all --force`: 628 compared values identical to the committed
  campaign, same dataset version, feature version and holdout hash, 72 tests passed, 5.6 minutes.
  Same machine and same Python interpreter, so this does not show cross-platform reproduction.

## Prioritized next research
1. **Get wallet data where access is permitted.** The core question is untested. Run the official
   API smoke profile on your own machine, fix any schema assumption, then pre-register wallet
   hypotheses (S05 to S09) before the research profile. Trades only: signal study first.
2. **Many more independent events, many days.** For the primary rule's current variance, detecting
   2c needs about 370 clusters and 1c about 1,500. Spread them over weeks and categories.
3. **Execution validation on real books** for anything that survives step 1 and 2. Archive licenses
   (one is non-commercial) and size (about 1.26 GiB per hour) need a filtered download plan or an
   explicit budget increase.
4. **Check tradability early.** Before investing in an international-platform signal, decide what you
   could legally use it for from the United States. Check whether Polymarket US publishes enough data
   to study a comparable question there.
5. **Prospective paper observation** only after a frozen candidate exists.
6. **Do not** add more rule variants on the current sample. It adds false positives, not knowledge.

## 2026-11-27 V2 campaign (see reports/v2_report.md for every number)

1. Verified the public price-history, listing and batch endpoints and read both platforms' documentation
   (docs/feasibility.md). The batch POST endpoint is not used (GET only rule).
2. Pre-registered V2 (config/preregistration_v2.yaml), then built dataset A (listing by tag and day, price
   history) and dataset B (taker trades with wallets). Final-period events are stored under data/protected and were never opened.
3. Found and fixed before real results: named-outcome markets dropped (A1), coarse price at the decision time (A2),
   collapsed intervals on all-win cells (A4), a safety test caught a stray `httpx` import (re-exported from the single client).
4. Found after the first full run: validation tests with 3 to 8 clusters entering the correction (A5), fixed with a regression test.
5. Outcome of the campaign is in the report: no calibration candidate, holdout sealed, wallet and model families under-powered.
6. Dataset A, B and downloads: see the report's resource table. Remaining budget is large; the binding constraint is sample size, not bytes.

## Prioritized next steps (after V2)
1. **More independent events** for dataset B and for the 85 to 99 percent calibration cells, as a NEW pre-registered dataset
   (new splits, new holdout), because widening the sample after looking is only clean when registered first.
2. **Real order books** (dataset C) for the exhaustive-set screen: it is the only place a positive net number appears, and only without quotes.
3. **Prospective observation** (dataset D) only for a frozen candidate. None exists.
4. **Owner decision:** whether the public, unauthenticated US price-history host may be added to the allowlist for a US-specific dataset.

## 2026-11-27 to 2026-11-28 V3
- Corrected V2 audit defects A to H (commit 04314a6). Preregistered V3 before any fresh data (261e919), amendments V3-A1 to A5.
- Probed live APIs: maker rows, book order contradiction, exchange event layout verified on live receipts, free RPC endpoints unreliable.
- Collected dataset D (5,760 snapshots), A2 (1,260 events), B2 (30 recon markets, 40 wallets, 0.45 GB cap hit).
- Dev/validation run, freeze, A2 evaluation (four reads, see V3-A3 to A5). Answer: INCONCLUSIVE (L2 only, underpowered).

## 2026-11-27 V3.1 data integrity campaign (no strategy research)
Baseline e43dc84. Criteria written first (`config/data_readiness_criteria.yaml`), then probes, fixes and tests; 16 audit findings classified (15 confirmed, 1 partially confirmed) plus 2 more found. A2 marked consumed. Results: `reports/v3_1_quality/executive_report.md`. Rebuild offline with `.venv/bin/python -m appl v31-report`.

## 2026-12-06 Data access resolution
Access research from public pages (Vike pricing, terms and API docs; Polymarket docs and terms; free dataset cards), identity-level audit of
experiments 1 and 2 against the sealed V2 final holdout, and resource estimates. No provider request was made and no message was sent.
Institute page unreadable (HTTP 403, not retried). Proposed, not yet in force: `holdout_identity.py` guard with a 2 day end-date margin
(needs an owner decision and a dated amendment before use on new data). Outputs: `reports/data_access_resolution/`.

## 2026-12-06 Prospective research preparation (no data collected)
Owner accepted the data-access report and authorized preparation: holdout end-date margin fixed at 2 days (`config/amendment_holdout_identity_1.yaml`,
guard in `holdout_identity.py`), huggingface.co allowlisted for metadata endpoints of five named datasets only (no file content, no redirects, no request made),
and a scheduled-snapshot collector built on the existing engine (`src/appl/prospective/`, `docs/prospective_collector.md`). Draft registration
`config/preregistration_prospective_1.yaml` (not frozen). Offline simulation passes (`reports/prospective/offline_simulation.json`, synthetic, never evidence).
The collector refuses to run: the provider-permission gate stays closed; the Polymarket Institute guide is relevant evidence of intended research use but
does not by itself settle the automated-collection terms. Experiment 2 settlement completion waits for the Vike reset (00:00 UTC on 2026-12-07).

## 2026-12-07 EM2-MF multifactor model (developmental, no new data)
Registered before fitting (`config/preregistration_em2.yaml`, one amendment before any economic result). Price-history and cross-market model with the market
price as prior, walk-forward on datasets A2 and A (sports excluded). It does not improve on the market price and does not merit prospective evaluation.
Order-book and external tiers could not be trained. No independent validation exists. Results: `reports/em2/executive_report.md`. The listed prospective
collector defects were fixed offline; the gates stay closed.


## 2026-12-08 VIKE-EXP-1: weather forecasts, culture recalibration, order-book features (new data)
Registered before any new outcome (amendments A1 to A4). None of the four primary hypotheses is demonstrated: the forecast-only weather model is clearly
worse than the market, the blend and the culture model are indistinguishable from it, the order-book test is underpowered. Retrospective, one late-November
period. One unregistered weather pattern (frozen EM1 buying "No" on cheap temperature ranges) is registered for the delayed replay (VIKE-REPLAY-1), where it
is blocked until a settlement rule for the new position system is chosen. Results: `reports/vike_expanded_research/actual_research_results.md`.
