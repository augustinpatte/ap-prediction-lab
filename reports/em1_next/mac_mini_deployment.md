# Mac mini deployment and operational commands

Date: 2026-11-29

All commands are foreground unless stated. No automatic background daemon is installed. No credential
is required by the repository; provider keys, if any, stay in the owner's environment and are never
committed.

## 1. Clone or update

```bash
cd ~/Projects
git clone https://github.com/augustinpatte/ap-prediction-lab.git
cd ap-prediction-lab
git pull --ff-only origin master
```

If the repository already exists, use only `git pull --ff-only`. Do not reset or discard local work.

## 2. Create the Python environment

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .
```

## 3. Run the complete tests

```bash
.venv/bin/python -m pytest -q
```

Expected current result: 546 passed, 5 skipped. The five skips are documented environment-dependent
tests, not failures.

## 4. Verify configuration and resources

```bash
.venv/bin/python -m appl doctor
.venv/bin/python -m appl em1-resources
.venv/bin/python -m appl em1-readiness
```

The default profile is the original 5 GB profile. To opt into the proposed research profile:

```bash
.venv/bin/python -m appl em1-resources --activate research --confirm
```

This records the choice and does not reset the download ledger.

## 5. Bounded diagnostic launch

Automated Gamma/CLOB collection is currently blocked by the access gate. The command below is the
correct command and will refuse to start while the gate is closed:

```bash
.venv/bin/python -m appl em1-paper --mode diagnostic --minutes 60 \
  --state data/em1_paper/diagnostic.db --max-markets 20 --max-mb 50
```

Do not edit the access record to make it run. The gate requires provider-backed evidence.

## 6. Confirmatory preflight

```bash
.venv/bin/python -m appl em1-confirmatory \
  --registration reports/em1_operational/preregistration.yaml --preflight
```

A confirmatory session additionally requires a frozen future-dated registration, every readiness
check, and an explicit authorization record. It refuses to overwrite an existing state.

## 7. Offline replay

```bash
.venv/bin/python -m appl em1-replay --input events.jsonl \
  --arms S1-P0-T300,S5-P0-T600 --evidence L3 --output replay_report.json
```

L2 means assumed prices. L3 means recorded depth. Neither is prospective paper evidence.

## 8. Allocation planning

```bash
.venv/bin/python -m appl em1-allocate --input candidates.jsonl \
  --cash 1000 --initial-capital 1000 --max-position-fraction 0.10
```

The planner never relaxes admission, depth, cash or event-concentration rules.

## 9. Resume after interruption

```bash
.venv/bin/python -m appl em1-paper --mode diagnostic --minutes 60 \
  --state data/em1_paper/diagnostic.db --max-markets 20 --max-mb 50 --resume
```

Resume requires the same configuration fingerprint and a passing accounting audit.

## 10. Portfolio status and dashboard

```bash
.venv/bin/python -m appl em1-status --state data/em1_paper/diagnostic.db
.venv/bin/python -m appl em1-status --state data/em1_paper/diagnostic.db \
  --dashboard reports/em1_operational/dashboard.html
```

## 11. Storage, downloads and retention preview

```bash
.venv/bin/python -m appl em1-resources
.venv/bin/python -m appl em1-retention --days 30
```

Apply retention only after reviewing the preview:

```bash
.venv/bin/python -m appl em1-retention --days 30 --apply
```

## 12. Long foreground run

Use `caffeinate` so macOS does not sleep during a permitted foreground session:

```bash
caffeinate -dimsu .venv/bin/python -m appl em1-paper --mode diagnostic --minutes 480 \
  --state data/em1_paper/diagnostic.db --max-markets 40 --max-mb 200
```

Do not wrap this in a launch agent or background daemon without explicit approval.

## 13. Safety checks before any commit

```bash
git status --short
git diff --cached
```

Confirm no `.env`, key, wallet address, private path or credential is staged. The repository does not
need any of them.
