# CONTINUOUS-3: horizon-aware models, results for owner review

Offline research on datasets already used by earlier studies. No request, no purchase, no order. The scanner stays disabled.

## Verdict: **NO GO**

No continuous model predicts better than the market price on the registered test. Coverage rose a great deal; nothing else did.

## Four separate questions

| Question | Answer |
|---|---|
| 1. More of each market's life can be evaluated? | **Yes**: 4.8% to 38.8% of live time |
| 2. Better predictions than the market? | **No**: log loss differences +0.00044 to +0.00079 (positive is worse), smallest Holm p 1.00; 0 of 4 candidates pass |
| 3. Better economic performance? | **Not shown**: 0 candidate results pass the registered economic test; figures depend on the assumed spread |
| 4. A genuine, transferable market advantage? | **No evidence**, and this data could not establish one |

## Against the existing models

At the seven original instants, 16 comparisons were made between a continuous candidate and a walk-forward refit of EM1, EM2 or C1. Intervals excluding zero: 1 (CT-A minus EM1-WF is -0.00165 (p 0.06); negative means the candidate is better; not corrected for 16 comparisons). Models (old or new, leaky ones aside) that beat the market clearly there: none.

## What matters

* The models did learn something: they pull the calibration slope to about 1. It does not reduce the loss measurably.
* Simple calibration by horizon (S0) did as well as any of them (-0.00012).
* The first weeks of the test, with little history, hurt. Without them the candidates are slightly better than the market, but every interval still includes zero. This was noticed after the results.
* There is **no historical quote at all** in the development data. Every profit figure is a spread assumption.
* Some hypothetical accounts are positive at a 1 to 2 cent spread and negative at measured spreads. Do not read them as returns.

## Scanner

Not integrated: no candidate met the requirements. See [scanner_integration.md](scanner_integration.md).

## Documents

* [Dataset feasibility](dataset_feasibility.md)
* [Formulas and assumptions](candidates.md)
* Registration: `config/preregistration_continuous_3.yaml`
* [Validation audit](validation_audit.md)
* [Predictive results and comparison with existing models](predictive_results.md)
* [Economic sensitivity](economic_sensitivity.md)
* [Applicability and throughput](applicability.md)
* [Daily campaign check](campaign_check.md)

## Limitations

* No independent test data: A and A2 were already used; the sealed period was not opened.
* 49% of events belong to large recurring families.
* Scheduled end, category and market lists were read after the fact.
* Trade prices for training, book midpoints in the scanner: an untested mismatch.
* Outcome availability is assumed to be close time plus two days.

## What would be needed to go further

1. Recorded bid, ask and depth for non-sport markets, with receipt times (needs a permitted data source).
2. A period observed after a model is frozen, registered before collection.
3. Verified resolution times.
4. Many more independent events, or a new source of information. More functional forms on the same price are unlikely to help.

## Tests

Full suite: 1321 passed, 0 failed, 5 skipped. Run on a temporary copy of this branch with the campaign's local data added, outside both project folders.
