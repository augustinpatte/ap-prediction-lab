# AP Prediction Lab: executive report

Run `20261127T052742Z`, dataset `96e87fdbd8a07a8b`, features `96e87fdbd8a07a8b-7d9276e8a1be`, config `57f0658ea8c1`, seed 20261126. Data class: EXECUTION_SIMULATED_ON_RECORDED_BOOKS.

## Conclusion: A

No credible informational advantage discovered with the available data.

This is not proof that no advantage exists. The sample is small and the test can only see large edges (see Power below).

## Data

- Markets: 2,278. Event clusters: 143 (target for serious conclusions: 200).
- Trade rows: 1,120,033. Reconstructed taker orders: 1,117,125. Book observations: 1,742,317. Wallets: 0.
- Coverage: 2026-06-06T03:00:11Z to 2026-09-10T23:36:16Z, discontinuous.
- Storage under data/: 457 MB (raw 232 MB). Budget: 5.0 GB.
- Reconciliation against the publisher manifest (rows and market files): all chapters match.
- Quality: taker side consistent with the book on 86.2% of orders with a two-sided uncrossed book; 12.1% of orders saw a crossed book; outcome mapping agreed with final prices in 1,364 of 1,371 research-split markets.
- Independent re-read of 60 sampled raw files (28,468 trade rows): 0 markets with mismatching totals.
- Approximate external outcome check, Bitcoin markets against the Binance tape: 400 of 408 agree. Median move in disagreements: 0.6 basis points, against 7.3 across all windows.
- NOT reconciled against Polymarket's own API or the blockchain: neither was reachable.
- Split development: 86 clusters, {'crypto': 408, 'esports': 198, 'finance': 11, 'sports': 1441, 'weather': 33}.
- Split final: 28 clusters, {'esports': 90}.
- Split validation: 29 clusters, {'esports': 97}.

## Experiments

- Families defined: 20. Families executed on real data: 15.
- Registered: 157. Executed: 132. Statuses: {'FAILED': 89, 'INCONCLUSIVE': 43, 'INVALID_DATA': 25}.
- With at least 20 development clusters: 118; of those, net positive in development: 29.
- Development gross edge: 7 of 124 tests had raw p < 0.05 (chance alone predicts about 6). After BH correction at q < 0.10: 0 gross, 0 net.
- Probability of backtest overfitting (CSCV): 0.40. Deflated Sharpe of the best development strategy (S01-abs10000): 0.42 (evidence would need about 0.95).

## Best results

Reading note: headline gross covers every signal with an uncrossed book at execution time; headline net covers only filled orders. They are different samples, so net can exceed gross when the price limit or spread filter rejects signals that went on to lose. On the same filled trade, net is always below gross.


- Best development (selected on development, so optimistic): `S01-abs10000`: gross +9.92c, net after fees and execution +7.41c per share, 95% CI [-0.17c, +14.63c], 29 event clusters, 262 fills, BH q = 1.00.
  The same rule on validation: `S01-abs10000`: gross -17.00c, net after fees and execution -18.60c per share, 95% CI [-69.09c, +31.89c], 2 event clusters, 2 fills, BH q = 0.96.
- Best validation among rules with 10+ clusters (also a selection after looking, so it is NOT an independent validation): `S10-n3-w10`: gross +17.07c, net after fees and execution +17.92c per share, 95% CI [+8.18c, +28.91c], 10 event clusters, 64 fills, BH q = 0.23. On development: `S10-n3-w10`: gross +0.90c, net after fees and execution -0.72c per share, 95% CI [-3.09c, +1.39c], 67 event clusters, 2400 fills, BH q = 1.00.
- Independently validated candidates: 0.
- Not hidden: 3 rule(s) have net BH q < 0.10 on VALIDATION. The pre-registered gates require development evidence first, and these are their development results: `S04-pct95-rv300` validation +11.72c on 10 clusters, development -2.22c on 65; `S04-pct95-rv1800` validation +8.68c on 9 clusters, development -1.53c on 51; `S10-n10-w60` validation +11.70c on 10 clusters, development -0.92c on 65.
- Final holdout: SEALED. no candidate passed development and validation; holdout kept unopened by rule

## Primary hypothesis (pre-registered): large directional trades in stable markets

