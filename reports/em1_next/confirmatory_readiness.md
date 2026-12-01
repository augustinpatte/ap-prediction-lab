# Confirmatory readiness status

Date: 2026-11-29

## Status

The confirmatory runner now exists at `src/appl/em1_paper/confirmatory.py` and is exposed as
`appl em1-confirmatory`. It is disabled by design. `check_readiness` reports
`confirmatory_runner: passed` because the capability is implemented, and it separately reports
`confirmatory_authorization: failed` because no authorization record exists.

`reports/em1_next/readiness.json` is the current gate output. The session is not ready.

## Gate checks

The gate still requires all of the following, and none was fabricated or flipped:

- Frozen model manifest, parameter digest and audited source hashes.
- A specific confirmatory data-use scope with supporting evidence.
- Complete outcome-blind independent sampling and prior-coverage policy.
- Demonstrated original reference-price convention.
- Verified market-specific fee policy.
- Verified settlement integration and recovery.
- Observation, clock, accounting and resource evidence artifacts.
- A frozen, future-dated registration with a matching canonical hash.
- An explicit operator authorization record.

## What the runner refuses

`run()` refuses when:

- `authorize` is not exactly true.
- Preflight has any blocker.
- The target state already exists, which prevents overwriting or promoting a diagnostic database.
- The registration is not frozen, is not future-dated, or its hash does not match.

The runner initializes an empty strict-observation database and writes the registration hash. It does
not synthesize observations and it does not promote old data.

## What remains external

The remaining blockers are provider evidence and owner authorization. They cannot be completed by
editing code or by changing a report field. A new evaluation must use a genuinely new period, and the
frozen model must not be changed after confirmatory outcomes are seen.
