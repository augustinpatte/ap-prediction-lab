# EM2-MF: executive report

**Evidence: developmental only. NO INDEPENDENT VALIDATION AVAILABLE.** Every dataset used here had already been read by an earlier study. Everything about money is a paper simulation. Quote data © Vike (vike.io).

## The answers

| Question | Answer |
|---|---|
| Does EM2 predict better than the market price? | **No.** Log-loss difference +0.0003 (-0.0018 to +0.0024) against a market log loss of 0.2137. Negative would favour EM2. |
| Does EM2 predict better than EM1? | **Not demonstrated.** -0.0008 (-0.0024 to +0.0009), Holm p = 1.00. |
| Is there an economic improvement after costs? | **No.** Development simulation +2.5% per dollar deployed; counting each event equally it is +0.8% (interval -2.7% to +4.1%); with the spreads measured in V3 it is -0.7%. |
| Is the evidence developmental or independent? | Developmental. |
| Which categories deserve further investigation? | pop-culture passed the registered screen (one of 9 tested; see below before getting interested). |
| Does EM2 merit prospective evaluation? | **No.** Registered rule: improves on market: no, L2 base interval above zero: no, L2 double fees positive: yes, L2 adverse spread positive: yes. |

## What was trained, and with what

| Variant | What it uses | Status |
|---|---|---|
| EM2-MF-0 | market price, category, horizon | trained |
| EM2-MF-A | plus price history (momentum, distance from mean, volatility, activity) | trained |
| EM2-MF-AX | plus mutually exclusive group prices | trained, **primary** |
| EM2-MF-NL | same inputs, small boosted trees | trained, predictive only |
| EM2-MF-AF | plus trade flow | tried on 334 rows: UNDERPOWERED |
| Order book tier | spread, depth, imbalance | **not trainable**: no book history with earlier outcomes |
| External data tier | polls, forecasts, releases | **unavailable**: none held, none collected |

So this is **not** the complete EM2 of the brief. It is a price-history model with a small cross-market addition.

Pool: 31,263 non-sports observations; walk-forward predictions on 29,313 of them from 2,327 events (July 2025 to 28 September 2026).

## Prediction against the market

| Model | Rows | Events | Log-loss difference vs market (95% interval) | Brier difference |
|---|---:|---:|---|---:|
| EM2-MF-0 | 29,313 | 2,327 | +0.0007 (-0.0012 to +0.0028) | +0.00003 |
| EM2-MF-A | 29,313 | 2,327 | +0.0004 (-0.0015 to +0.0026) | -0.00015 |
| EM2-MF-AX | 29,313 | 2,327 | +0.0003 (-0.0018 to +0.0024) | -0.00023 |
| EM2-MF-NL | 29,313 | 2,327 | +0.0007 (-0.0014 to +0.0029) | +0.00013 |
| EM1-WF | 14,515 | 2,158 | +0.0025 (-0.0008 to +0.0063) | +0.00043 |
| C5-LOGISTIC | 6,130 | 2,041 | -0.0003 (-0.0023 to +0.0018) | -0.00018 |
| C5-HIER | 6,130 | 2,041 | +0.0006 (-0.0019 to +0.0033) | +0.00006 |
| CAL60-30D | 44 | 30 | +0.1503 (-0.0422 to +0.3484) | +0.04814 |
| CAL70-24H | 286 | 262 | -0.0004 (-0.0132 to +0.0130) | -0.00055 |
| CAL70-6H | 212 | 195 | +0.0117 (-0.0100 to +0.0359) | +0.00428 |
| EM1-FROZEN (leaky, reference only) | 14,529 | 2,158 | -0.0014 (-0.0042 to +0.0016) | -0.00038 |

Rows differ because C5 exists only at 1 hour, CAL only inside its price cell, and EM1 only inside its valid price range. Each line is compared with the market on its own rows.

Corrections are tiny: the median EM2 correction in the last block is 0.7 cents, with an estimation error of about 0.4 cents. The engine needs more than the spread to act.

**One instability you should know about.** The first weekly block had little history and EM2 lost heavily there (difference +0.071 on 338 rows: it sharpened prices and several longshots then won). Without that block the difference would be -0.0008 (-0.0026 to +0.0010), still not distinguishable from zero. This was looked at after the fact and does not replace the registered number.

## Which information added anything

| Removed from the full model | Cost in log loss (positive: it was helping) | BH q |
|---|---|---:|
| every feature (plain recalibration only) | +0.00048 (+0.00012 to +0.00086) | 0.04 |
| cross-market prices | +0.00018 (+0.00001 to +0.00036) | 0.08 |
| distance from mean and range | +0.00018 (-0.00001 to +0.00040) | 0.09 |
| momentum | +0.00043 (+0.00009 to +0.00076) | 0.04 |
| volatility and activity | +0.00013 (-0.00019 to +0.00047) | 0.46 |

