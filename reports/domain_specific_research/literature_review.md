# Literature review: what the three studies do and do not establish

Read 2026-12-05 from public pages. Reading depth is stated for each; nothing is imported as a claim of profit.

## 1. Page and Clemen, "Do Prediction Markets Produce Well-Calibrated Probability Forecasts?", Economic Journal 123(568), 2013
Read: **abstract only** (publisher page is paywalled; no free full text was reached). Data, calibration method and limitations: **not read**.
Abstract-level content: a theoretical model tested on a large set of prediction market transaction prices. Prices are reasonably well calibrated when time to expiration is short and significantly biased for events further in the future, in the favourite-longshot direction (likely events underpriced, unlikely events overpriced). The abstract adds that the bias can be exploited for excess returns only by a trader with a relatively low discount rate.
Use here: motivates analysing calibration by horizon. Gives no net-of-cost result we can reproduce.

## 2. Le, "Decomposing Crowd Wisdom: Domain-Specific Calibration Dynamics in Prediction Markets", arXiv 2602.19520 (v2, 4 Aug 2026)
Read: full HTML text except about 8,000 characters at the end of the appendices.
Data: Kalshi (210,608 contracts) and Polymarket (about 218,000 resolved contracts), to 31 December 2025. The Polymarket comparison covers only Sports, Crypto and Politics, because other domains were thin there. Polymarket timestamps carry about 3 hours of noise.
Method: per-cell logistic recalibration, slope of logit(outcome) on logit(price), over domain x time-to-resolution x trade-size cells; filters 5 to 95 cents; event-clustered intervals about 50 times the naive ones; fees are not observed.
Findings: politics shows persistent underconfidence (slopes 0.93 to 1.83 on Kalshi, about 1.45 on Polymarket) and the only clearly positive domain effect; sports is near calibrated at short horizons; weather is too extreme at short horizons. Calibration gaps grow with horizon.
Limits stated: US-centric, coarse domains, non-independent trades, no parent orders, stability over time open. Descriptive, not causal. No trading strategy, no net return.
Use here: supports looking at politics and long horizons. It is trade-level recalibration on 2021 to 2025 data; it does not say a midpoint-quote strategy with a spread and fees earns anything.

## 3. Cardozo and Rivero-Wildemauwe, "The Favorite-Longshot Bias in Prediction Markets: Evidence from Polymarket", arXiv 2609.12878 v1 (11 Sep 2026)
Read: main text (sections 1 to 8); appendices A to H **not read**.
Data: 588M Polymarket trades, 2022 to 29 March 2026; prices are prices actually paid; returns are hold-to-resolution, **exclude fees and rewards**, not annualised.
Findings: with equal weight per child market, purchases below 10 cents lose 6.30% and purchases at 90 cents or more gain 0.28%. Weighted by parent event the longshot sign flips to +4.09%. Politics favourites gain about 1.0% (equal market weight) to 1.4% (pooled dollars); sports favourites are about -0.2% to +0.1%. The result depends on the weighting, which is exactly the independence issue of this lab.
Limits stated: no fees, hold-to-resolution only, wallets are not persons, seller information unobserved. No strategy, no net-of-cost test.
Use here: justifies reporting the 90 to 98 percent region and event-weighted versus pooled results. A gain of about one percent before fees on paid prices is the same size as the transaction costs we model, so it cannot be assumed to survive them.

## What follows for the design
* Calibration may differ by category and horizon: a category-focused design is justified as a hypothesis to measure, not as an expected profit.
* Both papers are before-cost and trade-based. Our test is after-cost, quote-based, with latency and a spread gate. A positive literature gap does not imply a positive net return.
* Weighting by event can reverse a sign, so event clusters are the unit, as the project already requires.
* Neither paper fixes the strategies' parameters, so no coefficient or threshold may be tuned to these results.
