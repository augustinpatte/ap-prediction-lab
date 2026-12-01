# Strategy selection rationale

The set is bounded before any outcome: EM1 (primary), three calibration leads, two favourite leads, two C5 models, one benchmark, and two controls.

## Included

* **B1-FAV-BENCH** (CONTROL): benchmark (no statistical correction); not an established positive-EV strategy. Benchmark with no correction; not an established positive-EV strategy.
* **C5-HIER-1H** (C5): recalibration model with a new economic acquisition rule. Original V2 parameters; the uncertainty margin and acquisition rule are new; one horizon only.
* **C5-LOGISTIC-1H** (C5): recalibration model with a new economic acquisition rule. Original V2 parameters; the uncertainty margin and acquisition rule are new; one horizon only.
* **CAL60-30D** (CAL): exploratory economic rule derived from a calibration lead. New exploratory acquisition rule on a calibration lead (V2 pooled gap +18.6c, nominal p 0.00375; fresh A2 gap +32.6c over 22 events, nominal p 0.005). The 30d horizon needs markets ending about a month after 2026-11-16.
* **CAL70-24H** (CAL): exploratory economic rule derived from a calibration lead. New exploratory acquisition rule on a calibration lead (V2 pooled gap +12.4c, nominal p 0.00025; fresh A2 gap +0.9c over 174 events, nominal p 0.83).
* **CAL70-6H** (CAL): exploratory economic rule derived from a calibration lead. New exploratory acquisition rule on a calibration lead (V2 pooled gap +12.0c, nominal p 0.001; fresh A2 gap +4.3c over 177 events, nominal p 0.272).
* **EM1** (EM1): primary candidate (frozen V3 model, recorded-midpoint reference R1). R1 midpoint input is not the original trade-derived input; trained on Gamma categories, archive categories assumed equivalent; assumed fees.
* **FAV90** (FAV): exploratory economic rule derived from a calibration lead. New exploratory acquisition rule on a calibration lead (V2 pooled gap +3.7c, nominal p 0.395; fresh A2 gap +2.3c over 40 events, nominal p 0.722). Its conservative ceiling (0.819) lies below the region (0.875), so the calibrated rule is expected to be ineligible.
* **FAV98** (FAV): exploratory economic rule derived from a calibration lead. New exploratory acquisition rule on a calibration lead (V2 pooled gap +1.9c, nominal p 0.458; fresh A2 gap +2.0c over 25 events, nominal p 0.763). Its conservative ceiling (0.914) lies below the region (0.975), so the calibrated rule is expected to be ineligible.

## Rule classification

* **B0**: predictive control: market-implied probability (Brier reference). Never trades.
* **B1-FAV-BENCH**: benchmark: buy the favoured outcome in the original favourite regions without correction. Not a positive-EV strategy.
* **B2**: no-trade cash benchmark: return exactly zero.
* **C5-LOGISTIC-1H / C5-HIER-1H**: original V2 C5 recalibration models (parameters preserved and verified by refit); the uncertainty margin and acquisition rule are NEW.
* **CAL60-30D / CAL70-24H / CAL70-6H**: calibration-gap hypotheses (V2 C1 cells, orientation recovered: a positive gap benefits acquiring the NAMED side). The acquisition rule is NEW and EXPLORATORY: ceiling = frozen training-pool frequency - k*se - fee with k=2. Two things are tested apart: (i) PREDICTIVE REPLICATION of the gap on resolved in-cell decisions, (ii) the economic result of the rule.
* **EM1**: previously frozen economic rule
* **FAV90 / FAV98**: V2 C1-P1 primary cell and the 98 percent lead. Same construction as CAL. A calibrated rule exists only if its conservative ceiling reaches the quoted price; it may well never be eligible, and that is a valid finding.

## Excluded or deferred

* **LOW-PRICE**: No original positive low-price hypothesis exists. V1 S13 favourite-longshot calibration: 7 FAILED, 1 INCONCLUSIVE. V2 longshot cells (C2, C4) have negative or interval-straddling gaps, so buying cheap contracts lost on the studied data. The recollection of "promising small bets" most plausibly comes from the V3 report sentence that the first-listed contract priced 30 to 40 percent "wins more often than priced", which is the reversed statement (V3.1 annotations): that cell wins LESS often. Registering a longshot rule would require inventing a hypothesis.
* **MIRROR-CELLS**: The first-listed contract priced 25 to 45 percent (mirror of L1 to L3) is the same observations as the CAL leads seen from the other side; counted once.
* **C5-ISOTONIC-REGIME**: Not among the V3 corrected-family discoveries (q below 0.10 only for C5 1h logistic and hierarchical).
* **WALLET-STRATEGIES**: Deferred by the owner: participant reconciliation and wallet histories are incomplete; in-sample persistence is accounting, not skill.
* **ARBITRAGE-BASKETS**: Needs synchronized complete baskets; the archive provides top of book per token without cross-leg synchronization or basket depth.
* **V1-V2-REJECTED-VARIANTS**: Hundreds of rejected variants are not reopened.

## Lead orientation (recovered, not assumed)

| Lead | Horizon | Named side | Bin | Gap (training pool) | Mirror gap | Economic direction |
|---|---|---|---|---:|---:|---|
| L1_sideB_60_30d | 30d | B | [0.55, 0.65) | +18.4c | -16.9c | BUY the named contract |
| L2_sideB_70_24h | 24h | B | [0.65, 0.75) | +12.6c | -12.6c | BUY the named contract |
| L3_sideB_70_6h | 6h | B | [0.65, 0.75) | +13.0c | -12.6c | BUY the named contract |
| L4_sideA_90_72h | 72h | A | [0.875, 0.925) | +3.3c | -2.1c | BUY the named contract |
| L5_sideA_98_72h | 72h | A | [0.975, 0.985) | +1.9c | -1.9c | BUY the named contract |

Source lines, original results, A2 aggregates and costs are in `historical_lead_reconstruction.json`.
