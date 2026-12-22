# Remaining work and what must be true before activation

In this order. Steps marked OWNER need your explicit decision.

1. OWNER: approve a small hand-started freshness measurement on the free Vike plan, or skip. Vike counts all free accounts on one
   internet address together, so it draws on the daily replay's 400 requests: keep it to a few dozen, after the 13:00 run.
2. OWNER: ask Vike when Starter opens, whether it includes a live order-book stream, and how fresh REST data is.
3. OWNER: only if both answers are good, approve the purchase (one month) and cancel renewal immediately. Check first that the
   scanner's use cannot change the daily replay's quota on the same account or address.
4. Build the live loop and its wiring, with tests (not done).
5. Give the scanner its copy of the protected-identity list and consumed ids (`data/protected/identity_registry.json`), from the
   campaign folder. Without it every gate stays closed.
6. Decide where the data lives. The disk had about 20 GB free; the project ceiling of 10 GB active storage is shared.
7. Fill `open_before_freeze` in the registration, set it to FROZEN, commit.
8. OWNER: write the four approval records in `data/continuous/approvals/` (provider_access, cost, data_quality, registration with
   the SHA-256 of the frozen file). Then set `enabled: true`.
9. OWNER: decide how it runs 24 hours a day. The project forbids background daemons; a continuous process needs a written
   exception in CLAUDE.md. Nothing is installed today.

## Commands for your review

Each line is run from the folder `ap-prediction-lab-continuous`.

```bash
git log --oneline master..continuous-scanner
git diff --stat vike-expanded-research..continuous-scanner
PYTHONPATH=$PWD/src ../ap-prediction-lab/.venv/bin/python scripts/continuous_scanner.py status
PYTHONPATH=$PWD/src ../ap-prediction-lab/.venv/bin/python scripts/continuous_scanner.py demo
../ap-prediction-lab/.venv/bin/python -m pytest -q tests/test_continuous_scanner.py
../ap-prediction-lab/.venv/bin/python scripts/campaign_readiness.py --campaign ../ap-prediction-lab
```

In plain words: the first two list what changed; `status` shows the closed gates; `demo` runs on invented data; the fifth runs the
scanner's tests; the last re-checks the daily campaign without writing to it.

The full test suite needs the local data files, which this second folder only partly has. On its own it reports failures for
missing data. It was run on a temporary copy with the data added (see README.md).
