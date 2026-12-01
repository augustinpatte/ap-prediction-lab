# Allocation comparison (consumed A2 sample, L2 exploratory)

Assumed prices, assumed fees, unlimited depth, outcomes already consumed, model trained after the evaluation decisions. This is neither
independent nor executable evidence and **S10 is not expected income**.

**P2 drift resolved.** The 1,698-execution, $1,200.06 figure used the live engine's rule (top a position up to the remaining $50 event allowance).
The original A2 reference (1,520 executions, $1,182.06) rejects any position whose full cost would exceed the cap. Both are real configurations
and now have separate ids: **P2R** (original reference, reproduced exactly) and **P2** (partial top-up). P1 now uses "currently open in the
market", as the original did; the result is unchanged.

| Alloc | Policy | Executed | Net P&L | Return | Mean util. | Peak event | Partial fills | Events at cap | Rejected |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| S1 | P0 | 2435 | $1,469.88 | 146.99% | 33.01% | $203.05 | 0 | 175 | 3.26% |
| S1 | P1 | 1122 | $902.59 | 90.26% | 23.77% | $41.02 | 0 | 0 | 55.42% |
| S1 | P2R | 1520 | $1,182.06 | 118.21% | 26.41% | $41.02 | 0 | 0 | 39.61% |
| S1 | P2 | 1698 | $1,200.06 | 120.01% | 28.17% | $50.00 | 178 | 178 | 32.54% |
| S2 | P0 | 2033 | $2,472.14 | 247.21% | 45.66% | $340.43 | 0 | 241 | 19.23% |
| S2 | P1 | 1074 | $1,853.65 | 185.36% | 37.59% | $82.03 | 0 | 163 | 57.33% |
| S2 | P2R | 993 | $1,643.96 | 164.40% | 33.55% | $41.26 | 0 | 0 | 60.55% |
| S2 | P2 | 1245 | $1,737.70 | 173.77% | 35.90% | $50.00 | 274 | 265 | 50.54% |
| S5 | P0 | 1369 | $5,379.34 | 537.93% | 64.50% | $763.55 | 0 | 465 | 45.61% |
| S5 | P1 | 841 | $3,908.54 | 390.85% | 49.84% | $205.08 | 0 | 477 | 66.59% |
| S5 | P2R | 6 | $101.60 | 10.16% | 1.49% | $50.00 | 0 | 6 | 99.76% |
| S5 | P2 | 326 | $-253.55 | -25.36% | 49.27% | $50.00 | 322 | 320 | 87.05% |
| S10 | P0 | 1261 | $11,081.62 | 1108.16% | 71.95% | $1,527.10 | 0 | 440 | 49.90% |
| S10 | P1 | 768 | $8,835.90 | 883.59% | 61.49% | $410.15 | 0 | 438 | 69.49% |
| S10 | P2R | 0 | $0.00 | 0.00% | 0.00% | $0.00 | 0 | 0 | 100.00% |
| S10 | P2 | 326 | $-253.55 | -25.36% | 49.27% | $50.00 | 326 | 320 | 87.05% |

**Why S5 and S10 coincide at -25.36% under P2.** At $50 or $100 per position the first signal in an event takes the whole $50 allowance, so every
later signal in that event is rejected ("events at cap" equals the number of partial fills). The portfolio degenerates into one first-entry bet per
event. Under the original reference rule (P2R) a $50 position plus fees exceeds the cap, so S10 executes nothing and S5 only six. The event cap was
not raised to rescue any arm; a different cap would need its own pre-registration before new outcomes.

**Utilization versus concentration.** P0 at S10 reaches 71.9% mean utilization but a single-event exposure of $1,527; P1 and P2R cap exposure at the
cost of rejecting opportunities. The trade-off is in the table above; it does not identify an optimal setting, and S2/P2 is not declared optimal.

**Cash-aware policy PC** is now in the portfolio execution path (`Engine._attempt_locked`): it keeps the P2R event cap, ranks by uncertainty-adjusted
edge `ev_at(p - se, ask, rate)`, reserves cash for better-ranked acquisitions that are already decided and scheduled (decision-time information only),
never borrows, never overrides the 5-share minimum, and never loosens admission. Related-event limits are unsupported (no event ids in the source).
It could not be evaluated on the historical journal (no depth, no simultaneous book competition); the pilot arms include it.
