# Acceptance: is the daily paper-research system ready?

**Engineering complete; NOT yet cleared for the first daily run.** One bounded check (`preflight`) must pass first.

## Verified

* Protocol V2 settlement against the real chain: 77 neg-risk and 5 binary conditions.
* Legacy CTF settlement: unchanged path (920 of 920 in VIKE-EXP-1).
* Offline behaviour: 984 tests pass, 0 fail.
* Historical VIKE-EXP-1 decision table reproduces its frozen hash.

## Assumed

* Everything listed under assumptions in `protocol_v2_verification.md` and limits in `replay_defect_audit.md`.
* The daily request need (listings, rule checks, culture descriptions, quotes of both books) fits the 200 a day cap of the replay phase. Estimated at under 180, not measured.
* Fractional payouts and disputes: from the contract source and fixtures.

## Blocked or not done

* Two outcome books and rule text of V2 temperature markets: BLOCKED: preflight not passed.
* The full daily command has NOT run on live data (the brief ruled out starting a replay).
* Combinatorial (module 3) markets are not supported and not admitted.
* Nothing was pushed or merged. No money was spent.
