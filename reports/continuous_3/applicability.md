# Horizon and category applicability

Same markets and denominator as CONTINUOUS-2: live time of 20,304 non-sport development markets (modelled categories).

| Measure | share of live market time |
|---|---|
| Frozen models (windows at seven instants) | 4.8% |
| Any time 1 h to 30 d | 40.5% |
| Continuous candidates, supported cells only | 38.8% |
| ... and price between 0.02 and 0.98 (estimated from the drawn instants) | 25.2% |
| Frozen, times fresh-quote share of the Vike pilot (assumed independent) | 1.5% |
| Continuous, same assumption | 12.5% |

## Category by horizon (share of that category's live time covered)

The six horizon columns add up to the total.

| Category | markets | total | 1-3h | 3-9h | 9-27h | 27-81h | 81-243h | 243-720h |
|---|---|---|---|---|---|---|---|---|
| crypto | 7,273 | 66.2% | 0.9% | 2.7% | 8.3% | 24.6% | 29.7% | 0.0% |
| economy | 779 | 45.4% | 0.1% | 0.4% | 1.3% | 3.9% | 11.1% | 28.6% |
| finance | 856 | 65.5% | 0.3% | 0.9% | 2.8% | 8.5% | 21.4% | 31.6% |
| geopolitics | 241 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| politics | 5,499 | 28.6% | 0.1% | 0.4% | 1.2% | 3.6% | 9.0% | 14.4% |
| pop-culture | 1,407 | 45.9% | 0.2% | 0.6% | 1.8% | 5.8% | 14.3% | 23.2% |
| tech | 1,199 | 37.6% | 0.4% | 1.3% | 4.7% | 12.7% | 18.6% | 0.0% |
| weather | 3,050 | 43.7% | 1.3% | 4.1% | 12.4% | 13.2% | 12.8% | 0.0% |

## What each candidate needs

| Candidate | inputs |
|---|---|
| CT-A | price, scheduled end, listing age |
| CT-B | the same |
| CT-C | the same plus category |
| CT-D | the same plus seven days of hourly trade prices, which the scanner does not receive |

A seven-day price feature could be computed for only 35.9% of the drawn instants, largely because fine history was collected for the last 14 days before each end. CT-D still runs without it (missing features count as zero), so its test understates what a complete history might add, or not.

Most of the new coverage is between 3 and 30 days before the end. Coverage is not accuracy.

## Throughput on this Mac (synthetic observations)

| Candidate | terms | rows per second in batches | one prediction, ms | same input gives same bytes |
|---|---|---|---|---|
| CT-A | 4 | 5,252,560 | 0.03 | yes |
| CT-B | 10 | 2,088,609 | 0.06 | yes |
| CT-C | 57 | 198,229 | 0.16 | yes |
| CT-D | 78 | 105,466 | 0.18 | yes |

Peak memory of the run: 294 MB. Times exclude computing CT-D's features from price history.
