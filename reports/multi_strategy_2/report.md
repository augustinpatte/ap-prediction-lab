# Experiment 2: expanded multi-strategy comparison

Registration `37de911cc272e298807866f8fe19ccff68e37bdece4b98a33890b90f5e1e09a3`, amendment A1 `c1174ca9b82e43a3c2e224bd40c40ef9666569657586897723a04bc00a2ea2e7`. Retrospective recorded top-of-book paper simulation: no order, wallet, key or spend. Data © Vike (vike.io). A negative answer is a valid result.

## What data it uses

The first registered request, a 2026-11-17 file, was refused (HTTP 403) and no file dated that day or later was requested again. Amendment A1, written before any new quote was received, moved the acquisition to categories of 16 November that the provider serves to this key and that had never been downloaded.

| Category | Day | Bytes |
|---|---:|---:|
| weather | 2026-11-16 | 182,527,508 |
| finance | 2026-11-16 | 74,081,343 |
| economy | 2026-11-16 | 68,960,301 |
| geopolitics | 2026-11-16 | 69,254,963 |
| pop-culture | 2026-11-16 | 116,077,661 |
| crypto | 2026-11-16 | 397,563,720 |
| sports | 2026-11-16 | 593,877,238 |

Total acquired: 1,502,342,734 bytes. **This is still one UTC day**: more categories and conditions, not more days.

## Universe (built without reading any outcome)

Conditions in the files: 12,417. Admitted: 2,929 in 1,088 slug families. Decision instants inside the day: 3,790; usable at decision time: **3,634** (experiment 1 had 3).

| Exclusion | Conditions |
|---|---:|
| admitted by experiment 1 | 50 |
| end inside sealed window | 30 |
| no decision instant inside recorded days | 2,490 |
| no metadata within request budget | 6,886 |
| not two tokens in archive | 1 |
| previously studied | 12 |
| slug family of experiment 1 | 19 |

| Horizon | Usable decisions |
|---|---:|
| 14d | 3 |
| 1h | 1,414 |
| 24h | 422 |
| 6h | 972 |
| 72h | 6 |
| 7d | 817 |

| Category | Usable decisions |
|---|---:|
| crypto | 480 |
| economy | 26 |
| finance | 92 |
| geopolitics | 10 |
| politics | 9 |
| pop-culture | 58 |
| sports | 2,090 |
| tech | 2 |
| weather | 867 |

| Settlement structure | Conditions |
|---|---:|
| ctf_usdce_binary | 1,961 |
| negrisk_wcol | 968 |

Metadata: 5,519 of 12,417 conditions obtained before the request reserve was reached; completed list queries: 2026-11-16, november-16, november-17. The sample over-represents markets whose title names these dates. It is an inclusion rule, not a random sample.

## Settlement

Needed: 1,386 conditions (309 holding a position in a frozen journal, 144 only needed by the accounting replay, a tier added after the first results that changes no decision). Verified on chain: 1,384. Not yet looked up: 0 (0 holding a frozen-journal position). Bulk provider pages: 60. Stopped early: no.

| Reason pending | Conditions |
|---|---:|
| the provider records no on-chain resolution (empty response) | 2 |

End-date check on 1,384 verified conditions: resolution came 2.2 h after the scheduled end at the median (range -182.8 to 228.9 h); 79 resolved before it. Where the end is not the moment the event happens (many sports markets), a horizon label such as 7d does not mean seven days before the event.

## Registered reference portfolios ($1,000 each, first recorded row after 600 s)

### A. Frozen journal (registered basis: no payout is reused)

| Strategy | Acquired | Settled | Pending | Cost | Net P&L (settled) | Net / deployed | Win rate | Break-even | Net at 2x fees | Net without top 5 clusters | Clusters | Screen |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B1-FAV-BENCH | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |
| C5-HIER-1H | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |
| C5-LOGISTIC-1H | 101 | 101 | 0 | $1,000.00 | -$93.05 | -9.30% | 72.3% | 76.1% | -$104.37 | -$139.44 | 26 | NOT SHORTLISTED |
| CAL60-30D | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |
| CAL70-24H | 5 | 5 | 0 | $37.54 | -$4.56 | -12.16% | 60.0% | 72.6% | -$4.85 | $0.00 | 5 | NOT SHORTLISTED |
| CAL70-6H | 23 | 23 | 0 | $220.36 | -$67.73 | -30.73% | 52.2% | 71.6% | -$70.75 | -$90.49 | 16 | NOT SHORTLISTED |
| EM1 | 101 | 101 | 0 | $998.71 | -$99.34 | -9.95% | 73.3% | 75.4% | -$109.23 | -$139.24 | 46 | NOT SHORTLISTED |
| FAV90 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |
| FAV98 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |

### B. Accounting replay (settled cash reused from its historical availability time)

Same frozen decisions; reused cash can fund more of them. Pending positions are not counted as zero.

