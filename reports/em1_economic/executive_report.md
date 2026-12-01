# EM1 final economic evidence campaign: executive report

Date: 2026-12-01. Final commit hash: see the final message of the session (a file cannot contain its own commit hash).

## Bottom line

**No new economic evidence for EM1 was obtained. There is no new financial result to report.** The campaign fixed the four defects, built and tested
the machinery that turns an authorized recorded archive into an honest first measurement, acquired the first bounded archive, and then hit an external
limit: the provider's free plan allows 400 requests a day, and the market end dates the replay needs cost one request each. The quota was exhausted
by my first, un-checkpointed lookup pass (see `genuine_replay_results.md`) and resets 2026-12-02 00:00 UTC.

The historical figures (S1/P0 146.99%, S10/P0 1108.16% and so on) remain assumed-fill, consumed-sample results and must not be read as expected income.

## What now exists and is tested (618 passed, 5 skipped in 78.94s (0:01:18); baseline was 548 passed, 5 skipped)

1. **Genuine replay.** The frozen model is invoked on archive inputs; callers cannot inject acceptance, side, probability or ceiling in research mode.
2. **Strict L3 contract.** Identity, dataset digest, schema, receipt-time semantics, provenance, gap status and every level are validated; diagnostic
   and synthetic books never qualify.
3. **Confirmatory runner.** A full lifecycle (registered period, hash-bound owner authorization, resume, stops, evaluation), never mixing synthetic and real.
4. **P2 drift explained.** Two different event-cap rules shared a name; both are reproduced exactly and separated (P2R, P2).
5. **Settlement.** The throughput arithmetic is corrected; one shared cursor handles any number of conditions and any resolution timing.
6. **Cash-aware allocation** inside the execution path (policy PC), plus a corrected allocation study with event-cap diagnostics.
7. **Resource controls.** Daily and per-session caps enforced under the ledger lock; retention audited (two defects fixed); zero real deletions.
8. **Vike access** through the single read-only client with a host-scoped key; the 14-day Files-plan limit was respected, not worked around.

## Findings that matter for the research question
* The free Vike key cannot read files newer than 14 days, so the only small category partitions available are one UTC day (2026-11-16).
* The archive has no event ids or categories per market and stores quote changes only. Event independence therefore stays UNKNOWN, categories rest
  on an assumption, and a strict 60-second first-row rule will mark many quiet markets as missing evidence.
* S5/S10 under the live P2 rule are the same bet (one first-entry position per event), which explains the identical -25.36%.

## Exact next actions
1. After 2026-12-02 00:00 UTC run steps 1 to 4 in `operational_commands.md` (about 30 minutes, under 100 MB). It reports funnel counts first; zero
   eligible opportunities would be a valid result.
2. Decide whether to allow the Hugging Face v2 archive (needs allowlist and redirect handling) for event ids and categories.
3. Provider inquiry for Polymarket data-use scope remains unsent; confirmatory readiness still fails closed on it.
