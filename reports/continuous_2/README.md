# CONTINUOUS-2: results for owner review

Paper research only. The scanner is still disabled. Nothing was bought, no order exists, nothing was scheduled.

## Recommendation: **NO GO**. Do not buy a subscription

The three conditions were written and committed before any request ([freshness_plan.yaml](freshness_plan.yaml)).

| Condition | Result |
|---|---|
| G1: the provider delivers within 10 s | **met**: newest row 1.7 to 3.7 s old in 5 rounds |
| G2: a plan up to USD 50, on sale, gives current books for the non-sport set, with research terms | **not met**: [providers.md](providers.md) |
| G3: the middle scenario reaches the minimum sample in 30 days | **not met**: 60 settled positions against 200 |

G3 rests on scenarios written after the pilot. The answer does not depend on it: G2 fails on its own.

## What the pilot showed

* Vike is not slow. Median age of the latest quote, where a book had rows: 16 s.
* Coverage is the problem. 60% of sampled books had no row in ten minutes, and a silent book cannot be told apart from one that is not recorded.
* Quote at most 10 / 30 / 60 s old, over all sampled books: 17% / 28% / 32%. Details: [freshness.md](freshness.md).
* `/orderbook` hands out states that are days old without saying so.

## Models

A frozen model applies during 4.8% of a market's life; counting what this provider records and keeps fresh, about 1.5% of market-instants. See [applicability.md](applicability.md) and the offline [proposal](horizon_model_proposal.md) for a continuous model.

## Scanner

Eleven defects fixed, with regression tests: [scanner_review.md](scanner_review.md). The most consequential: election and AI markets were never scored, and a fill could use a later book than the first.

## Free next steps, each needing your word

1. Ask Predexon the seven questions in [providers.md](providers.md).
2. Ask Vike when Starter opens.
3. Send the [permission request](permission_request_draft.md) to Polymarket.
4. Approve the offline horizon-aware model study.

## Daily campaign

Not touched: see [campaign_check.md](campaign_check.md). The pilot used the shared quota and download ledger only.

Contains aggregates derived from data (c) Vike (vike.io).

## Tests

Full suite: 1307 passed, 0 failed, 5 skipped. Run on a temporary copy of this branch with the campaign's local data added, outside both project folders.
