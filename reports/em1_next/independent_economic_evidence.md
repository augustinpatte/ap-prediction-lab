# Independent economic evidence

Date: 2026-11-29

## Result

None was obtained. This is a negative result for the campaign, not a hidden positive.

## Evidence levels

| Level | Meaning | Available in this campaign |
|---|---|---|
| L2 | Assumed prices and assumed execution, reconstructed from historical data | Yes, consumed A2 only; exploratory |
| L3 | Recorded bid and ask depth, simulated fills | Replay capability tested; no suitable independent dataset downloaded |
| L4 | Prospective paper simulation with recorded point-in-time observations | No; access gate closed |

## Why L2 is not confirmation

- The A2 outcomes were already known before this campaign.
- The frozen model's training cutoff is after the A2 decision dates, so the evaluation is
  chronologically reversed.
- Execution is assumed at a one-cent half-spread, not taken from recorded depth.
- Fees are assumed by category, not verified per market.
- The historical reference-price convention is not proven equal to the live midpoint.

## What would change the answer

A new, permitted observation period with:

- recorded depth at the first valid post-latency quote,
- verified market-specific fees,
- verified settlement and token mapping,
- event-cluster inference with known-at-decision weights,
- a frozen registration and a genuinely new evaluation window.

Until then, the correct statement is that EM1 has a historical L2 signal worth testing, not a proven
economic advantage.
