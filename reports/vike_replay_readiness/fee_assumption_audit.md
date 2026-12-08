# Fee assumptions of the replay (Protocol V2 included)

**Economic results are conditional on assumed fees.** Documentation read 2026-12-08.

| Category | Assumed in the frozen rule | Documented now | Recorded in config/execution.yaml on 2026-11-26 |
|---|---:|---:|---:|
| weather | 0.01 | 0.01 | 0.05 |
| pop-culture | 0.01 | 0.01 | 0.05 |

* Formula: shares * rate * p * (1 - p), taker only; makers pay no fee.
* Category mapping: Culture (the page has no row named pop-culture; the mapping is an assumption).
* An effective date is stated: False. A statement about Protocol V2 fees: False.
* Per market: feesEnabled and feeSchedule (rate, exponent, takerOnly, rebateRate), served by the Gamma API, which this project may not collect from.
* The older record of 0.05 is not explained. If the real rate were that one, the registered 2x stress (0.02) would not cover it, and a positive R_W would not be a demonstrated net return.
* Unchanged: the acquisition rule and its rates. Kept: 0x and 2x fees, one and two ticks worse.

Pages read:

* https://docs.polymarket.com/trading/fees
* https://docs.polymarket.com/market-data/market-details.md
* https://docs.polymarket.com/migrate/polymarket-v2/overview.md
* https://docs.polymarket.com/migrate/polymarket-v2/contract-integrations.md
