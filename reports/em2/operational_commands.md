# EM2-MF: commands

All commands run from the project folder, read local files only, and make no network request.

## See the results

```
open reports/em2/dashboard.html          # local dashboard (rebuild with the command below)
.venv/bin/python scripts/em2.py dashboard
```

The written answer is `reports/em2/executive_report.md`.

## Reproduce everything (about ten minutes)

```
.venv/bin/python scripts/em2.py features rejections walkforward evaluate l2
.venv/bin/python scripts/em2.py freeze        # refused once the replay journals exist
.venv/bin/python scripts/em2.py replay settle probes
.venv/bin/python scripts/em2.py reports dashboard
```

On a copy that already ran it, skip `freeze`: the frozen model is in `experiments/manifests/em2_frozen.json` and `replay` must reproduce the recorded journals or it stops.

## Check the software

```
.venv/bin/python -m pytest -q
```

## Needs local data that is not in the repository

`data/` (price history, trade tape, Vike files, settlement proofs, protected identity registry) is not committed. Without it only the tests that use synthetic data run.
