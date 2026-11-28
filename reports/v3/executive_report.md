# AP Prediction Lab V3: quantitative entry, execution and position management

Private research. Historical analysis and paper simulation only. No order was placed, previewed or authenticated. The operational path contains no LLM. A negative answer is a valid result.

## Did any model demonstrate positive net financial performance under independent evaluation?

# **INCONCLUSIVE**

not net-positive with a lower bound above zero, and underpowered to rule out a cost-sized edge.

- Independent test: dataset A2, 166 events with accepted positions, evidence level **L2_trade_price_sensitivity**.
- Net return per dollar staked, base costs: 1.5% [-2.0%, 4.6%]; adverse costs (spread and fees doubled): 1.2% [-7.1%, 5.8%].
- Power to detect an edge equal to the average execution cost (2.3% per dollar): 28.6%.

- Evidence classes are never merged: (1) predictive signal study, (2) trade-price economic sensitivity (this report's economics), (3) recorded-order-book simulation (none for any historical period), (4) prospective paper simulation (none). The protected V2 final period stays sealed.

## Candidate summary (one frozen candidate: EM1 limit-order entry model)

| Metric | Development (V2 Jan-Jun, purged walk-forward) | Validation (V2 Jul-Sep, purged walk-forward) | A2 independent test (2025 H2 events) | Protected final / prospective |
|---|---|---|---|---|
| Mathematical entry rule | EM1 limit order (see candidate_models.json) | same, frozen | same, frozen | same, frozen |
| Acceptable entry-price calculation | ceiling = p_hat - k*se - fee, k=1 | same | same | same |
| Independent events (settled, accepted) | 80 | 136 | 166 | sealed: not opened |
| Observed opportunities | 16,780 | 9,914 | 12,005 | sealed |
| Eligible opportunities | 8,743 | 5,397 | 7,489 | sealed |
| Simulated executed positions (L2: fill assumed) | 123 | 250 | 331 | sealed |
| Win rate | 72.4% | 91.6% | 94.3% | sealed |
| Gross P&L per share (before spread and fee) | +4.4c | +2.5c | +3.5c | sealed |
| Total costs per share (spread + fee), subtracted | 6.4c | 2.7c | 2.2c | sealed |
| Net P&L per share | -2.0c | -0.3c | +1.3c | sealed |
| Net return per dollar staked [95% CI] | 5.5% [-20.7%, 43.1%] | -2.0% [-7.1%, 2.6%] | 1.5% [-2.0%, 4.6%] | sealed |
| Return on $1,000 initial capital (1% stakes) | -1.4% | -1.6% | 4.8% | sealed |
| Maximum drawdown, mark to market, $1,000 start | $104.53 | $88.47 | $50.79 | sealed |
| P&L with M02 profit exit, $1,000 start (hold in brackets) | $-64.89 (hold $-14.01) | $-25.41 (hold $-15.85) | $+2.53 (hold $+47.89) | sealed |
| Improvement vs hold, M02 per share [95% CI] | -3.0c [-5.0c, -1.3c] | -0.3c [-1.6c, +1.5c] | -1.3c [-1.6c, -1.1c] | sealed |
| Statistical uncertainty | event-cluster bootstrap | event-cluster bootstrap | event-cluster bootstrap | n/a |
| Execution evidence level | L2 trade-price sensitivity | L2 trade-price sensitivity | L2 trade-price sensitivity | sealed (V2 final) / none (prospective) |

Net per share is the plain average over positions; net per dollar is event-weighted (each event counts once), which is why their signs can differ when a few events hold many positions.

**Disclosure:** A2 outcomes were read 4 times, each under a new frozen configuration hash, because three code defects were found after reading results: two in the management and portfolio layer and one weight-alignment defect (amendments V3-A3, V3-A4, V3-A5). The entry rule, model parameters and costs were never changed, and the entry economics are identical across accesses to numerical precision: True. Only the management and portfolio sections changed.


Per-share figures are before position sizing. Return on capital comes from the portfolio simulation (1% of $1,000 per position, cash-limited, minimum order 5 shares). All fills are ASSUMED from trade-derived prices plus a measured half-spread (L2).

### Why it failed or what is missing (distinguishing failure of the hypothesis from failure to obtain evidence)

| Cause | Finding (from result files) |
|---|---|
| No predictive advantage | YES: no predictive advantage shown. Brier difference model minus market on A2 = -0.00004 [-0.00189, +0.00191] (negative would mean the model is better) |
| Insufficient statistical power | power to detect a cost-sized edge with the A2 events = 28.6% (below the 80% target) |
| Excessive acquisition price | 136 of 12,005 A2 opportunities were rejected because the assumed accessible ask was above the ceiling |
| Excessive execution costs | mean spread cost +2.0c and fee +0.2c per share against mean gross +3.5c |
| Insufficient liquidity | NOT MEASURABLE on historical data: depth was never observed. Dataset D shows live depth only. |
| Poor independent replication | see the development, validation and A2 columns above |
| Wallet-history limitations | wallet histories obtained: 40 wallets, median span 36 days; they do not overlap the analysis period |
| Missing execution-quality data | YES: no historical order books. This is a failure to obtain evidence, not a refutation of the hypothesis. |
| Poor risk-adjusted performance | net return per dollar on A2 1.5% [-2.0%, 4.6%] |

## What was corrected from the V2 audit (not new evidence)

- **A, C5 models**: the 28 out-of-sample recalibration models are now eligible. Validation family grows from 304 to 344 tests; q below 0.10 count 16 to 18. Newly significant: C5|1h|hierarchical, C5|1h|logistic. Development family unchanged. The bookkeeping repair uses the same data and is **not** independent validation.
- **C, chronological leakage**: in the V2 design 68% of 30-day validation decisions and 60% of 1-hour decisions had at least one training outcome not yet known; the share of unknown training rows was 4.6% at 30 days and 0.4% at 1 hour. Purged weekly walk-forward with 0, 2 and 7 day embargoes: the 1-hour recalibration gain survives (see statistical_audit.json).
- **B** general candidate lifecycle (predictive, executable economic, management, theoretical identity); **E** event-level inference (score interval and comonotone Monte Carlo test, conservative not exact) and a real interval test replacing the tautological one; **F** mark-to-market and liquidation-value drawdown; **G** serializable models and complete fingerprints; **H** order-level execution simulator with causal tests. See `statistical_audit.json`.

## The five V2 leads, reanalysed (exploratory knowledge, not evidence)

B near 60% and A near 40% are one market seen from two sides. L1 to L3 are all 'first-listed contract priced 30 to 40 percent wins more often than priced'; L4 and L5 are 'heavy favourites win less often than priced'. At most TWO independent patterns (low-priced A wins too often; favourites win slightly too rarely), each seen at several horizons of the SAME events.

| Lead | V2 events | Pooled gap (outcome frequency minus price) | p | Yes/No-labelled only (not an ordering artifact) | Excluding sports | Fresh A2 events |
|---|---|---|---|---|---|---|
| L1_sideB_60_30d | 76 | +18.6c | 0.00375 | +18.1c | +12.0c | +32.6c (n=22, p=0.005) |
| L2_sideB_70_24h | 274 | +12.4c | 0.00025 | +12.1c | +13.3c | +0.9c (n=174, p=0.83) |
| L3_sideB_70_6h | 234 | +12.0c | 0.001 | +11.8c | +6.2c | +4.3c (n=177, p=0.272) |
| L4_sideA_90_72h | 70 | +3.7c | 0.395 | +3.7c | +3.5c | +2.3c (n=40, p=0.722) |
| L5_sideA_98_72h | 64 | +1.9c | 0.458 | +1.9c | +1.9c | +2.0c (n=25, p=0.763) |

On fresh A2 events 1 of 5 leads reach a nominal p below 0.05 (L1_sideB_60_30d: p=0.005, 22 events); with a Bonferroni factor of 5 the adjusted p is 0.025. The two leads with the most events do not replicate. A calibration gap is not an edge: entering these contracts costs the spread shown below.


Mirror cells are the same observations seen from the other side and give identical estimates with opposite signs: they count once.

## The ten hypotheses

| Hypothesis | Status | A2 events in region |
|---|---|---|
| H01 | NOT_DISTINGUISHABLE_FROM_ZERO | 20 |
| H02 | NOT_DISTINGUISHABLE_FROM_ZERO | 155 |
| H03 | ACCOUNTING_PERSISTENCE_ONLY_UNDERPOWERED_FOR_SKILL |  |
| H04 | UNDERPOWERED_EXPLORATORY_CARRIED_FROM_V2 |  |
| H05 | UNDERPOWERED_EXPLORATORY_CARRIED_FROM_V2 |  |
| H06 | UNDERPOWERED_EXPLORATORY_CARRIED_FROM_V2 |  |
| H07 | UNDERPOWERED_EXPLORATORY_CARRIED_FROM_V2 |  |
| H08 | UNDERPOWERED_EXPLORATORY_CARRIED_FROM_V2 |  |
| H09 | UNDERPOWERED_EXPLORATORY_CARRIED_FROM_V2 |  |
| H10 | THEORETICAL_PLUS_LIVE_SNAPSHOT |  |

## Entry price and execution evidence

Dataset D: 5,760 live book snapshots of 72 open markets. One-sided books 20.3%, unchanged between polls 61.5%. The live service returns bids ascending and asks descending, the opposite of its documentation.

| Folded price band | Snapshots | Median half-spread | p90 half-spread | Median ask depth within 1c (shares) | p10 depth | Share with under 100 shares |
|---|---|---|---|---|---|---|
| 0.00-0.10 | 1229 | +1.15c | +2.25c | 557 | 129 | 9% |
| 0.10-0.25 | 1360 | +4.50c | +18.50c | 111 | 35 | 42% |
| 0.25-0.40 | 960 | +22.50c | +28.95c | 294 | 10 | 43% |
| 0.40-0.50 | 1040 | +25.00c | +49.00c | 96 | 20 | 54% |

## Position management on the selected positions only (identical entries, versus hold)

**A2 independent**

| Policy | Positions | Acted | Exit failed | Hold P&L/share | Policy P&L/share | Improvement vs hold [95% CI] |
|---|---|---|---|---|---|---|
| M02 | 331 | 36% | 1% | +1.28c | +0.05c | -1.3c [-1.6c, -1.1c] |
| M03 | 331 | 36% | 1% | +1.28c | +0.66c | -0.7c [-0.8c, -0.5c] |
| M04 | 331 | 20% | 0% | +1.28c | +0.19c | -1.2c [-1.9c, -0.3c] |
| M05 | 331 | 35% | 0% | +1.28c | -1.21c | -2.8c [-5.2c, -0.6c] |
| M07 | 331 | 19% | 0% | +1.28c | -1.64c | -3.1c [-5.6c, -0.7c] |
| M08 | 331 | 0% | 0% | +1.28c | +1.28c | +0.0c [+0.0c, +0.0c] |

**Validation period (V2)**

| Policy | Positions | Acted | Exit failed | Hold P&L/share | Policy P&L/share | Improvement vs hold [95% CI] |
|---|---|---|---|---|---|---|
| M02 | 250 | 44% | 3% | -0.29c | -0.65c | -0.3c [-1.6c, +1.5c] |
| M03 | 250 | 44% | 3% | -0.29c | -0.47c | -0.1c [-0.8c, +0.8c] |
| M04 | 250 | 32% | 0% | -0.29c | -1.57c | -1.9c [-3.3c, -0.4c] |
| M05 | 250 | 41% | 0% | -0.29c | -3.43c | -3.1c [-6.3c, +0.4c] |
| M07 | 250 | 35% | 0% | -0.29c | -4.60c | -4.3c [-7.9c, -0.5c] |
| M08 | 250 | 0% | 0% | -0.29c | -0.29c | +0.0c [+0.0c, +0.0c] |


## Portfolio accounting (A2, hold to settlement)

| Start | Positions | Refused: below 5 shares | Realized P&L | Return on initial capital | Max drawdown (mark to market) | Max drawdown (settled only) | Mean utilization |
|---|---|---|---|---|---|---|---|
| $100 | 0 | 331 | n/a | n/a | n/a | n/a | n/a |
| $500 | 331 | 0 | $+23.94 | 4.8% | $25.39 | $13.56 | 12.4% |
| $1000 | 331 | 0 | $+47.89 | 4.8% | $50.79 | $27.12 | 12.4% |
| $5000 | 331 | 0 | $+239.43 | 4.8% | $253.94 | $135.62 | 12.4% |

Short historical simulations are never extrapolated into monthly earnings.


## Wallet accounting

- Maker and taker rows reconcile through the transaction hash: 35,071 rows in the all-rows feed against 14,058 taker rows (2.49x); 13,722 of 14,058 transactions balance exactly, 336 do not. Counting both sides doubles volume (2.00x); 19.7% of wallets seen are makers only and invisible to the V2 taker-only dataset. The API has no role field, fill id, log index or block number.
- Coverage: 49,844 wallets in dataset B, 412 with at least 5 events, 53 with at least 20. The budget bought 40 wallet histories of the newest 3,000 rows (median span 36 days, 39 truncated), 11.3 MB decoded per wallet. A nine-month window for all 412 wallets with 5 or more events would need roughly 34.4 GB against about 1.8 GB left.
- Persistence (accounting, not skill): Spearman rho between a wallet's earlier and later closed positions = 0.87 (n=34 wallets, bootstrap CI [0.72, 0.95]). Status: PERSISTENT_IN_SAMPLE_NOT_SKILL_SMALL_SAMPLE. stable accounting returns of heavy wallets are consistent with a fixed strategy (liquidity provision, near-certain contract harvesting, rebates) and say nothing about forecasting skill or about copyability
- Replay versus the API's own realized P&L: median relative difference 42%, share within 10%: 21%. No exact wallet ROI is reported anywhere: capital, transfers and starting inventory are unknown.

## H10 mathematical consistency (theoretical, plus a live snapshot)

V2 found complete-set sums below 1 in last-price data; that is a payoff identity without executable evidence. Live snapshot of 10 negative-risk events (all outcome books read within seconds): 0 baskets cost less than 1 after fees; median sum of best asks 1.072.

## Infrastructure

- Channel A (Polygon): read-only RPC client built and tested; verified on 3 live receipts that the exchange at the documented address emits the 10-field OrderFilled, OrdersMatched and FeeCharged layouts and that the API timestamp equals the block timestamp. Reconciliation at scale is **blocked** until a personal free endpoint is configured (`docs/polygon_rpc_setup.md`).
- Channel B: foreground REST polling collector (owner decision: no WebSocket), with heartbeats, gap detection, dedup, checkpoints, rate and byte limits, clock offset measurement and safe shutdown. Not running: a Mac that is off or asleep collects nothing.
- Polymarket US: no public wallet data, different price semantics and fees; nothing here transfers (docs/v3_international_vs_us.md).

## Limitations that matter most

1. No historical order books exist for any analysed period, so no economic number in this report is execution evidence. 2. Prices are trade-derived (assumed) and the scheduled end is the latest metadata. 3. A2 is an earlier period with a possibly different fee and market structure. 4. Wallet hypotheses are underpowered and wallet windows do not overlap the analysis period. 5. One candidate was frozen; the sealed V2 final period was not opened.
