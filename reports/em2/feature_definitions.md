# EM2-MF feature definitions (version em2f-1)

Generated from `src/appl/em2/features.py`. `p` is the probability of the first listed outcome. `t` is the decision time.

## Rules that apply to every feature

* Only points stamped at or before `t` are read (trades: at least 60 s before `t`).
* Grids and maximum ages: five-minute 900 s, hourly 7200 s, daily 129600 s.
* A window statistic needs 80% of its expected points. Two points more than 1.5 steps apart are never differenced.
* Missing stays missing: nothing is interpolated and a missing value adds nothing to the market price.
* The difference between a short and a long trend is a linear combination of the momentum terms, so a linear model already covers it; it is not a separate column.

## A. Price dynamics, swap-antisymmetric

| Feature | Definition |
|---|---|
| `mom_5m` | logit(p at t) minus logit(p at t - 5m), both from one grid no coarser than 5m; missing if the two points are the same or too close |
| `mom_15m` | logit(p at t) minus logit(p at t - 15m), both from one grid no coarser than 15m; missing if the two points are the same or too close |
| `mom_1h` | logit(p at t) minus logit(p at t - 1h), both from one grid no coarser than 1h; missing if the two points are the same or too close |
| `mom_6h` | logit(p at t) minus logit(p at t - 6h), both from one grid no coarser than 6h; missing if the two points are the same or too close |
| `mom_24h` | logit(p at t) minus logit(p at t - 24h), both from one grid no coarser than 24h; missing if the two points are the same or too close |
| `mom_72h` | logit(p at t) minus logit(p at t - 72h), both from one grid no coarser than 72h; missing if the two points are the same or too close |
| `mom_7d` | logit(p at t) minus logit(p at t - 7d), both from one grid no coarser than 7d; missing if the two points are the same or too close |
| `accel_1h` | mom_1h at t minus mom_1h at t - 1h |
| `accel_6h` | mom_6h at t minus mom_6h at t - 6h |
| `dev_mean_24h` | logit(last p) minus logit(mean p over 24h) |
| `dev_mean_7d` | logit(last p) minus logit(mean p over 7d) |
| `vamom_24h` | mom_24h divided by (24h volatility times sqrt(24), floor 0.05), clipped to 5 |
| `range_pos_7d` | (x - logit(7d max)) + (x - logit(7d min)), x = logit(last p): positive near the top of the range, negative near the bottom |
| `persist_24h` | mean sign of the non-zero price steps in 24h |

## A. Price dynamics, swap-symmetric (enter times logit price)

| Feature | Definition |
|---|---|
| `vol_24h` | log(1 + standard deviation of logit steps per square-root hour over 24h) |
| `jumps_24h` | log(1 + number of steps of at least 0.25 in logit over 24h) |
| `quiet_hours` | log(1 + hours since the last step of at least 0.02 in probability, 7d window, cap 168) |
| `activity_24h` | share of 24h grid steps with a price change |
| `no_24h_window` | 1 when no grid covers 80% of the last 24h |

## D. Cross-market

| Feature | Definition |
|---|---|
| `group_logadj` | logit(own price / sum of the group prices) minus logit(own price), one synchronous daily sample, complete neg-risk events only |
| `sibling_move_1d` | total one-day price change of the other members of the group, in probability points |

## C. Order flow, antisymmetric

| Feature | Definition |
|---|---|
| `ofi_1h` | signed taker notional over total, last hour |
| `ofi_24h` | signed taker notional over total, last 24h |

## C. Order flow, symmetric

| Feature | Definition |
|---|---|
| `log_trades_24h` | log(1 + trades in 24h) |
| `volume_accel` | log((24 x last-hour notional + 1) / (24h notional + 1)) |
| `large_share_24h` | share of 24h notional in trades above the 95th percentile of earlier trades (needs 20 earlier trades) |
| `size_hhi_24h` | sum of squared trade shares of 24h notional |
| `log_hours_since_trade` | log(1 + hours since the last trade) |
| `unusual_activity` | log((trades in 24h + 1) / (average daily trades so far + 1)) |

## Not available

* **B. Order book** (spread, imbalance, depth, microprice, replenishment, cancellations): no recorded book history with outcomes known before a decision. Two probes in `economic_results.json`.
* **E. External data**: none held, none collected. No interface is presented as if it were working.
* **Participant-level features**: excluded, the wallet accounting is not reliable.
* **Nested deadlines and thresholds, same-title markets**: resolution rules are not verified, so no logical relation is assumed.