- development: `S03-PRIMARY`: gross +0.90c, net after fees and execution -0.83c per share, 95% CI [-4.66c, +2.54c], 57 event clusters, 682 fills, BH q = 1.00.
  Minus matched controls: +1.99c CI [-1.94c, +5.33c]. Size x stability interaction: +0.41c CI [-3.60c, +4.47c].
- validation: `S03-PRIMARY`: gross +2.91c, net after fees and execution +0.35c per share, 95% CI [-15.68c, +16.41c], 11 event clusters, 53 fills, BH q = 0.90.
  Minus matched controls: -2.70c CI [-18.42c, +13.10c]. Size x stability interaction: -4.20c CI [-22.90c, +16.77c].
- Verdict: **FAILED**. development net per share -0.0083 after costs (point estimate <= 0, CI includes zero). No evidence that low volatility adds information beyond trade size.

## Power: what this study could and could not see

- Primary test, development: smallest net edge detectable with 80% power is about +5.08c per share.
- Median across eligible rules: +6.29c.
- A coin-flip direction at the same moments nets a median of -2.40c per share. That is the cost hurdle.
- Rough event clusters needed for the primary rule to detect a net edge of 1c / 2c / 3c: 1,471 / 368 / 164. This scales the current variance, which will differ in other categories.
- An edge of a few cents, which would matter economically, cannot be ruled out.

## Costs, drawdowns and capital

### S03-PRIMARY
Pre-registered primary hypothesis (chosen before any result).

| Split | Capital | Trades | Gross P&L | Fees | Net P&L | Net 95% CI | Max DD | Stress DD | Net after $50/mo |
|---|---|---|---|---|---|---|---|---|---|
| development | 100 | 59 | -27.90 | 4.34 | -32.24 | -88 to 33 | 48.99 | 58.87 | -178.29 |
| development | 250 | 98 | 23.64 | 10.06 | 13.58 | -112 to 187 | 76.86 | 94.37 | -132.48 |
| development | 500 | 101 | 44.61 | 20.24 | 24.36 | -232 to 353 | 156.28 | 191.07 | -121.70 |
| development | 1,000 | 101 | 92.75 | 40.41 | 52.34 | -459 to 706 | 307.07 | 377.17 | -93.72 |
| development | 2,500 | 102 | 246.84 | 99.85 | 146.99 | -1142 to 1795 | 742.85 | 919.10 | 0.93 |
| development | 5,000 | 102 | 549.07 | 197.29 | 351.78 | -2207 to 3642 | 1421.44 | 1775.41 | 205.72 |
| development | 10,000 | 103 | 1092.03 | 390.06 | 701.97 | -4401 to 7290 | 2783.10 | 3492.73 | 555.91 |
| validation | 100 | 4 | 3.60 | 0.25 | 3.34 | -6 to 11 | 1.97 | 7.87 | 2.86 |
| validation | 250 | 13 | 1.46 | 1.20 | 0.26 | -26 to 24 | 19.45 | 53.49 | -0.27 |
| validation | 500 | 13 | 2.93 | 2.40 | 0.53 | -52 to 47 | 38.91 | 106.99 | -0.00 |
| validation | 1,000 | 13 | -3.52 | 4.63 | -8.15 | -110 to 83 | 77.82 | 208.76 | -8.68 |
| validation | 2,500 | 13 | -48.77 | 10.85 | -59.63 | -304 to 177 | 194.51 | 500.17 | -60.16 |
| validation | 5,000 | 13 | -129.80 | 21.05 | -150.85 | -637 to 331 | 388.95 | 985.71 | -151.38 |
| validation | 10,000 | 13 | -301.29 | 40.98 | -342.27 | -1306 to 631 | 777.61 | 1952.86 | -342.81 |

How to read the $1,000 development line: net 52 USD. Without its best event: -193. Without its best five: -398. Random direction at the same moments: 5th to 95th percentile -526 to 174. With 60s latency instead of 2s: 121. The portfolio takes one position per market (493 later signals skipped) and stakes dollars, not shares, so it is a different sample from the per-share statistic and its sign can differ.
A slower copier doing better than a fast one is not what an information edge looks like.

### S01-abs10000
Best development net edge. SELECTED AFTER LOOKING at development: its development column is optimistic by construction.

