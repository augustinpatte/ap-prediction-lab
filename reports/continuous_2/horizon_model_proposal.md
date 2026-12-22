# Proposal: a horizon-aware recalibration model (CONTINUOUS-H). Not built, nothing fitted

## Why it is needed
The frozen models exist at seven instants before the scheduled end. Their windows cover a few percent of a market's life
([applicability.md](applicability.md)). A model valid at any time from 1 hour to 30 days would cover several times more.
It would not by itself create an edge: it would only give the question "is there one?" far more places to be asked.

## Form
`logit(p_hat) = x + a + b*x + g(u) + k(u)*x + c_category + d_category*x`, with `x = logit(market price)` and `u = log(hours to the
scheduled end)`. `g` and `k` are natural cubic splines with knots at the seven registered horizons. Ridge penalties pull every term
to zero, so with no information the answer is the market price. Uncertainty: event-cluster sandwich covariance, as EM2.

## Data and splits
* Development only: the A and A2 sets, already consumed by earlier studies. Never the sealed holdout, never VIKE-REPLAY-1 or
  CONTINUOUS data.
* Decision times drawn uniformly in `u`, a fixed small number per market, weighted 1 / (observations of the event), so that long
  markets do not dominate.
* Penalties chosen by event-grouped cross-validation inside the training rows.
* Internal check on the latest development months. It is **exploratory**: those rows have been looked at before.

## What would count
* Primary: log-loss difference against the market price, with intervals by event and by end date.
* Second: agreement with EM2-MF-0 at the seven exact horizons (it should not be worse).
* A confirmatory result can only come from markets observed after the model is frozen. That needs a new registration.

## Limits to state in advance
* Trained on trade-derived prices, applied to book midpoints: untested mismatch.
* Nothing below 1 hour or beyond 30 days.
* Earlier studies found no demonstrated advantage for this family. The expected result is "no difference from the market".

## Cost
No data purchase and no request. It is a few hours of offline work, to be started only on your approval, with thresholds written
first.