| Strategy | Acquired | Settled | Pending | Cost | Net P&L (settled) | Net / deployed | Win rate | Break-even | Net at 2x fees | Net without top 5 clusters | Clusters | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B1-FAV-BENCH | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |
| C5-HIER-1H | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |
| C5-LOGISTIC-1H | 102 | 102 | 0 | $1,014.52 | -$102.08 | -10.06% | 71.6% | 76.1% | -$113.58 | -$148.46 | 27 | COMPLETE for this cohort |
| CAL60-30D | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |
| CAL70-24H | 5 | 5 | 0 | $37.54 | -$4.56 | -12.16% | 60.0% | 72.6% | -$4.85 | $0.00 | 5 | COMPLETE for this cohort |
| CAL70-6H | 23 | 23 | 0 | $220.36 | -$67.73 | -30.73% | 52.2% | 71.6% | -$70.75 | -$90.49 | 16 | COMPLETE for this cohort |
| EM1 | 192 | 192 | 0 | $1,895.05 | -$171.99 | -9.08% | 68.8% | 69.6% | -$196.36 | -$243.37 | 80 | COMPLETE for this cohort |
| FAV90 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |
| FAV98 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |

## TARGET50 portfolios ($1,000 each)

### A. Frozen journal (registered basis: no payout is reused)

| Strategy | Acquired | Settled | Pending | Cost | Net P&L (settled) | Net / deployed | Win rate | Break-even | Net at 2x fees | Net without top 5 clusters | Clusters | Screen |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B1-FAV-BENCH | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |
| C5-HIER-1H | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |
| C5-LOGISTIC-1H | 12 | 12 | 0 | $500.00 | -$23.10 | -4.62% | 66.7% | 71.6% | -$30.16 | -$114.10 | 11 | NOT SHORTLISTED |
| CAL60-30D | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |
| CAL70-24H | 5 | 5 | 0 | $130.62 | -$14.92 | -11.42% | 60.0% | 72.6% | -$15.83 | $0.00 | 5 | NOT SHORTLISTED |
| CAL70-6H | 13 | 13 | 0 | $486.28 | -$24.11 | -4.96% | 69.2% | 70.4% | -$31.22 | -$131.28 | 12 | NOT SHORTLISTED |
| EM1 | 12 | 12 | 0 | $500.00 | -$197.51 | -39.50% | 41.7% | 73.6% | -$203.92 | -$267.24 | 11 | NOT SHORTLISTED |
| FAV90 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |
| FAV98 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | NOT SHORTLISTED |

### B. Accounting replay (settled cash reused from its historical availability time)

Same frozen decisions; reused cash can fund more of them. Pending positions are not counted as zero.

| Strategy | Acquired | Settled | Pending | Cost | Net P&L (settled) | Net / deployed | Win rate | Break-even | Net at 2x fees | Net without top 5 clusters | Clusters | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B1-FAV-BENCH | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |
| C5-HIER-1H | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |
| C5-LOGISTIC-1H | 22 | 22 | 0 | $910.59 | -$96.94 | -10.65% | 63.6% | 73.7% | -$108.86 | -$197.33 | 21 | COMPLETE for this cohort |
| CAL60-30D | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |
| CAL70-24H | 5 | 5 | 0 | $130.62 | -$14.92 | -11.42% | 60.0% | 72.6% | -$15.83 | $0.00 | 5 | COMPLETE for this cohort |
| CAL70-6H | 14 | 14 | 0 | $540.16 | -$73.83 | -13.67% | 64.3% | 70.7% | -$81.66 | -$182.25 | 13 | COMPLETE for this cohort |
| EM1 | 30 | 30 | 0 | $1,139.18 | -$223.10 | -19.58% | 63.3% | 72.0% | -$238.40 | -$330.71 | 27 | COMPLETE for this cohort |
| FAV90 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |
| FAV98 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | UNAVAILABLE |

## Why accepted signals did or did not become positions (reference arm)

| Strategy | Model invocations | Accepted signals | Acquisitions | Execution outcomes |
|---|---:|---:|---:|---:|
| B1-FAV-BENCH | 6 | 2 | 0 | no_valid_post_latency_book 2 |
| C5-HIER-1H | 1148 | 0 | 0 | none |
| C5-LOGISTIC-1H | 1148 | 188 | 101 | recorded_depth_fill 101, no_valid_post_latency_book 54, insufficient_depth_or_budget 27, cash_shortage_or_insufficient_depth 5, cash_shortage 1 |
| CAL60-30D | 0 | 0 | 0 | none |
| CAL70-24H | 422 | 12 | 5 | no_valid_post_latency_book 6, recorded_depth_fill 5, insufficient_depth_or_budget 1 |
| CAL70-6H | 972 | 45 | 23 | recorded_depth_fill 23, no_valid_post_latency_book 21, insufficient_depth_or_budget 1 |
| EM1 | 3039 | 887 | 101 | no_valid_post_latency_book 390, cash_shortage_or_insufficient_depth 374, recorded_depth_fill 101, insufficient_depth_or_budget 22 |
| FAV90 | 6 | 0 | 0 | none |
| FAV98 | 6 | 0 | 0 | none |

