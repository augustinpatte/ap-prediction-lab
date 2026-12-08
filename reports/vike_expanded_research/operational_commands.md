# Commands

Run from the project folder. Nothing runs by itself: no daemon, no scheduler.

## The daily replay

Replaced on 2026-12-08: see `reports/vike_replay_readiness/daily_operational_commands.md`.

## Rebuilding the reports from local files (no request)

```
.venv/bin/python scripts/vike_research.py evaluate
.venv/bin/python scripts/vike_research.py report
.venv/bin/python -m pytest -q
```

## The order the historical study was run in

`discover-weather`, `weather-data`, `quotes-weather`, `discover-culture`, `metadata-culture 130`, `quotes-culture`, `freeze`,
`settle`, `verify-onchain`, `evaluate`, `report`. The culture extension of amendment A1 was run from Python
(`culture.extend`). These steps are done; their answers are cached under `data/vike_expanded/`.
