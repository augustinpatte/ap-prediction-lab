# EM1 next campaign: executive report

Date: 2026-11-29

## Bottom line

No independent economic evidence for EM1 was obtained in this campaign. Automated public-data
collection remains blocked by an unresolved provider data-use scope, and no suitable independent
archive was downloaded. The historical A2 result remains L2 exploratory evidence based on assumed
prices and assumed execution. It is not confirmation and it is not a profitability claim.

The campaign did complete the engineering work that does not depend on new data:

- Deterministic offline replay with explicit L2 and L3 evidence labels.
- Configurable S1, S2, S5 and S10 allocation arms with utilisation diagnostics.
- A deterministic cash-aware allocation planner.
- A gated confirmatory orchestration path that refuses to start without every readiness check.
- Configurable resource profiles, with the original 5 GB profile still active by default.
- A tested retention planner and transactional apply path that has not deleted any real dataset.
- Settlement scan planning that shows lifetime scanning does not scale.
- A bounded Vike archive assessment and a precise next external action.

## What the historical result does and does not mean

The consumed A2 journal reconstructs 2,524 assumed entries and 599 event clusters. The S1/P0 arm
reproduces the published +146.99 percent on $1,000 of simulated initial capital under assumed prices.
That number depends on assumed one-cent execution and assumed historical fees. It does not establish
that those fills were available, and the frozen model's decisions predate its training cutoff, so the
evaluation is chronologically reversed.

## Allocation comparison, L2 exploratory

The bounded S-arm comparison is in `capital_allocation_comparison.md` and
`capital_allocation_comparison.json`. Key observations:

- S1/P0 reproduces the published result, which is a consistency check on the simulation code.
- Higher per-position allocation raises deployed capital and, in this consumed sample, raises
  simulated profit for P0 and P1. That is not a forecast: the sample is already known and depth is
  assumed unlimited.
- Under the fixed five-percent P2 event cap, S5 and S10 reduce the number of executed positions and
  produce a negative simulated result. The cap was not increased. This is the clearest warning that
  larger stakes interact badly with concentration limits.
- S10/P0 reaches a maximum single-event exposure above $1,500, which is unacceptable concentration
  even in a simulation.

## Resource position

The active profile is still the original baseline: 5 GB cumulative downloads and 5 GB active storage.
The ledger records 3.48 GB of cumulative download and 0.27 GB of active storage. A research profile
of 50 GB cumulative, 10 GB active and 30-day temporary retention is configured but not activated.
Activation is a separate owner decision and does not reset the ledger.

## What is blocked

The remaining blockers are external, not code:

1. Written clarification or authorization for automated public Gamma/CLOB research from the current
   jurisdiction.
2. A Vike API key if the owner wants the bounded recorded-depth pilot. The Vike license is personal,
   non-commercial use, which fits this project, but the key request is an owner action.
3. Verified market-specific fees and original reference-price semantics. Both need live or archived
   provider evidence.

The provider inquiry is preserved at `reports/em1_operational/provider_access_request.md`. It has not
been sent.

## Next action

The single highest-value next step is the Vike family/day pilot after the owner obtains a key and
explicitly activates the research profile. It would provide L3 recorded depth for a small number of
post-cutoff markets. It would still not be confirmatory evidence, but it would test the replay engine
against real depth and measure actual transfer and storage cost.
