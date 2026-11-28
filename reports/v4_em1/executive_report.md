# INSUFFICIENT EXECUTION-QUALITY DATA

The 4.43% EM1 lead has **not been validated under realistic execution**. No independent decision with recorded depth was eligible in the data obtained. This is a lack of evidence, not a demonstrated failure of the model.

The preserved journal permits a new retrospective reconstruction of the original low-cost assumption. On an illustrative $1,000 portfolio it produces **$1,469.88 simulated net profit**, ending at $2,469.88 between 2024-12-07T12:10:02+00:00 and 2026-02-23T12:39:08+00:00. This is **L2, assumed execution, chronologically reversed and exploratory**. It is not a result from observed executable orders and is not a forecast. Seven selected positions with unknown outcomes are excluded, which introduces outcome-selection bias. No depth, actual settlement timestamps, executable marks or complete correlated-event groups were recorded.

## What produced 4.43%?

The reconstructed rule exactly reproduces 2,524 assumed entries, 2,517 with outcomes, 599 event IDs and 4.43% event-weighted net return per dollar. The reported nominal interval was [0.34%, 8.48%], p=0.0334; it is not adjusted for choosing a favorable sensitivity scenario. Removing the five most profitable events gives 3.88%, with nominal interval [-0.14%, 8.17%]. Top five account for 30.80% of unscaled per-share profit.

The decisions span 2024-12-07T12:00:00+00:00 to 2025-12-28T23:00:00+00:00; the model was trained on later outcomes available through 2026-10-01. All 2,517 settled selections bought side B. They represent 1122 markets, 1395 repeated market signals, and 1309 sports positions. Median assumed entry was $0.745 per share and median holding period 2.37 days. 1153 of the settled positions had their assumed price arrive more than five minutes after the 600-second latency. The original journal has no recorded bid, ask or depth. In a post hoc timing split, entries no more than 300 seconds late had 3.68% event-weighted return (nominal bootstrap interval [-0.73%, 8.03%]); later entries had 5.35% (interval [-0.50%, 11.24%]). Event IDs can occur in both groups. Neither has observed executions. Fees were the original category assumptions, not independently verified historical schedules.

## Retrospective assumed-execution portfolios

| Metric | $100 | $500 | $1,000 | $5,000 | $10,000 |
|---|---:|---:|---:|---:|---:|
| Initial capital | $100.00 | $500.00 | $1,000.00 | $5,000.00 | $10,000.00 |
| Evaluation period UTC | 2024-12-07T12:10:02+00:00 to 2025-11-14T19:48:52+00:00 | 2024-12-07T12:10:02+00:00 to 2026-02-23T12:39:08+00:00 | 2024-12-07T12:10:02+00:00 to 2026-02-23T12:39:08+00:00 | 2024-12-07T12:10:02+00:00 to 2026-02-23T12:39:08+00:00 | 2024-12-07T12:10:02+00:00 to 2026-02-23T12:39:08+00:00 |
| Total historical opportunities observed | 12,005 | 12,005 | 12,005 | 12,005 | 12,005 |
| Assumed economically eligible decisions | 2,992 | 2,992 | 2,992 | 2,992 | 2,992 |
| Assumed low-cost selections | 2,524, including 7 unresolved | 2,524, including 7 unresolved | 2,524, including 7 unresolved | 2,524, including 7 unresolved | 2,524, including 7 unresolved |
| Simulated executions | 6 | 2435 | 2435 | 2435 | 2435 |
| Win rate | 33.33% | 77.45% | 77.45% | 77.45% | 77.45% |
| Gross profit before assumed costs | $6.33 | $1,035.56 | $2,071.12 | $10,355.59 | $20,711.17 |
| Assumed spread plus fees | $0.69 | $300.62 | $601.24 | $3,006.20 | $6,012.40 |
| Net profit | $5.64 | $734.94 | $1,469.88 | $7,349.38 | $14,698.77 |
| Final portfolio value | $105.64 | $1,234.94 | $2,469.88 | $12,349.38 | $24,698.77 |
| Return on initial capital | 5.64% | 146.99% | 146.99% | 146.99% | 146.99% |
| Return on cumulative deployed capital | 91.71% | 5.98% | 5.98% | 5.98% | 5.98% |
| Average daily return | 0.02% | 0.21% | 0.21% | 0.21% | 0.21% |
| Average weekly return | 0.11% | 1.48% | 1.48% | 1.48% | 1.48% |
| Average monthly return | 0.47% | 6.73% | 6.73% | 6.73% | 6.73% |
| Settlement-only drawdown, not market risk | 2.97% | 16.72% | 16.72% | 16.72% | 16.72% |
| Median holding days | 0.15 | 2.25 | 2.25 | 2.25 | 2.25 |
| Average capital utilization | 0.32% | 33.01% | 33.01% | 33.01% | 33.01% |
| Independent event IDs represented | 6 | 591 | 591 | 591 | 591 |
| Evidence level | L2 retrospective, assumed fills | L2 retrospective, assumed fills | L2 retrospective, assumed fills | L2 retrospective, assumed fills | L2 retrospective, assumed fills |

