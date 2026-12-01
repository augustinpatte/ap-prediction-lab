# Exact operational commands

Date: 2026-11-29

```bash
# Tests
.venv/bin/python -m pytest -q

# Resource usage and profile
.venv/bin/python -m appl em1-resources
.venv/bin/python -m appl em1-resources --activate research --confirm

# Readiness
.venv/bin/python -m appl em1-readiness

# Confirmatory preflight
.venv/bin/python -m appl em1-confirmatory \
  --registration reports/em1_operational/preregistration.yaml --preflight

# Diagnostic paper session (refuses while the access gate is closed)
.venv/bin/python -m appl em1-paper --mode diagnostic --minutes 60 \
  --state data/em1_paper/diagnostic.db --max-markets 20 --max-mb 50

# Resume
.venv/bin/python -m appl em1-paper --mode diagnostic --minutes 60 \
  --state data/em1_paper/diagnostic.db --max-markets 20 --max-mb 50 --resume

# Status and dashboard
.venv/bin/python -m appl em1-status --state data/em1_paper/diagnostic.db
.venv/bin/python -m appl em1-status --state data/em1_paper/diagnostic.db \
  --dashboard reports/em1_operational/dashboard.html

# Replay recorded or reconstructed events
.venv/bin/python -m appl em1-replay --input events.jsonl \
  --arms S1-P0-T300,S5-P0-T600 --evidence L3 --output replay_report.json

# Allocation plan
.venv/bin/python -m appl em1-allocate --input candidates.jsonl \
  --cash 1000 --initial-capital 1000 --max-position-fraction 0.10

# Retention preview and apply
.venv/bin/python -m appl em1-retention --days 30
.venv/bin/python -m appl em1-retention --days 30 --apply

# Long foreground run
caffeinate -dimsu .venv/bin/python -m appl em1-paper --mode diagnostic --minutes 480 \
  --state data/em1_paper/diagnostic.db --max-markets 40 --max-mb 200
```

No command sends an order, opens a wallet, signs a transaction or spends money.
