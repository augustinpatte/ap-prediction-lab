# Prospective scheduled-snapshot collector

Status: built and tested offline. **It cannot collect anything today**: the provider-permission gate is closed and the registration is a draft.
Question and hypotheses: `config/preregistration_prospective_1.yaml` (DRAFT). Operator commands: `reports/prospective/mac_mini_commands.md`.
Blockers: `reports/prospective/access_blockers.md`. Resource forecast: `reports/prospective/resource_forecast.md`.

## What it is, in plain words
A foreground program that, at the exact moments the frozen strategies need, asks Polymarket's public order-book endpoint for the current book of the two
outcomes of a market, writes the answer to a compressed local file, and lets the **existing** paper engine decide and simulate a fill. It reuses the
engine, the replay code, the registered strategies, the TARGET50 accounting, the settlement verifier and the dashboard. There is no second trading
engine and no model of any kind in the loop (no LLM).

## Pieces (src/appl/prospective/)
| file | job |
|---|---|
| `selector.py` | which markets enter (category, exclusions, previously studied, protected holdout, settlement support) and when each decision instant falls |
| `store.py` | the persistent queue, market history (end dates and rule text with the time seen), observation files, gaps and usage |
| `collector.py` | the loop: clock checks, expiry, due polls, quota shedding, outage detection, engine advance |
| `engines.py` | one existing `Engine` database per strategy and cohort (primary, secondary, exploratory; each with its own reference portfolio and TARGET50), fed through `genuine.Replay`; no quote is carried across a recorded gap |
| `gate.py` | provider permission AND frozen registration AND no latched refusal |
| `settle.py`, `report.py`, `forecast.py`, `registration.py`, `registered.py` | settlement, descriptive reports, resource forecast, draft registration, frozen strategies |
| `fetcher.py` | the only network adapter; a thin wrapper over `ReadOnlyClient` (GET only, allowlist) |
| `simulation.py` | synthetic exchange, chain and clock for the offline proof |

## Observation protocol (registered rules, unchanged)
* Decision instant = scheduled end as last observed minus the horizon (30d, 14d, 7d, 72h, 24h, 6h, 1h). No resolution timestamp is ever used.
* Both books are polled in the 15 seconds before the instant and must be received by it; the engine rejects a book older than 60 seconds.
* An accepted decision schedules polls of the accepted token every 5 seconds inside [decision + 600 s, + 60 s] until the first valid book is recorded. That
  book is the fill (the registered first-valid-book rule). Label: this is the first book **observed**, which can be later than the first that existed.
* A missing observation, a gap, an outage or an untrusted clock rejects the decision or the fill and says why. A stale quote is never assumed executable.
* The replay never advances past the earliest unresolved observation (`frontier`), so nothing is decided before its observation had its chance.

## Reliability
Persistent queue with unique task keys; unique observation ids; plain daily files gzipped after the UTC day ends (verified before the plain file is removed);
restart gap detected from the heartbeat and recorded; consecutive failures open a "network interrupted" gap and probe with back-off; wall-clock jumps and
server-clock offset pause recording; byte and request accounting per UTC day with the project download ledger; exploratory (weather) and secondary categories
are shed first under quota pressure; the project storage and download budgets stop the session. Restart reproduces an uninterrupted run exactly
(`tests/test_prospective_simulation.py::test_kill_and_restart_between_tasks_reproduces_the_uninterrupted_run_exactly`).

## Safety gates (all must be open)
1. `reports/em1_operational/access_policy_audit.json` holds a provider-authored permission record for automated Gamma and CLOB research use.
2. The registration is FROZEN with a matching hash, and the experiment-defining settings still match it.
3. No `refused.json` latch (written on any 401, 403 or 451, never retried, removed only by the owner).

## Known limits (stated, not hidden)
* The Gamma listing shape, tag slugs and byte cost of a listing are assumptions until the first real session (forecast brackets them).
* Event identity comes from the Gamma event id; related-event groups come from the Gamma series slug.
* Interim reports are descriptive. No significance test is computed before the registered end of a window.
* Cluster counts: only large effects can be ruled out in 90 days (see the forecast).
