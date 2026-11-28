# Annotations to the original V3 report (reports/v3/executive_report.md is preserved unchanged)

## 1. The five V2 leads: signs and directions

Gap = observed outcome frequency minus market price of the contract named in the lead. The mirror row is the complementary contract: same observations, opposite sign by construction.

| Lead | Contract named | Level | Gap pooled dev+val | Mirror contract | Mirror level | Mirror gap | Fresh A2 gap | Fresh A2 events |
|---|---|---|---|---|---|---|---|---|
| L1_sideB_60_30d | side B | mean price 0.593 | +18.6c | side A | [0.35, 0.45] | -17.1c | +32.6c | 22 |
| L2_sideB_70_24h | side B | mean price 0.703 | +12.4c | side A | [0.25, 0.35] | -12.5c | +0.9c | 174 |
| L3_sideB_70_6h | side B | mean price 0.705 | +12.0c | side A | [0.25, 0.35] | -12.0c | +4.3c | 177 |
| L4_sideA_90_72h | side A | mean price 0.899 | +3.7c | side B | [0.075, 0.125] | -3.1c | +2.3c | 40 |
| L5_sideA_98_72h | side A | mean price 0.981 | +1.9c | side B | [0.015, 0.025] | -1.9c | +2.0c | 25 |

Correct reading: L1 to L3 (side B priced about 60 to 70 percent) won MORE often than priced; equivalently the first-listed contract priced about 25 to 45 percent won LESS often than priced. L4 and L5 (side A favourites priced about 90 and 98 percent) won slightly MORE often than priced (not significant: p 0.395 and 0.458 in V2). The V3 sentence said the first-listed contract priced 30 to 40 percent 'wins more often than priced' and that favourites 'win less often than priced': both reversed. Nothing here is evidence of profit.

## 2. 'Eligible' wording

A2 'eligible' = 7489 means observations with a fitted model and valid inputs (12005 observed minus 4516 outside the valid input range). Of those, 7017 had no positive expected value at the decision ask and 136 were rejected because the assumed ask exceeded the ceiling. Economically eligible decisions (all entry conditions met): 331. These fills are assumed (L2), not recorded executions.

## 3. A2 is a retrospective, disjoint-period evaluation

The model was trained on 2026 outcomes and applied to 2025 markets. It is not a forward chronological simulation, and A2 is consumed: it cannot be used as an independent test again. Its four ledgered accesses are preserved.

## 4. Power

The primary power figure in the V3 A2 result used the A2 event SD (0.217). The preregistration requires the training SD (0.935). With the training SD a 3 cent edge needs about 7618 events (not 411), and the power at 5 cents with the available events is 12.3% (not 84.3%). The A2-variance figure is retrospective and descriptive only.

## 5. Execution timing of the A2 simulation

203 of 331 accepted A2 fills (61.3%) are filled at an hourly or daily grid value more than 300 s after decision plus latency. They are 'contradicted' under the V3.1 rule. The remaining 128 are 'unverified but consistent' (an L2 grid price is never an executable quote). The V3 headline net result for A2 includes the contradicted fills and must be read with this caveat; it is not recomputed here (no new financial evaluation on consumed or protected data).

## 6. Wallet reconciliation

V3 reported a median signed relative difference of 41.8%. The median absolute relative error on the same wallets is 94.6%; only 5.3% of wallets are within 1 percent or 1 USD. 'Share within 10 percent' in V3 was context, not a pass.

