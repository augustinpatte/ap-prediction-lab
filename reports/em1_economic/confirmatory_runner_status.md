# Confirmatory runner status

| Stage | State |
|---|---|
| Implemented | yes: `src/appl/em1_paper/confirmatory.py`, 13 tests |
| Initialized for a real session | **no**. No registration is frozen for a real period, no owner authorization record exists, and the readiness gate still fails closed on external evidence |
| Observing a real source | no (a live source adapter does not exist; only a recorded-archive adapter, which is retrospective by construction) |
| Completed evaluation on real data | no |

What changed: the old `run()` only wrote an empty database. It now validates a frozen registration (frozen before start, never forward-dated, valid
while the period is running), binds the owner's authorization to the exact registration hash, checks a configuration fingerprint and the source
digest, accepts only observations inside the registered period, processes real model decisions through the shared engine, persists state, resumes
without creating a new registration, honours resource stops and a registered acquisition limit, and runs a final evaluation only after observation
completes and after the journal digest is recorded.

The two gates are unchanged and independent: external data-use authorization (readiness) and the owner's authorization record. A synthetic
registered source exercises everything else; synthetic state is refused for real registrations and vice versa. The provider inquiry remains unsent.
