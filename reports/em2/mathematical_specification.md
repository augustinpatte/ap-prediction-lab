# EM2-MF mathematical specification

Deterministic. No language model, no manual choice of market, no network, no order.

## Probability

```
x = logit(p_market)
logit(p_hat) = x                                  market price as offset, coefficient fixed at 1
             + a + b x                             global correction
             + a_h + b_h x                         horizon correction
             + c_d + d_d x                         domain correction
             + sum_j beta_j u_j                    swap-antisymmetric features
             + sum_k gamma_k v_k x                 swap-symmetric features
```

`u_j` is the feature divided by its training root mean square; `v_k` is standardised on training rows; both are clipped to 5 in absolute value; a missing value is 0.

## Estimation

Weighted ridge logistic regression by Newton iterations. Weight `1 / (markets of the event at that horizon)`. Penalty 1 on the global pair, `100` on horizon and domain terms and `100` on feature terms for the frozen EM2-MF-AX (chosen by event-grouped cross-validation inside training). Frozen model: 31,249 rows, 2,557 events.

## Uncertainty

Estimation: `Sigma = H^-1 (sum over events of s_e s_e') H^-1`, `se(p_hat) = p_hat (1 - p_hat) sqrt(z' Sigma z)`.
Outcome: a binary event still has variance `p (1 - p)` even with a perfect model. The two are never added together or confused.

## Acquisition rule (EM1, unchanged)

```
EV per share            = p_side - ask - fee(ask),   fee(a) = rate x a x (1 - a)
conservative value      = p_side - 1.0 x se - a - fee(a)
maximum price (ceiling) = the largest a with conservative value >= 0
```

Both outcome tokens are evaluated. Applied only for a market probability in [0.02, 0.98] (amendment A1). No leverage. A fill needs a recorded ask at or below the ceiling and enough displayed size.

## Challenger and flow variant

`EM2-MF-NL`: LightGBM, depth 3, fixed parameters, starting from `x`. Predictive only. `EM2-MF-AF`: ridge on flow features with the walk-forward `logit(p_hat_A)` as offset.
