# Continuous scanner: what is built

Separate package `src/appl/continuous/`, its own settings (`config/continuous_scanner.yaml`, disabled), registration
(`config/preregistration_continuous_1.yaml`, draft), data folder (`data/continuous/`), journal and accounts. The daily replay
does not import it and none of its bound files changed.

```
provider adapter -> market discovery -> eligibility -> order books -> engine -> journal -> report / comparison
                                                                        |
                                                      paper accounts and on-chain settlement
```

| Part | File | What it does |
|---|---|---|
| Provider interface | interface.py, providers/ | one shape for any provider; a synthetic one; a Vike REST adapter that refuses to run while a gate is closed |
| Order books | book.py | snapshots and changes, duplicates, gaps, out-of-order rows, crossed or impossible prices, staleness |
| Eligibility | eligibility.py | sports and esports out, category verified, identity and settlement route checked, protected events out |
| Windows | windows.py | when each model applies; the four observation designs |
| Models | frozen.py | the frozen models, called as the daily replay calls them (tested equal) |
| Engine | engine.py | decisions, paper orders, fills on a later observed book, restart from the journal |
| Accounts | accounts.py | separate USD 1,000 accounts, exposure limits, capital freed only after proven resolution |
| Journal | journal.py | hash-chained file; a half-written last line is set aside, any other damage stops the run |
| Budgets | budget.py | request, download and storage ceilings; a provider refusal latches |
| Gates | gates.py | enabled, frozen registration, four owner approval records, identity list, no refusal |
| Settlement | settlement.py | the existing independent blockchain verification; a provider answer alone settles nothing |
| Planner | planner.py | which markets to poll first when not all fit |
| Report, comparison | report.py, compare.py | daily figures; the registered design comparison |

Commands: `status`, `demo` (synthetic), `report`, `compare`, `run` (always refuses today).

## Not built, on purpose or not yet

* **The live loop.** Nothing connects `run` to a provider. It depends on the freshness measurement and the chosen plan.
* **A WebSocket client.** No provider with a suitable stream is selected.
* With the Vike adapter no market start date is known: a market is not scored in the 24 h after it is first seen, and the
  EM2 crypto models never apply.
* **A full live wiring** of polling, planner, settlement schedule and daily report.
* Coverage of Polymarket as a whole cannot be measured from one provider's list. Only the share of that list can.
* One level of the book is used; no queue position and no market impact.
