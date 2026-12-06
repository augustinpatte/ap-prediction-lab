# Commands

All foreground, by hand, read-only. Nothing here trades, signs or spends. Nothing runs in the background.

## Already run (local files only, no network)
```bash
cd ~/Projects/appredictionlab/ap-prediction-lab
.venv/bin/python scripts/domain_research_audit.py         # category attribution of experiment 2
.venv/bin/python scripts/domain_research_feasibility.py   # coverage forecast and statistical power
.venv/bin/python scripts/domain_research_reports.py       # prose deliverables and coverage dashboard
.venv/bin/python -m pytest -q
open reports/domain_specific_research/coverage_dashboard.html
```

## Not run, and no deterministic execution command is given
The completion gate asks for an exact execution command only if sufficient authorised data exists. It does not yet exist:
the free-plan day allowance is unverified and the metadata route is unsolved. See the executive report, section 4.

## Decisions needed from the owner
1. Is "2 days" on the free plan two distinct days in total? (one ordinary request after 2026-12-07 00:00 UTC, or ask the provider)
2. Is the sealed-window rule end-date based, as in experiment 2? (assumed yes)
3. May one-off public Gamma lookups (event id, category, end date) be used through `ingestion/http.py`, given the open provider access gate?
4. Is a smaller, non-random universe from slug-word list sweeps acceptable if Gamma is not?
5. Accept that the outcome of this programme is an interval and a ruling-out of large effects, not confirmation of a 1 to 3 percent edge?

Only after answers 1 to 3 would a download plan, a frozen universe and an amendment to the registration be written.
