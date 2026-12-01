# Operational commands (Mac mini)

All commands are run by hand in the foreground from the project folder. Nothing here trades, signs or spends.

```bash
cd ~/Projects/appredictionlab/ap-prediction-lab
.venv/bin/python -m pytest -q                         # full test suite

# 1. After the Vike daily quota reset (2026-12-02 00:00 UTC): market metadata, checkpointed, stops before the last 25 requests
.venv/bin/python scripts/em1_economic_pilot.py lookup
# 2. Outcome-blind candidate manifest (reads timestamps and metadata only)
.venv/bin/python scripts/em1_economic_pilot.py manifest
# 3. Genuine frozen-model replay; writes the journal digest BEFORE any outcome is read
.venv/bin/python scripts/em1_economic_pilot.py replay
# 4. Settlement on chain (needs POLYGON_RPC_URL) and evaluation
.venv/bin/python scripts/em1_economic_pilot.py settle
# 5. Regenerate every report and the dashboard from the result files
.venv/bin/python scripts/em1_economic_reports.py --run-tests
```

The key stays in `.env` as `VIKE_API_KEY=` and is never printed. If `replay` says a journal exists, move the old one aside deliberately; journals are never overwritten.