## Portfolio groups (sums across independent accounts, never one account)

| Group | Accepted signals | Acquisitions | Distinct markets | Settled | Pending | Realized P&L summed over accounts |
|---|---:|---:|---:|---:|---:|---:|
| REFERENCE | 1134 | 230 | 190 | 230 | 0 | -$264.68 |
| SECONDARY | 10498 | 1232 | 264 | 1232 | 0 | -$2,006.64 |
| STATE-IN-FORCE | 2268 | 516 | 217 | 516 | 0 | -$645.60 |
| TARGET50 | 1134 | 42 | 38 | 42 | 0 | -$259.64 |

## State-in-force sensitivity (exploratory, S1-P0-T600)

The quote in force at decision plus latency is assumed still available. In a change-only archive that assumption cannot be checked, so these results are reported apart and never merged.

| Strategy | Acquired | Settled | Pending | Cost | Net P&L (settled) | Net / deployed | Win rate | Break-even | Net at 2x fees | Net without top 5 clusters | Clusters | Screen |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B1-FAV-BENCH | 2 | 2 | 0 | $18.89 | $1.47 | 7.80% | 100.0% | 92.8% | $1.40 | $0.00 | 2 | sensitivity only |
| C5-HIER-1H | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | sensitivity only |
| C5-LOGISTIC-1H | 101 | 101 | 0 | $1,000.00 | -$107.09 | -10.71% | 72.3% | 77.9% | -$117.22 | -$164.13 | 22 | sensitivity only |
| CAL60-30D | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | sensitivity only |
| CAL70-24H | 10 | 10 | 0 | $85.13 | $14.85 | 17.44% | 80.0% | 71.7% | $14.42 | -$6.10 | 10 | sensitivity only |
| CAL70-6H | 43 | 43 | 0 | $398.03 | -$60.19 | -15.12% | 62.8% | 71.8% | -$65.29 | -$87.46 | 29 | sensitivity only |
| EM1 | 101 | 101 | 0 | $1,000.00 | -$177.31 | -17.73% | 66.3% | 74.9% | -$188.48 | -$227.61 | 23 | sensitivity only |
| FAV90 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | sensitivity only |
| FAV98 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 | sensitivity only |

## Registered tests

Primary (EM1 S1-P0-T600, frozen basis, net per dollar deployed on settled positions): **-9.95%**. Weighted by slug family: -7.80%, 95% cluster-bootstrap interval -18.36% to 4.26%, 46 families. Status: COMPLETE for this cohort. The registration claims no significance for a single day.

| Calibration replication | Decisions | Clusters | Mean price | Win frequency | Gap | 95% interval | Holm p | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| CAL60-30D | 0 | 0 | N/A | N/A | N/A | N/A | N/A | UNAVAILABLE: no resolved in-cell decision |
| CAL70-24H | 36 | 32 | 0.709 | 0.719 | 0.010 | -0.162 to 0.156 | 1.000 | TESTED (event-level binary inference, conservative) |
| CAL70-6H | 73 | 52 | 0.702 | 0.718 | 0.015 | -0.118 to 0.119 | 1.000 | TESTED (event-level binary inference, conservative) |
| FAV90 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | UNAVAILABLE: no resolved in-cell decision |
| FAV98 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | UNAVAILABLE: no resolved in-cell decision |

| C5 model against the market price | Decisions | Clusters | Brier model | Brier market | Difference (negative favours model) | 95% interval | Holm p | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| C5-HIER-1H | 1148 | 152 | 0.17326 | 0.17035 | 0.00291 | -0.00102 to 0.00678 | 0.436 | TESTED (cluster-robust normal and bootstrap) |
| C5-LOGISTIC-1H | 1148 | 152 | 0.17348 | 0.17035 | 0.00314 | -0.00084 to 0.00704 | 0.436 | TESTED (cluster-robust normal and bootstrap) |

## Resources used

| Measure | Value |
|---|---:|
| Downloaded in this campaign | 1.77 GB (session cap 2 GB) |
| Downloaded cumulatively | 5.29 GB of 50 GB |
| Local data directory | 2.95 GB of 10 GB |
| Provider requests left at last observation | 284 of 400 (reset header 2026-12-08) |
| Money spent | $0 |

## Limits

* One UTC day. No weekly, monthly or annual statement is possible.
* Top of book only; depth beyond the best level is never assumed. Fees are an assumed schedule.
* Slug families are a proxy for events; markets of one game or one city can be strongly dependent across families.
* End dates were retrieved after the event.
* Most categories here (sports, crypto, weather, pop-culture) were rare or absent in the experiment 1 pilot; the models were frozen before and not refitted.
* A strategy that passes the screen is only a candidate for a fresh evaluation on new data. Nothing here is confirmation.
