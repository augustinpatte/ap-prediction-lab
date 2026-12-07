# Prospective readiness of EM2-MF

**Verdict: not to be run prospectively.** It failed the registered criterion, and the collector could not feed it anyway.

## What is missing technically

* The collector records books only at decision and execution instants. EM2 needs a price history before each decision: **every price-history feature would be missing**, leaving plain recalibration (EM2-MF-0). It is deliberately not added to the prospective strategies.
* A five-minute history costs 288 requests per market per day (one outcome token). Under the self-imposed cap of 40,000 requests a day, that is about 138 markets with nothing else running. Seven days of history are needed before the longest features exist.
* Cross-market features need every member of a group at the same instant; the collector does not select by complete group.
* External and order-flow features are not recorded.

## Collector defects fixed in this campaign (offline tests only, nothing collected)

| Defect | Fix |
|---|---|
| One account per strategy mixed all categories | separate accounts for primary, secondary and exploratory cohorts |
| Metadata stamped when requested | stamped when received |
| A market that stopped being admissible kept its schedule | disabled, and it stays out |
| Download bytes counted again after a restart | the counted total is saved |
| A quote could be read across a recording gap | the engine refuses it |
| Settlement and report were two manual steps with no defined routine | `scripts/prospective.py maintain`, run by hand; no scheduler |
| Nothing stopped a provider tape row entering the live engines | rows without a live task are refused; the delayed replay stays a separate draft |

## Gates

Unchanged and closed: no provider permission record, registration still DRAFT. The launchd template is not installed.
