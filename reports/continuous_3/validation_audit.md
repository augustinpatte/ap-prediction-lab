# Chronological validation audit

Generated from the walk-forward logs.

| Run | blocks | skipped (under 200 events) | training events | all training outcomes before block | events shared with a block | embargo days | families removed | price lag steps |
|---|---|---|---|---|---|---|---|---|
| base | 58 | 7 | 218 to 2482 | yes | 0 | 2 | no | 0 |
| embargo_7d | 57 | 8 | 229 to 2452 | yes | 0 | 7 | no | 0 |
| family_excluded | 55 | 10 | 200 to 1714 | yes | 0 | 2 | yes | 0 |
| lagged_price | 58 | 7 | 218 to 2481 | yes | 0 | 2 | no | 1 |

Instants scored: 2025-08-19 to 2026-09-28, 59,959 instants, 7,223 markets, 2,321 events, 873 families.

* Scalers and penalties are fitted on training rows only.
* A test flips the outcomes of the last block and checks that its predictions do not move.
* The older-price run lags the price and the features together. A first run lagged only the price; it was stopped before any score was computed, and fixed.
* Not protected against: metadata edited after the fact (scheduled end, category), and design choices informed by earlier studies of the same data.
