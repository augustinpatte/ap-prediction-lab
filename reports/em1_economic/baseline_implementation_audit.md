# Baseline implementation audit

Baseline commit `29e15a5`; reported 548 passed and 5 skipped, reproduced exactly before any change. Frozen model verification: passed
(manifest hash, parameter digest and three audited source hashes unchanged).

| Defect | Finding | Fix |
|---|---|---|
| 1 Confirmatory runner only initialized an empty database | confirmed | full lifecycle runner with registration, hash-bound authorization, resume, stops, evaluation |
| 2 Replay never invoked the model; pilot hardcoded decisions | confirmed: `Engine(..., None)` and constants p_hat 0.6, se 0.1, side A, ceiling 0.9 | `genuine.py` runs `Engine.evaluate`; research mode refuses injected decisions; the Vike pilot is relabelled an engineering demonstration |
| 3 P2 drift (1,698 / $1,200.06 versus 1,520 / $1,182.06) | exact cause: partial top-up to the $50 event allowance versus rejecting an oversized position. Not fees, precision or unique-market definition. A smaller bug: P1 used "ever seen" instead of "currently open", which happened not to change the result | `P2R` (original) and `P2` (top-up) are separate configurations; P1 corrected; both numbers reproduced by regression tests |
| 4 Settlement capacity arithmetic | confirmed: per-condition cursors need chain rate times open conditions | `scan_plan` corrected, shared-cursor scan implemented and wired into the orchestrator |

Other findings: the L3 contract accepted caller-set `verified=True` plus a protocol name (and WS diagnostics, missing identities, `NaN` timestamps);
retention watched one directory only; the same `Engine` is used live and in replay, so engine changes were made backward compatible (live defaults
unchanged: 60 s book age, no research mode).

The Vike key mechanism needed a deliberate change to `ingestion/http.py`: a fixed host table lets `data.vike.io` (and only it) carry one fixed header, with the key read from
the environment, never logged and never sent to Polymarket hosts. GET only; no write verb was added. Tests assert all of this.