Features against plain recalibration (H4): -0.00048 (-0.00086 to -0.00012), Holm p = 0.057. Momentum carries a real but very small amount of information: about 0.2% of the market's log loss. It is not enough to beat the market overall.

## By category

| Domain | Events | EM2-MF-AX vs market (log loss) | BH q | Passes screen | Simulated net per dollar, 1c half-spread | Same, V3 measured spreads |
|---|---:|---|---:|---|---:|---:|
| crypto_long | 45 | +0.0115 (-0.0078 to +0.0470) | 0.76 | no | N/A (0 positions) | N/A (0) |
| crypto_short | 719 | +0.0006 (-0.0018 to +0.0036) | 0.76 | no | -5.0% (220 positions) | -6.9% (85) |
| economy | 144 | -0.0058 (-0.0134 to +0.0028) | 0.52 | no | +6.7% (381 positions) | +2.1% (161) |
| finance | 202 | +0.0051 (-0.0048 to +0.0187) | 0.76 | no | +10.5% (125 positions) | +0.8% (26) |
| geopolitics | 44 | -0.0028 (-0.0132 to +0.0092) | 0.76 | no | -0.5% (142 positions) | -2.1% (53) |
| politics | 540 | +0.0008 (-0.0026 to +0.0046) | 0.76 | no | -3.0% (573 positions) | -4.9% (170) |
| pop-culture | 165 | -0.0080 (-0.0140 to -0.0018) | 0.09 | yes | +10.9% (314 positions) | +3.1% (134) |
| tech | 126 | +0.0001 (-0.0120 to +0.0173) | 0.99 | no | +16.8% (57 positions) | -0.9% (12) |
| weather | 342 | +0.0025 (-0.0004 to +0.0056) | 0.45 | no | +0.2% (301 positions) | +3.4% (71) |

**Pop-culture, read carefully.** Plain recalibration without any new feature gets -0.0071 of the -0.0080 improvement, so the new features are not the reason. It is one pass in 9 tries at a lenient threshold (q < 0.10), on data already seen, priced from trade history. It is a lead to test on new data, not an edge.

## Money: development simulation (no order book)

One share per accepted market and horizon, held to settlement, entry 10 minutes after the decision. It cannot show that any order would have filled.

| Model | Positions | Events | Win rate | Break-even | Net per dollar | 2c half-spread | Double fees | V3 measured spreads |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| EM2-MF-AX | 2,113 | 778 | 84.0% | 82.0% | +2.5% | +3.7% | +2.3% | -0.7% |
| EM2-MF-A | 2,158 | 804 | 84.2% | 82.0% | +2.6% | +1.9% | +2.0% | -0.5% |
| EM2-MF-0 | 2,192 | 858 | 84.4% | 83.2% | +1.5% | +1.6% | +0.6% | -1.2% |
| EM1-WF | 1,387 | 683 | 87.1% | 85.4% | +1.9% | -3.0% | +1.3% | -2.2% |

EM2-MF-AX by period: P1 -3.0%, P2 +3.2%, P3 +7.2%. Without the five best events: +1.5%. The "V3 measured spreads" stress test was added after seeing the base result; it only makes costs worse.

A wider assumed spread also makes the model buy fewer, more selective positions, so the columns do not fall steadily. A result that changes sign with the cost assumption is not an edge.

### Are heavy favourites better? (no model, 1 cent half-spread)

| Favourite price | Positions | Events | Win rate | Break-even | Net per dollar, event-weighted (95%) | Return per unit of risk |
|---|---:|---:|---:|---:|---|---:|
| 0.55 to 0.75 | 2,046 | 869 | 67.2% | 66.2% | +1.2% (-3.0% to +5.3%) | +0.016 |
| 0.75 to 0.90 | 1,941 | 921 | 84.9% | 84.0% | +0.2% (-2.7% to +2.9%) | +0.005 |
| 0.90 to 0.95 | 1,234 | 775 | 93.8% | 94.0% | -0.5% (-2.3% to +1.3%) | -0.018 |
| 0.95 to 0.98 | 1,646 | 912 | 97.9% | 97.6% | +0.0% (-1.0% to +0.9%) | +0.002 |
| 0.98 to 1.00 | 11,198 | 1794 | 99.8% | 99.8% | -0.1% (-0.3% to +0.1%) | -0.011 |

Winning more often is not the same as earning: compare the win rate with the break-even on each line.

