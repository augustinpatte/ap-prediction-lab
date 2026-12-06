# Continuation commands

Run by hand, in the foreground, from the project folder. Nothing here trades, signs or spends. Nothing runs in the background.

```bash
cd ~/Projects/appredictionlab/ap-prediction-lab

# 1. After the provider quota reset (2026-12-07 00:00 UTC, which is 18:00 on 6 December in UTC-6):
#    fetch the proofs still missing for the accounting replay, then rebuild every result.
.venv/bin/python scripts/multi_strategy_expansion.py settle
.venv/bin/python scripts/multi_strategy_expansion.py results
.venv/bin/python scripts/ms_expansion_report.py

# 2. Read the results
open reports/multi_strategy_2/report.md
open reports/multi_strategy_economic/recovery_report.md
open reports/multi_strategy_economic/dashboard.html     # built locally; not committed

# 3. Checks
.venv/bin/python scripts/multi_strategy_expansion.py verify
.venv/bin/python -m pytest -q
```

`settle` stops by itself at the request reserve and can be repeated. The journals are frozen and are never rebuilt:
`download`, `metadata`, `universe` and `replay` are finished for this experiment and should not be run again.

A date of 17 November or later was refused by the provider on the free plan and is not requested by any command. More days of
data need either the provider's paid file plan (not authorised) or the project's own recorded observations going forward.
The dashboard and the per-market tables live under `data/` or are ignored by git, because the provider licence does not allow
republishing the data and the GitHub repository is public.
