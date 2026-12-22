# Dataset feasibility

Generated from `dataset_feasibility.json`. No outcome was read for this audit.

## Answer

**Predictive research from 1 hour to about 10 days is feasible on trade-price history. Beyond 10 days it is thin, and no economic claim is verifiable at any horizon, because no historical quote exists.**

## Size

* 8,905 non-sport markets, 2,753 events, 1,090 event families (recurring series).
* 2,062,968 live market-hours between 1 hour and 30 days before the scheduled end; 63,837 decision instants drawn from them.

## Events per category and horizon

| Category | 1-3h | 3-9h | 9-27h | 27-81h | 81-243h | 243-720h |
|---|---|---|---|---|---|---|
| crypto | 803 | 803 | 846 | 800 | 736 | 31 |
| economy | 137 | 138 | 146 | 146 | 143 | 120 |
| finance | 183 | 187 | 182 | 186 | 176 | 86 |
| geopolitics | 49 | 49 | 48 | 46 | 42 | 12 |
| politics | 517 | 522 | 530 | 537 | 499 | 233 |
| pop-culture | 133 | 145 | 148 | 159 | 166 | 102 |
| tech | 87 | 110 | 120 | 116 | 102 | 36 |
| weather | 362 | 370 | 378 | 201 | 90 | 32 |

Cells under 50 events get no model: crypto 243-720h, geopolitics 1-3h, geopolitics 3-9h, geopolitics 9-27h, geopolitics 27-81h, geopolitics 81-243h, geopolitics 243-720h, tech 243-720h, weather 243-720h.

## Events per price band and horizon

| Price of first outcome | 1-3h | 3-9h | 9-27h | 27-81h | 81-243h | 243-720h | observations |
|---|---|---|---|---|---|---|---|
| 0.00-0.02 | 1628 | 1639 | 1619 | 1266 | 840 | 274 | 27,569 |
| 0.02-0.10 | 615 | 739 | 887 | 931 | 848 | 270 | 8,980 |
| 0.10-0.25 | 377 | 475 | 618 | 744 | 714 | 214 | 5,914 |
| 0.25-0.45 | 352 | 459 | 613 | 649 | 528 | 173 | 5,370 |
| 0.45-0.55 | 326 | 338 | 373 | 322 | 253 | 101 | 3,068 |
| 0.55-0.75 | 273 | 306 | 353 | 352 | 335 | 126 | 2,929 |
| 0.75-0.90 | 213 | 276 | 287 | 348 | 319 | 104 | 2,516 |
| 0.90-0.98 | 267 | 281 | 302 | 346 | 289 | 83 | 2,640 |
| 0.98-1.00 | 455 | 403 | 395 | 331 | 196 | 22 | 4,851 |

## Timestamps and availability

* Grid stamps are regular: 100.0% within 60 s of the grid, no duplicate, gaps over 1.5 steps 0.03% to 1.02% on the five-minute grid.
* Age of the value used: median 198 s, p90 2556 s. The grid is filled even without trades, so this is not the age of the last trade.
* Hours since the price last moved 2 points (capped at 168): median 50, p75 149.
* **Genuine timestamped:** the price grid stamps and the close time. **Reconstructed after the fact:** the scheduled end, category, title, neg-risk flag and market list, all read after the markets closed. Whether a grid value was published at its stamp cannot be checked.
* Scheduled end is not resolution time: close minus scheduled end is -1.1 days at p10, 0.14 at the median, 1.9 at p90. 10% closed more than a day early, 10% more than two days late.
* Verified resolution times: 1 of 21 probed. Training therefore uses close time plus two days.

## Fees and execution data

* 44% of these markets had fees enabled; the amount actually charged is not recorded.
* **No historical bid, ask or depth.** The trade tape's `pre_bid` and `pre_ask` columns are equal on 100% of 201,924 rows: they are the previous trade price.

## Dependence

* Markets per event: median 4, cap 4 (sampling).
* Instants per event: median 26. Weighted so each event counts once per bin.
* 49% of events belong to a family of 10 or more; the largest has 261. Events are not independent draws.
* 59% of markets sit in mutually exclusive groups.

## Selection and survivorship

* Sampled by listing tag and end day, first events by creation order; never by volume, price or outcome.
* Only **closed** events were listed: whatever never resolved is missing.
* 25% of markets come from events cut to 12 markets; only 4 per event have the fine price history used here.
* A market that closed before an instant, or was less than a day old, has no observation there. Long horizons therefore keep only long-lived markets.
