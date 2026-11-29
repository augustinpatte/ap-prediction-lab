# EM1 operational commands

Run from the repository root. Confirmation is not available. The owner confirmed this is independent personal research, but the provider's general automated-gathering terms and researcher API guide need clarification for the proposed collection. The diagnostic CLI now refuses to start or resume automated Polymarket collection until a reviewed provider evidence record establishes that scope. A concrete unsent inquiry is in `provider_access_request.md`.

Tested without network collection:

```sh
.venv/bin/python -m appl em1-paper --help
.venv/bin/python -m appl doctor
.venv/bin/python -m appl em1-status --state data/em1_paper/campaign_20261128.db
.venv/bin/python -m appl em1-audit --state data/em1_paper/campaign_20261128.db
.venv/bin/python -m appl em1-status --state data/em1_paper/campaign_20261128.db --dashboard reports/em1_operational/dashboard.html
.venv/bin/python -m appl em1-readiness
.venv/bin/python -m appl em1-reproducibility --output /tmp/em1-reproducibility.json
.venv/bin/python -m pytest -q
```

`em1-readiness` exits with status 2 when blockers exist. `em1-status` opens the database read-only. The interrupted live diagnostic used an earlier source fingerprint; the current program will refuse to resume it. Preserve that database. An audited migration has not been implemented.

If and only if the provider confirms the intended automated API research use, a new foreground diagnostic can be started with the following configuration after verifying the current code and resource ledger. This exact revised command has not been live-tested:

```sh
.venv/bin/python -m appl em1-paper --mode diagnostic --minutes 25 --state data/em1_paper/new_diagnostic.db --max-markets 50 --max-mb 10 --immediate-diagnostic --ctf-settlement --clock-check --verify-market-info
```

The same command with `--resume` resumes a compatible database. It does not migrate an incompatible database. The immediate model invocation is an engineering diagnostic, not a genuine horizon or independent economic evidence. The bounded CTF scanner supports ordinary binary USDC.e positions only; other structures remain pending. Research data-use guidance does not authorize trading.

The download ledger reserves the configured run allowance before requests. A hard termination leaves the reservation counted; do not delete or reset the ledger to recover it. Transport overhead and independent clients that do not reserve are not fully accounted for. Confirmatory launch and resume commands do not exist while the gate is closed.

The bounded public order-eligibility check can be repeated with `.venv/bin/python -m appl em1-geoblock`. Its command logic was tested with synthetic responses; the equivalent one-off live request returned `blocked: true`. It retains neither IP nor location and does not establish research permission.

The reproducibility command hashes runtime source and selected protocol files, reports the local tracking reference and ledger total, and excludes raw market payloads, credentials and outcome files. Its local tracking reference is not a live remote query.
