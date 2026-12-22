# Candidate definitions, formulas and assumptions

Registered in `config/preregistration_continuous_3.yaml` and committed before any model was fitted.

## Common form

`logit(p_hat) = x + z' beta`, with `x = logit(p)`, `p` the market price of the first outcome, `u` the hours to the **scheduled**
end, `L = (ln u - ln 24) / ln 30`. The coefficient of `x` is fixed at 1 and every entry of `beta` is pulled toward 0, so with no
information the answer is the market price.

`beta = argmax  sum_i w_i [ y_i ln p_hat_i + (1 - y_i) ln(1 - p_hat_i) ] - 1/2 sum_j lambda_j beta_j^2`

`w_i = 1 / (observations of the same event in the same horizon bin)`.

## Candidates

| Name | Correction `z' beta` |
|---|---|
| B0 | 0 (the market price) |
| S0 | `a_h + b_h x`, one pair per horizon bin h (comparator) |
| CT-A | `a + b x + c L + d L x` |
| CT-B | CT-A `+ sum_j [g_j N_j(u) + h_j N_j(u) x]` |
| CT-C | CT-B `+ t1 q75(x) + t2 q90(x) + sum_k [c_k + d_k x + e_k L + f_k L x + r_k q75(x)]` over categories k |
| CT-D | CT-C `+ sum_m beta_m f_m + sum_n gamma_n s_n x` |
| CT-E | `trees(x, ln u, category, features)`, added to `x` (challenger, predictive only) |

* `N_j`: the three nonlinear terms of a natural cubic spline in `ln u`, knots at 1, 6, 24, 168 and 720 hours.
  `N_j = d_j - d_4`, `d_j(s) = [(s - k_j)+^3 - (s - k_5)+^3] / (k_5 - k_j)`.
* `q_m(x) = sign(x) max(|x| - logit(m), 0)`: an extra slope for strong favourites and long shots, the same on both sides.
* `f_m`: direction features (momentum, distance from the 24 h and 7 d mean, position in the 7 d range, persistence, and the two
  mutually-exclusive-group features). `s_n`: intensity features (volatility, jumps, time since the last change, activity). The
  second kind only enters multiplied by `x`, so it can never favour one side. A missing feature contributes nothing.
* CT-E uses the fixed parameters of the earlier boosted challenger; nothing is tuned.

## Penalties

`a, b`: 1. Linear time terms: 10. Spline: 10 or 100. Bands and category: 10 or 100 (category-by-time: three times that; category
band: 300). Features: 10, 30, 100, 300 or 1000. Chosen by 5-fold cross-validation grouped by event family, inside training rows
only. In CT-D the spline and category penalties share one value.

## Uncertainty

`Sigma = H^-1 (sum over events g g') H^-1`, `se(p_hat) = p_hat (1 - p_hat) sqrt(z' Sigma z)`. This is model error only.

## Refusals

A (category, horizon bin) cell with fewer than 50 distinct events gets the market price and no signal.

## Assumptions that are not verified

1. A price grid value was publishable at its time stamp (only probed, by the older-price check).
2. The scheduled end read after the fact is the one that was public at the decision.
3. History prices are trade-derived; they are not quotes anybody could have executed.
4. Market close plus two days is when the outcome became usable for training.
5. Models trained on trade prices would be applied to book midpoints by the scanner.
