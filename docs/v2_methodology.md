# V2 methodology (design). Numbers live in `reports/v2_report.md`, never here.

Fixed beforehand in `config/preregistration_v2.yaml` (amendments V2-A1 to V2-A4 are dated and state that no
result had been seen). The owner's belief in an advantage is not an input.

## Four independent engines, four datasets

| Engine | Question | Dataset | Code |
|---|---|---|---|
| 1 Calibration | Do prices differ from outcome frequencies, by price level, horizon, category, time, regime? | A: price history and resolutions, 2,229 research events | `calibration/` |
| 2 Abnormal wallets | Does behaviour that is abnormal for the wallet carry information beyond its mechanical price impact? | B: taker trades with wallet ids | `wallets/abnormal.py`, `wallets/study.py` |
| 3 Consistency | Do prices violate payoff identities, and could that be executed? | A | `consistency/` |
| 4 Position management and safeguards | Do management policies or refusal rules help, on identical entries? | A and B | `management/`, `portfolio/` |
| Models | Does wallet information add value beyond price and calibration? | B | `models_v2/` |

Dataset C (order books) and D (prospective observation) are NOT extended in V2: C has no new data, D needs a
frozen candidate and none exists.

## Rules that protect the result

- **Event cluster** is the unit of inference. Calibration weights are 1 / (eligible markets of the event at that
  horizon); wallet studies use the causal weights of the first pre-registration; all intervals resample whole events.
- **Binary cells** use the union of the bootstrap and Wilson intervals and the larger of the robust and exact
  p-values (amendment V2-A4), so cells with 9 wins out of 9 are not reported as certain.
- **Point in time.** The decision time is the scheduled end minus the horizon. The listing's scheduled end may have
  been edited later (disclosed). The actual close time is only used to check the market was still open.
  A test rewrites the whole future and checks that no feature moves.
- **Outcomes** come through two gateway modules only (`validation/cal_outcomes.py`, `validation/wallet_outcomes.py`),
  enforced by a test. The sealed final period (events ending 2026-10-01 to 2026-11-15) is stored under
  `data/protected/` and is never opened by the research path.
- **Matched controls** for wallet studies come from other event clusters and match on starting probability, category,
  time to end, prior activity, trailing range and trade size. Observed spread and depth cannot be matched (no books).
- **Multiple testing**: Benjamini-Hochberg per split across every registered experiment (global, in
  `v2.finalize`) and per family. The hard cap is 700 experiments.
- **Costs** are a hypothetical sensitivity (half-spread grid and the documented fee formula, multiplier 0, 1, 2).
  Accuracy and economics are always reported in separate columns.

## What each engine can and cannot claim

- Engine 1 can say a calibration difference exists and whether it survives costs under assumed spreads. It cannot say
  a rule is executable: there are no quotes.
- Engine 2 can describe association. It cannot separate informed trading from market making, hedging, inventory
  rebalancing or manipulation, and it sees only taker fills inside a thin sample.
- Engine 3 is theoretical only. Nothing is executable or risk-free without synchronized quotes.
- Engine 4 is simulation. A stop never fills at its trigger price. Drawdown is sequential (a lower bound).

## How to reproduce

```
.venv/bin/python -m appl ingest-priceset            # listing then history (resumable, foreground)
.venv/bin/python -m appl ingest-walletset           # dataset B
.venv/bin/python -m appl build-priceset
.venv/bin/python -m appl run-calibration
.venv/bin/python -m appl run-v2                     # wallets, consistency, management, models, global correction
.venv/bin/python -m appl report-v2
```