## Money: replay on recorded quotes, 16 November, no sports

1,277 markets, 1,544 usable decisions, one day, already used before. Separate $1,000 accounts per strategy.

| Strategy | Signals | Bought | Settled | Net settled | Pending | Net range once pending settle | TARGET50 net settled |
|---|---:|---:|---:|---:|---:|---|---:|
| B1-FAV-BENCH | 2 | 0 | 0 | N/A | 0 | $0.00 to $0.00 | N/A |
| C5-HIER-1H | 0 | 0 | 0 | N/A | 0 | $0.00 to $0.00 | N/A |
| C5-LOGISTIC-1H | 8 | 1 | 1 | $1.29 | 0 | $1.29 to $1.29 | $1.29 |
| CAL60-30D | 0 | 0 | 0 | N/A | 0 | $0.00 to $0.00 | N/A |
| CAL70-24H | 11 | 4 | 4 | $5.57 | 0 | $5.57 to $5.57 | $28.84 |
| CAL70-6H | 8 | 3 | 3 | -$4.69 | 0 | -$4.69 to -$4.69 | -$0.19 |
| EM1 | 73 | 34 | 34 | $23.54 | 0 | $23.54 to $23.54 | $64.30 |
| EM2-MF-0 | 111 | 44 | 35 | $27.54 | 9 | -$62.69 to $49.56 | $33.41 |
| EM2-MF-A | 27 | 12 | 9 | $12.92 | 3 | -$17.16 to $18.89 | $18.97 |
| EM2-MF-AX | 26 | 12 | 9 | $12.92 | 3 | -$17.16 to $18.89 | $18.97 |
| B2 cash | 0 | 0 | 0 | $0.00 | 0 | $0.00 | $0.00 |

**This table proves nothing either way.** The positions are few, one day, and some are unsettled (no new lookup was made). EM2 also ran half blind: the archive holds one day, so every feature needing 24 hours or more was missing (mom_24h available on 0% of decisions, mom_1h on 54%).

## Why EM1 rejected all 35 primary-domain opportunities

* Median correction EM1 proposed: 2.0 cents. Median half-spread: 10.5 cents. Median estimation error: 3.4 cents. Median fee: 0.19 cents.
* First thing that killed each case: correction smaller than distance to ask: 27, fee absorbs edge: 1, uncertainty margin absorbs edge: 7.
* Only 4 of 35 books were tight enough (1 cent half-spread) for the engine to fill anything. 6 had a spread above 50 cents, where the midpoint is not a real price.
* The 12 not evaluated had a price outside 0.02 to 0.98.
* So the main cause is thin books and a correction far smaller than the cost of crossing them, not the uncertainty margin. This is a diagnosis; no threshold was changed.
* Case-by-case values are in `data/em2/em1_rejection_rows.json`, kept on your machine because they contain provider quotes.

## Order book: two probes in place of a model

* Microprice instead of midpoint as a forecast of the outcome: log-loss difference +0.0138 (-0.0079 to +0.0395). No better.
* Book imbalance does predict the midpoint 10 minutes later (slope 0.0009, interval above zero), but the typical predicted move is 0.04 cents against a median half-spread of 1.00 cents. It describes the book; it does not pay for crossing it.

## Limits

* No independent data. The sealed holdout stays sealed: using it on a model with no demonstrated improvement would waste it.
* Training prices are a trade-derived history line; replay prices are quote midpoints. They are not the same measurement.
* Close time stands in for the moment the outcome was known; end dates are the latest values, not what a trader saw. With a 7-day embargo EM2-MF-AX against the market is -0.0009 (-0.0027 to +0.0010): still not distinguishable from zero.
* No order book, external data or participant data in any trained model.
* Events can share a real-world cause. A coarser category-by-week resampling is reported and does not change the conclusion.

## What I recommend

1. Do not collect prospectively for EM2 and do not tune it further on these datasets. More price-history features are unlikely to change a result this close to zero.
2. If there is a next step, it should bring information the price does not already contain, in one domain with a measurable outcome. Archived weather forecasts are the obvious candidate. Nothing here shows it would work. It is new data, so it needs your approval and its own registration.
3. Pop-culture recalibration can be registered as a narrow follow-up, only if new data for it appears.

## Departures from the brief

* No new data, request or download of any kind, as instructed.
* Consumed dataset A2 was re-used as development data through a new, ledgered function that cannot reopen it as a test.
* The engine gained one optional input (price history) so EM2 can run inside it. The frozen EM1 journal of experiment 2 was checked to reproduce exactly after the change.
* The dashboard is a separate local file rather than a tab of the experiment dashboard.
