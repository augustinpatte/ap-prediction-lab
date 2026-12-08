# WX-1: a forecast-based probability for daily highest-temperature contracts

Binding text: `sampling_registration.yaml` (frozen before any forecast, observation, quote or outcome of the sample was read).
This page explains it in plain language.

## The idea

EM1 and EM2 start from the market price and nudge it. WX-1 does not look at the price at all: it estimates the probability from
archived weather forecasts, and only then compares with the market.

## Contract matching

Each event is one city and one date, split into temperature ranges that cover every whole degree once. From the rules text:

| Item | Rule used |
|---|---|
| Station | the ICAO code named in the rules (one per city, 20 cities) |
| Value | highest temperature in the hourly remark (tenths of °C) of routine METAR reports; the body temperature if absent |
| Excluded | special (SPECI) reports |
| Date | the station's local calendar day |
| Unit and rounding | converted to °F for US cities, rounded to the nearest whole degree, halves up |
| Resolution source | aviationweather.gov, with a stated fallback |

## From a forecast to a probability

A forecast of 25 degrees is not a probability. For each station:

1. forecast `f` = average of five models' daily maximum, each predicted 48 hours ahead;
2. bias `b` = average error over the latest 30 days; spread `σ` = standard deviation of errors, including the same season last year;
3. the rounded maximum `T` is treated as normal with mean `f + b` and spread `σ`;
4. a range `lo..hi` gets `P = Φ((hi+0.5−μ)/σ) − Φ((lo−0.5−μ)/σ)`; the end ranges are open.

Errors used for a date D stop at D−2, and no weather value of the sealed period is requested.

## Decision, comparison, money

* Decision at 14:00 UTC the day before D. Market probability = midpoint at most 60 seconds old, spread at most 10 cents.
* **W1**: the forecast alone. **W2**: the market price corrected towards the forecast by two numbers learned on earlier events.
* Scored by log loss and Brier score against the market price, events clustered, and dates resampled as blocks.
* Simulated buying: EM1's existing price ceiling; first recorded quote 10 to 11 minutes later; two separate $1,000 accounts.

## What would count

Lower log loss than the market with a Holm-adjusted p below 0.05, an interval below zero when whole dates are resampled, and the
same sign in both halves of the period. One month of one season can never show more than that.

## Known weaknesses

* 14 decision days, one season, 20 airports. Cities share weather systems, so events are not fully independent.
* Newer contracts (New York from 25 November, all cities from 3 December) use a new Polymarket position system. Their token ids
  cannot be verified on chain with the current code, so they are outside the historical sample.
* A normal distribution with one spread per station is deliberately simple. Nothing was tuned on market data.
