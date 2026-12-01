# Retention verification

Audit of `src/appl/em1_paper/retention.py` before any real cleanup. Two defects were found and fixed with regression tests:

1. It inspected only `data/em1_paper/*.db`. A session database anywhere else under `data/` (for example the confirmatory runner's state) did
   not protect raw segments for its open positions and was not integrity-checked. It now inspects every `*.db` under `data/`.
2. The licensed archive partitions and their digest records were not named as protected. `data/archive` and
   `data/confirmatory_authorization.json` are now protected explicitly; archive cleanup is a manual owner decision.

Verified protected (tests use synthetic temporary directories only): open positions, pending decisions and schedules, execution evidence,
rejected-decision evidence and settlement proofs (all inside protected databases), model inputs and valuation observations (inside the same
databases), protected datasets, independence manifests and reports, frozen configuration, the download ledger, the resource profile record,
and anything referenced by a report or manifest.

Real dry run on this repository (30-day rule): **0 eligible deletions**, 2 databases protected,
0 open positions. Nothing was deleted and no deletion was forced to demonstrate the feature.
