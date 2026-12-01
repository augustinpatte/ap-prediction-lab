# Operational commands (December 2 launch package)

Run by hand, in the foreground, from the project folder. Nothing here trades, signs or spends. Nothing runs in the background.

```bash
cd ~/Projects/appredictionlab/ap-prediction-lab

# 0. Optional: integrity check (resource profile, hashes, registration, lookup progress, quota state)
.venv/bin/python scripts/multi_strategy_pilot.py check

# 1. THE WHOLE WORKFLOW (verify, lookup, manifest, replay, settle, accounting ledger, compare, report + dashboard). Safe to repeat.
.venv/bin/python scripts/multi_strategy_pilot.py run

# 2. Open or refresh the dashboard (reads local files only; never contacts Vike or Polygon)
.venv/bin/python scripts/multi_strategy_pilot.py dashboard && open reports/multi_strategy_economic/dashboard.html
```

`run` stops on its own when the provider quota is spent, prints how many lookups remain, keeps its checkpoint and exits. After the next reset
(2026-12-02T00:00:00Z, then every UTC midnight) run the SAME command again. Expected rhythm: day 1 about 375 market lookups; day 2 the rest plus the first settlement hints; later days more hints
until every position is settled. Nothing is replayed until the lookup is complete, and no outcome is read before the journals are frozen.

Individual stages (each resumable):
```bash
.venv/bin/python scripts/multi_strategy_pilot.py verify     # registration, amendment A1 (TARGET50), frozen parameters, strategy hashes
.venv/bin/python scripts/multi_strategy_pilot.py register-amendment  # ONCE, before the first replay (already done; refuses to repeat)
.venv/bin/python scripts/multi_strategy_pilot.py lookup     # market end dates, checkpointed; add --max-requests N to cap
.venv/bin/python scripts/multi_strategy_pilot.py manifest   # outcome-blind universe (refuses while lookups are incomplete)
.venv/bin/python scripts/multi_strategy_pilot.py replay     # all strategies on the shared observations; freezes the journals
.venv/bin/python scripts/multi_strategy_pilot.py settle     # shared proofs, applied to every portfolio; stops on quota
.venv/bin/python scripts/multi_strategy_pilot.py ledger     # accounting replay with historical capital recycling (reads the proof cache only)
.venv/bin/python scripts/multi_strategy_pilot.py compare    # financial and statistical comparison (frozen-journal basis)
.venv/bin/python scripts/multi_strategy_pilot.py report     # regenerate every report file and dashboard.html
.venv/bin/python scripts/multi_strategy_pilot.py dashboard  # regenerate only dashboard.html
open reports/multi_strategy_economic/dashboard.html
.venv/bin/python -m pytest -q                               # the full test suite
```
Requirements: `VIKE_API_KEY` and `POLYGON_RPC_URL` in `.env` (never printed). If `replay` says a journal exists, it is frozen on purpose: it is verified, never overwritten.
If a request ever fails after the reset, the stage stops after one attempt; do not loop it by hand.
Opening the dashboard file in a browser makes no request: it is one file with its data embedded and a content-security policy that forbids network access. There is no server and no background service.
If the provider quota is spent, `run` preserves every file and exits; run it again after the reset and it continues from the exact checkpoint. Frozen journals are never regenerated after outcome access.
Do NOT also run `scripts/em1_economic_pilot.py settle`: EM1 is part of this run with the identical registered arms, and a second settlement would spend the same provider hint requests again.
The market-metadata checkpoint `data/archive/vike/_market_lookup.jsonl` is shared by both drivers, so no lookup is ever paid twice.