| Split | Capital | Trades | Gross P&L | Fees | Net P&L | Net 95% CI | Max DD | Stress DD | Net after $50/mo |
|---|---|---|---|---|---|---|---|---|---|
| development | 100 | 19 | -12.60 | 1.30 | -13.90 | -40 to 18 | 21.72 | 23.88 | -126.66 |
| development | 250 | 49 | 52.20 | 4.40 | 47.80 | -19 to 123 | 17.77 | 37.70 | -65.03 |
| development | 500 | 52 | 98.57 | 8.87 | 89.69 | -45 to 238 | 35.54 | 77.94 | -23.13 |
| development | 1,000 | 52 | 199.85 | 17.54 | 182.31 | -94 to 485 | 71.08 | 158.42 | 69.48 |
| development | 2,500 | 52 | 501.41 | 43.51 | 457.90 | -220 to 1201 | 177.69 | 399.86 | 345.08 |
| development | 5,000 | 52 | 1000.19 | 86.89 | 913.30 | -446 to 2390 | 355.32 | 802.26 | 800.47 |
| development | 10,000 | 54 | 1992.83 | 173.57 | 1819.26 | -898 to 4772 | 710.47 | 1607.06 | 1706.43 |
| validation | 100 | 0 | 0.00 | 0.00 | 0.00 | n/a | 0.00 | 0.00 | 0.00 |
| validation | 250 | 2 | -2.42 | 0.15 | -2.57 | -10 to 5 | 4.84 | 9.68 | -2.72 |
| validation | 500 | 2 | -4.83 | 0.31 | -5.14 | -19 to 9 | 9.68 | 19.36 | -5.29 |
| validation | 1,000 | 2 | -9.67 | 0.62 | -10.29 | -39 to 18 | 19.35 | 38.71 | -10.43 |
| validation | 2,500 | 2 | -24.16 | 1.55 | -25.71 | -97 to 45 | 48.38 | 96.79 | -25.86 |
| validation | 5,000 | 2 | -48.33 | 3.10 | -51.43 | -194 to 91 | 96.76 | 193.57 | -51.57 |
| validation | 10,000 | 2 | -96.66 | 6.19 | -102.85 | -387 to 181 | 193.52 | 387.14 | -102.99 |

How to read the $1,000 development line: net 182 USD. Without its best event: 83. Without its best five: -45. Random direction at the same moments: 5th to 95th percentile -311 to 242. With 60s latency instead of 2s: 179. The portfolio takes one position per market (149 later signals skipped) and stakes dollars, not shares, so it is a different sample from the per-share statistic and its sign can differ.

USD. Rewards excluded. The portfolio tables show scale effects, not expected income. No strategy passed, so no break-even capital is meaningful.

## Failed hypotheses

| Family | Outcome |
|---|---|
| S01 Absolute whale transactions | 3 FAILED, 3 INCONCLUSIVE |
| S02 Relative whale transactions | 12 FAILED |
| S03 Whale transactions in low-volatility markets | 8 FAILED, 6 INCONCLUSIVE |
| S04 Whale transactions in high-volatility markets | 3 FAILED, 9 INCONCLUSIVE |
| S05 Wallet-specific abnormal activity | 3 INVALID_DATA |
| S06 Historically skilled wallets | 5 INVALID_DATA |
| S07 Category specialization | 5 INVALID_DATA |
| S08 Independent informed consensus | 6 INVALID_DATA |
| S09 Wallet disagreement | 6 INVALID_DATA |
| S10 Transaction clustering | 7 FAILED, 1 INCONCLUSIVE |
| S11 Probability momentum | 10 FAILED, 2 INCONCLUSIVE |
| S12 Probability mean reversion | 12 FAILED |
| S13 Favorite-longshot calibration | 7 FAILED, 1 INCONCLUSIVE |
| S14 Time-to-resolution effects | 6 FAILED, 2 INCONCLUSIVE |
| S15 Category-level market efficiency | 2 FAILED, 3 INCONCLUSIVE |
| S16 Order flow imbalance | 7 FAILED, 2 INCONCLUSIVE |
| S17 Order book microstructure | 6 INCONCLUSIVE |
| S18 Related-market consistency | 6 INCONCLUSIVE |
| S19 Interpretable statistical models | 8 FAILED |
| S20 Machine learning ensemble | 4 FAILED, 2 INCONCLUSIVE |

Models: of 28 out-of-sample model/split comparisons, 0 beat the market price with a 95% CI above zero and 9 were worse with a CI below zero.