These simulations use 1% of initial capital as pre-fee stake, a five-share minimum, no leverage, cash-limited entries and hold to recorded close as a settlement proxy. $100 executes only six positions because of the minimum size. Open positions are marked at cost, so the displayed drawdown and period returns are **settlement-only accounting measures** and can materially understate risk. Daily, weekly and monthly arithmetic averages include partial periods; they are not income estimates. Position allocations and fees are computed from the ledger, without reusing committed cash. Recorded available depth and actual liquidation costs are unavailable.

For $1,000, the separately reconstructed single-position-per-market check earns $902.59, with 1122 entries. The repeated-horizon ledger has 181 maximum simultaneous positions, maximum same-event cost exposure $203.05, capital utilization 33.01%, capital-days 202,994.8, deployed capital $24,599.93, and fees $249.93. It rejects 82 settled selections for insufficient cash; seven additional accepted selections lacked outcomes. The mean of the worst 5% of daily cost-basis returns is -2.86%, which is not an estimate of market-risk expected shortfall. The five highest event profits contribute 33.71% of total portfolio profit. Best/worst calendar week: 2025-W46 $175.73 / 2025-W35 $-97.17; best/worst month: 2025-12 $475.01 / 2025-04 $-56.28. Daily cash, committed capital, cost-basis equity and drawdown, plus weekly and monthly P&L, are in the accompanying JSON files.

## Recorded-book evidence and remaining uncertainty

The Vike free sample supplied 642,935 events over one market and both tokens at a transfer of 11,276,686 bytes. Before scheduled end, 5,104 two-sided valid snapshots had a median 0.50-cent half-spread and 81.90% were at most one cent. These snapshots are correlated, from a convenience sample of one five-minute Bitcoin market, and the recorder logged 92 gap starts. The first receipt was 3064 seconds after the earliest relevant one-hour decision. **Zero decisions could be tested.** The original price-history reference convention, decision-time books and accepting-order status were not established for any independent evaluation.

The training-based standard-cost variance proxy implies approximately 7,619 independent events to detect a 3% edge at 80% power; it is not an exact low-cost power guarantee. Temporal and related-event dependence could increase the requirement. A sample transfer cost per usable independent event cannot be estimated from zero usable events. The Vike manifest lists a complete November 27 depth partition at 25.89 GB; downloading that one file would require roughly 24.31 GB beyond the remaining project allowance and provider access. It would not by itself establish the event count needed.

PMXT timed out locally, and its documented R2 host returned a TLS protocol alert; the indexed archive is CC BY 4.0. The Hugging Face derivative ends in August 2026, before the model cutoff, and documents data gaps and crossed-book reconstruction. Vike's sample is personal non-commercial use and its larger archive is API-key gated. Source details and byte accounting are in historical_source_assessment.json and resource_usage.json. No paid access or restriction bypass was used.

## Why the verdict is limited

The historical L1 A2 Brier difference between model and market was -0.00004 with a nominal interval of about [-0.00189, 0.00191], so prediction improvement was not distinguished from noise. That chronologically reversed result does not prove the model has no predictive advantage. The accessible price advantage, actual fees, fill fraction, market acceptance and depth at model decisions remain unmeasured. The sample contains too few independent opportunities for financial inference; neither poor liquidity nor poor utilization has been established as the cause of failure. Capital utilization above is a property of the assumed L2 portfolio, not live execution. Additional adverse-cost, longer-latency and reduced-depth financial sensitivities require matching recorded books and cannot be estimated honestly here.

## Prospective status

The original model states are preserved in frozen_model_manifest.json; the EM1 and pricing source files match their 697ee32 versions byte-for-byte (SHA-256 488138b2e49e6edd6ae273cce199ad088eb5d9299d005c70120c7669504f5e65 and 8a7dd8eb70337133cd62faa12dedaaf66828ed0131d04fbee7b05c5f2e5a2c9b). The V2 and V3 configuration hashes match the frozen source manifest. Category fee rates are sports/crypto/finance/tech/other 5%, politics/economy/weather/pop-culture 1%, geopolitics 0%, applied as rate times p times (1-p) per share. These are hypothetical historical assumptions. A conservative depth-checking primitive and longer foreground collector exist. The 15-minute live capture recorded 1,827 market events from 10 tokens; 34 of 150 non-atomic REST comparisons disagreed. These can reflect changes during REST requests, and without sequence numbers do not verify stream state. The five selected markets were related political markets. This is a diagnostic, not a profitability trial. The currently written fixed 100-market universe cannot reach the illustrative training-variance event-count targets; a larger sampling design must be preregistered before prospective evaluation. The scheduler, original reference-price semantics, full overlap audit, decision journaling, verified first post-latency book, resolution tracking and portfolio integration still need to be connected before an L4 evaluation. The command in prospective_status.json records books only. No real orders were placed. The V2 final holdout remains sealed.

Tests: 350 passed, 5 skipped. Historical portfolio figures are simulations with assumed prices; L3/L4 realized profit and market-risk drawdown are unavailable.
