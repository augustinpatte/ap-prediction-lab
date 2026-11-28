# V3 methodology (2026-11-27)

Numbers live in `reports/v3/` and `experiments/results/`; this file describes the design.

**Evidence chain.** signal -> information availability -> price evaluation -> simulated entry -> management -> exit or
settlement -> net P&L -> independent validation. Every simulated position is a row of the operation journal (local, not
committed) carrying the rule that authorised it.

**Entry model.** EM1: `logit(p_hat) = a_h + b_h logit(p) + c_category` per horizon, ridge toward the market price, uncertainty
by the delta method. A limit order: the side and the ceiling `p_hat - k*se - fee(ceiling)` are fixed at decision time from the
price at t; the order fills only if the first accessible ask after latency is at or below the ceiling. Otherwise the
opportunity is rejected (never filled at an older price). The engine refuses every opportunity with no positive value.

**Data.** V2 development+validation (training and walk-forward). A2: 1,260 fresh events from 2025-07 to 2025-12, opened once
per frozen configuration through `v3/a2_gate.py`. D: 5,760 live book snapshots (REST polling). B2: maker+taker reconciliation
sample and 40 recent wallet histories.

**Leakage control.** Training rows are allowed only when `closed_ts + embargo < decision block start` (weekly blocks, 0/2/7 day
embargoes). `closed_ts` is the latest metadata (disclosed).

**Costs.** Taker fee `rate*p*(1-p)`. Half-spread: median of live books by folded price band (amendment V3-A2); sensitivities
none, doubled, an optimistic flat 1 cent, and fees 0/1/2x.

**Management.** Identical selected positions under M01 to M08 (M06 and M09 need data that does not exist for the entry
universe). Exits fill at the first path value strictly after trigger plus latency.

**Portfolio.** 1% of initial capital per position, cash-limited, no leverage, minimum order 5 shares; equity is marked to
market on the assumed bid and compared with the settled-only definition.

**Honest limits.** All historical economics are L2. The answer rule makes YES impossible without L3/L4 evidence. Three code
defects were found after A2 results were read (V3-A3, A4, A5); each led to a new freeze and a disclosed re-read; entry
economics were identical to numerical precision across accesses.