## Audit

- PASS: no outcome-bearing column in the feature table
- PASS: features and signals unchanged when the future is deleted
- PASS: every fill uses a book observed after decision time + latency
- PASS: no simulated fill exceeds displayed liquidity inside the limit
- PASS: each event cluster sits in exactly one split
- PASS: splits are ordered by cluster resolution time
- PASS: research outcome table contains no final-period outcome
- PASS: random-direction placebo stays near the 5% false positive rate
- PASS: positive control: an outcome-peeking signal scores a large profit and its mirror a large loss
- PASS: net never exceeds the pre-fee result (fees are applied)

- **Was future information used?** No leakage detected by the truncation test.
- **Were data timestamps accurate?** Partly. Timestamps are monotonic per market, but book changes are stamped at the next trade, and the recorder is a third party that could not be reconciled against the exchange.
- **Were market outcomes actually available when used?** Outcomes are used only for settlement and scoring. Wallet history and model training require resolved_ms strictly before the decision.
- **Were wallet classifications point-in-time correct?** Not applicable: no wallet identifiers.
- **Were simulated prices realistically executable?** Fills use books observed after decision plus latency. Queue position and market impact are NOT modeled.
- **Were transaction costs included?** Taker fees at the current published rates, with 0x and 2x scenarios. Historical rates unverified.
- **Was enough liquidity available?** No sampled fill exceeded displayed depth.
- **Was a result driven by a single event?** See without_top1_cluster in the robustness table. Fragile: {'S03-PRIMARY': ['validation: net turns -0.0152 under latency_10s', 'validation: net turns -0.0070 under fee_x2', 'validation: net turns -0.0026 under liquidity_50pct', 'validation: net turns -0.0286 under without_top1_cluster']}
- **Was a result dependent on one wallet?** Not testable without wallet identifiers.
- **Was a result dependent on one market category?** Validation holds a single category (see split manifest), so cross-category dependence cannot be excluded for anything seen in validation.
- **Were there enough independent observations?** No for historical validation: 143 event clusters in total, 200 are targeted.
- **Was the model selected after observing the test set?** No final-period outcome entered the research path.
- **Does the improvement survive multiple testing correction?** 0 experiment(s) have development net-P&L BH q < 0.10 across all executed experiments.
- **Could the observed performance be explained by chance?** For every experiment without q < 0.10 and a positive validation result: yes, chance is a sufficient explanation.

## Limitations

- Vendor-selected sample of 7 showcase chapters between 2026-06-05 and 2026-09-10; not random.
- Validation (and final) splits contain only Counter-Strike matches from about one day.
- Taker orders reconstructed from same-millisecond fills.
- Book changes are stamped at the next trade, so effective execution delay exceeds nominal latency.
- Orders with a crossed pre-trade book match no rule.
- No wallet identifiers.
- Splits are ordered by event RESOLUTION time, so trading windows overlap between splits. Model training is purged; rules need no training.
- Historical fee schedule dates unknown: current rates assumed.
- Queue position, market impact on other participants and venue rejections are not modeled.
- See docs/limitations.md for the full list, including Amendment 1 and disclosures.

## Tests

73 passed, 0 failed, 0 errors, 0 skipped (of 73).
Reproducibility (`audit-results`, run `20261127T052742Z`): 157 experiments recomputed, 0 differences.

## Blockers

- Polymarket's APIs and every external archive were blocked by the build environment's network policy (proxy 403). Not bypassed. Result: no wallet data.
- Adding two candidate GitHub repositories was denied by the session's permission system. Not bypassed.
- Polymarket's terms of use were not retrieved.

## Money and storage

Money spent on data, services or infrastructure: 0 USD. Data on disk: 457 MB of a 5.0 GB budget.

## Next research, in priority order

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

## Reproduce

```bash
bash scripts/setup.sh
.venv/bin/python -m appl research-all
.venv/bin/python -m appl audit-results
.venv/bin/python -m pytest -q --junitxml=reports/tests.xml
.venv/bin/python scripts/independent_check.py
.venv/bin/python -m appl generate-report
```

Files: reports/executive_report.md, reports/dashboard.html, reports/data_quality.json, reports/reconciliation.json, reports/synthetic_calibration.json, experiments/results/registry.jsonl, docs/.
