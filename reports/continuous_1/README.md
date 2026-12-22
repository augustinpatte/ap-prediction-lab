# CONTINUOUS-1: results for owner review

Paper research only. The scanner is disabled and has made no request. Nothing was bought, pushed or merged.

## 1. Daily campaign (VIKE-REPLAY-1)

**Verdict: READY** (checked 2026-12-22T11:33:40+00:00).

* Branch `vike-expanded-research`, commit `f1162b1`, binding matches (f6619f1d, 75 files).
* Preflight passes under this binding: both books quoted at the decision for 23 of 40 contracts, at execution for 20. It had not been run under A18 before this session, so today's run would have been blocked.
* Journals: 14, chain and universe hashes verified.
* LaunchAgent: loaded, daily at 13:00. Vike free quota left at the last request: 265 of 400. Disk free: 21.0 GB.

### The 46 markets left out

Today's universe has 46 culture markets excluded under `metadata_allocation_spent`; earlier days had none. Cause: the registered allowance of 60 category requests per run was used up. It was not a fault, a quota stop or a price-based choice (the order is a hash). Their identities were not recorded and cannot be recovered. Those ending in 7 days can be asked again at 24 h; the 24 h ones are lost. The allocation was not changed.

### Weaknesses still open

1. Culture candidates are not recorded. A fix is drafted and tested but NOT applied: `a19_draft/` (needs your approval, a new binding and a new preflight).
2. Only the first listing response per query is preserved.
3. Nothing alerts you if the Mac is off or logged out at 13:00.
4. The preflight record and the registry lines of the campaign are not committed.
5. Since 2026-12-20 the free Vike plan reads only the last 30 days. A request older than that, not already cached (for example the preflight dates after early January if the cache were lost), would be refused and latch the replay. Normal daily runs are not affected.

## 2. to 4. Providers, recommendation, limits

**Do not buy now.** Vike Starter cannot watch the whole non-sport universe with live order books, and it is labelled "Opens soon". Details: [provider_comparison.md](provider_comparison.md). Request and storage arithmetic: [sizing.md](sizing.md).

## 5. Scanner

Built and tested offline; the live loop is not built. [architecture.md](architecture.md).

## 6. Models

| Model | Extra error of applying it late inside the window (nats, 95%) | Window admitted |
|---|---|---|
| C1 | +0.0004 [-0.0043, +0.0063], 136 events | no |
| EM1 | +0.0001 [-0.0004, +0.0006], 2,321 events | yes |
| EM2-MF-0 | +0.0001 [-0.0004, +0.0006], 2,321 events | yes |

Allowed upper bound: 0.002. This shows no edge. [model_applicability.md](model_applicability.md).

## 7. Thirty-day registration

Draft, not frozen: `config/preregistration_continuous_1.yaml`. Note that "continuous finds more opportunities" is partly true by construction, so it is reported as a size, not tested. The tests are on money.

## 8. Tests and benchmark

* Full suite: 1273 passed, 0 failed, 5 skipped (full suite on a temporary copy of this branch with the campaign data added).
* Scanner tests: 43 passed of 43.
* Apple M4, synthetic data: [benchmark.md](benchmark.md). At 10,000 markets the engine processes 165,320 rows a second, 18 times what a full stream would need; peak memory 852 MB including the test input. The limit is data access and download, not the machine.

## 9. and 10. Remaining work and review commands

[activation.md](activation.md).
