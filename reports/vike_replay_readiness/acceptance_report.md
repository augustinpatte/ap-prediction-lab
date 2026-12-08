# Acceptance: is the daily paper-research system ready?

**Yes, preflight can be run after the next UTC quota reset (00:00 UTC on 2026-12-09). The daily replay may start only if it passes; the command enforces this.**

## Verified

* Offline behaviour: 1027 tests pass, 0 fail.
* Historical VIKE-EXP-1 decision table and signals reproduce their frozen hashes (network blocked).
* The cached listings hold a V2 temperature market for all 20 cities on both preflight dates.
* The stored quota state releases the next request once 00:00 UTC has passed.
* Protocol V2 settlement against the real chain (earlier work): 77 neg-risk and 5 binary conditions.

## Not known until preflight runs

* Whether the rule text of V2 temperature markets equals the pinned legacy text. If it does not, preflight fails and a dated amendment is needed before any day is collected.
* Whether both books of V2 markets are observed often enough.

## Assumed

* Everything listed under assumptions in `protocol_v2_verification.md`, limits in `replay_defect_audit.md` and fees in `fee_assumption_audit.md`.
* The daily request need fits the 200 a day cap of the replay phase. Estimated, not measured.

## Not done

* No preflight, no replay, no reserved quote or outcome requested.
* The full daily command has NOT run on live data.
* Combinatorial (module 3) markets are not supported and not admitted.
* Nothing was pushed or merged. No money was spent.
