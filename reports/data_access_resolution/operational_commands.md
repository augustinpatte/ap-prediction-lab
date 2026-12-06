# Commands

All foreground, by hand, from the project folder. Nothing here trades, signs or spends. No background job is created.

## Already run (local files only)
```bash
cd ~/Projects/appredictionlab/ap-prediction-lab
.venv/bin/python scripts/data_access_resolution.py     # rebuilds every report in reports/data_access_resolution/
.venv/bin/python -m pytest -q
```

## 1. After the Vike reset (2026-12-07 00:00 UTC, which is 18:00 on 6 December in UTC-6): finish experiment 2
```bash
.venv/bin/python scripts/multi_strategy_expansion.py settle     # the remaining lookups; stops by itself at the reserve
.venv/bin/python scripts/multi_strategy_expansion.py results
.venv/bin/python scripts/ms_expansion_report.py
.venv/bin/python scripts/multi_strategy_expansion.py verify
```
Journals are frozen and are not rebuilt. Do not request any archive file.

## 2. Owner actions, no command
Send Inquiry 1. Open the Institute page and paste its access section. Send Inquiry 2. Decide the margin and the allowlist question.

## 3. Prepared, NOT to be run until Polymarket answers in writing
Design A (scheduled snapshots) is not built. The existing foreground collector, which selects by price band and is only a base, would be used as:
```bash
.venv/bin/python -m appl v3-collect --minutes 30     # existing; Ctrl-C stops it safely
```
A 30, 60 or 90 day campaign is the same command repeated by hand in sessions. At design A volume (0.065 GB a day) a 24 hour session stays under the 2 GB session cap. No launchd job is installed and none is proposed.
