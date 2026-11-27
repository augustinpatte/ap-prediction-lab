# AP Prediction Lab (APPL)

A private, local research lab that tests whether prediction market data contains a real advantage.
It is not a trading bot. It cannot place orders.

**Current answer: conclusion A. No credible informational advantage was found with the data that was
reachable.** That data has no wallet identifiers, so the "smart money" question is still open.
Read `reports/executive_report.md` first.

## What you need
- Python 3.11 or newer, and git.
- About 2 GB of free disk (data uses about 0.5 GB).
- On macOS only: LightGBM needs one extra library: `brew install libomp`.
- No account, no API key, no wallet.

## First run
Open a terminal in the project folder and type:

```bash
bash scripts/setup.sh
.venv/bin/python -m appl research-all
```

The first command installs everything into a private `.venv` folder. The second downloads the public
sample from GitHub (about 230 MB, pinned to one exact version), checks it, runs every experiment and
writes the reports. A fresh clone took about 6 minutes on the 2-core build machine (download speed will change this). If you stop it, run it again: finished
steps are skipped.

Then open `reports/dashboard.html` in a web browser. It is a single local file.

## All commands
Type `.venv/bin/python -m appl` followed by one of these:

| Command | What it does |
|---|---|
| `doctor` | Checks Python, libraries, disk budget and that execution is simulated |
| `audit-sources` | Sends one read-only request to each official API and records whether it answered |
| `ingest --profile smoke` | Builds a 100-market test set (development markets only) |
| `ingest --profile research` | Downloads and prepares the full sample |
| `validate-data` | Data integrity gate and checks against the raw files |
| `build-features` | Computes features that only use the past |
| `run-experiments --profile initial` | Experiments, then audit, then (only if earned) the holdout |
| `audit-results` | Recomputes everything and compares with the saved numbers |
| `generate-report` | Writes the report and dashboard |
| `calibrate` | Tests the measuring instrument on synthetic markets |
| `research-all` | The whole pipeline, resumable (`--force` to recompute) |
| `paper --dry-run` | Replays recorded data through the paper trading logic |

Tests: `.venv/bin/python -m pytest -q`

## Paper observation
`paper --dry-run` is a software check on old data. Its profit or loss means nothing.

Live observation reads Polymarket's public international endpoints. **It has never been run against
the real service** (the build environment blocked it). Before using it, read Polymarket's terms of use
and geographic restrictions yourself and decide whether read-only access is permitted for you.

```bash
# start (foreground, stops by itself after 60 minutes)
.venv/bin/python -m appl paper --live --confirm-access-permitted --minutes 60 --markets 10
# stop early: press Ctrl+C, or from a second terminal
.venv/bin/python -m appl paper --stop
```

Decisions go to `data/paper/live_ledger.jsonl`, a hash-chained file: editing an old line is detected.
Nothing runs in the background. The observed rule is the pre-registered primary one, which **failed**
historically. It is a reference, not a recommendation.

## Getting wallet data (not yet done)
The official Data API returns wallet addresses. The adapter is written but untested:

```bash
.venv/bin/python -m appl audit-sources
.venv/bin/python -m appl ingest --source polymarket --profile smoke
.venv/bin/python -m appl validate-data --dataset polymarket_smoke
```

Only do this where access is permitted. If a request is refused, stop; do not use a VPN or proxy.
On the first run, expect to fix field names. Two are assumptions (see `docs/source_audit.md`).
Ask Claude Code to write a new pre-registration **before** running experiments on the research profile.
That data has no order books, so results will be labelled preliminary signal studies.

## Folder map
- `config/`: every threshold, budget and the pre-registration
- `src/appl/`: the code
- `data/`: downloaded and generated files (not in git)
- `experiments/`: manifests, and the append-only experiment registry
- `reports/`: report, dashboard, data quality, reconciliation, synthetic calibration
- `docs/`: method, data dictionary, source audit, research log, limitations

## Attribution
Sample data: Marketlens, https://marketlens.trade, CC-BY-4.0.

## V3 (2026-11-27): entry, execution and position management
Read `reports/v3/executive_report.md` first (it starts with a YES, NO or INCONCLUSIVE answer) and open
`reports/v3/dashboard.html`. V3 keeps V1 and V2 untouched and adds: corrected V2 bookkeeping (`experiments/results/v3_corrections.json`),
purged walk-forward evaluation, an independent fresh-event test (dataset A2) opened once for one frozen candidate,
maker and taker wallet accounting, a foreground order-book collector and a read-only Polygon client.

```bash
.venv/bin/python -m appl v3-collect --minutes 30   # bounded foreground order-book snapshots (public GET only)
.venv/bin/python -m appl chain-check               # needs POLYGON_RPC_URL, see docs/polygon_rpc_setup.md
```
Nothing runs in the background unless you install the optional template yourself (`docs/v3_collector.md`).
