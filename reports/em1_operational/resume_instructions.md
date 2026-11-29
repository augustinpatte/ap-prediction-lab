# Campaign continuation

The campaign remains incomplete. Read `implementation_checklist.json`, `acceptance_matrix.json`, `access_policy_audit.json` and `reference_price_audit.json` before continuing. The diagnostic CLI is not a confirmatory research launcher. Preserve existing data and the cumulative download ledger.

Next implementation tasks:

1. Determine the applicable provider terms and what information-only API research is permitted. No access restriction may be bypassed. Investigate documented event detail and keyset endpoints within the allowed GET policy. Preserve explicit and unknown flags separately.
2. Implement bounded, rolling, resumable discovery; persistent identity and outcome-blind independence screening. Measure filters and actual pagination responses.
3. Bind database fingerprints to the full protocol and code, add complete timestamp and scheduling controls, and verify shared observations and the two latency arms with deterministic orchestrator tests.
4. Verify current fee formulas and token-specific metadata. Investigate narrowly scoped, explicitly authorized read-only final payout state. Keep unresolved and disputed positions pending.
5. Complete persisted economic event reporting, market-risk valuation coverage, dashboard, machine-enforced readiness, resource reservations across processes, and the requested crash matrix.
6. Run the complete suite, then a sufficiently long permitted live diagnostic in a separate state database if access and resources permit. Never describe midpoint diagnostics as original-model independent confirmation.
7. Complete and freeze a future-dated registration only after the readiness gate passes. Record all remaining acceptance statuses and publish only safe changes.

The streamed HTTP cap counts decoded chunks, including error responses. It serializes response bodies per client and limits body size, but transport buffering, compression, interrupted sub-chunk data, HTTP overhead and independent client processes are not fully metered or jointly reserved. Do not represent it as an exact physical network-byte ceiling.

Database fingerprint version 2 includes code and more protocol parameters. Databases made by the previous implementation will fail the compatibility check; do not remove or edit the fingerprint to force a resume. Preserve the old database and create a new diagnostic state until an explicit audited migration is implemented.

Continuation update: periodic discovery, identity versioning and limited settlement-to-position reporting have been implemented and synthetically tested. Periodic discovery still uses the old bounded listing rather than resumable keyset pagination; implement that before treating discovery as complete. The dashboard is now a state-driven table, but charts, freshness, and valuation coverage remain incomplete. The next code change will again invalidate a diagnostic database fingerprint; preserve existing databases.

A bounded `discover_keyset` component now checkpoints page cursors, rejects repeated cursors, and has a synthetic restart test. The foreground orchestrator now requests one checkpointed page per discovery interval, with page size limited by `--max-markets` and the documented 100-row maximum. Verify actual response behavior and category filters, and test interruption through the real command before changing AC02.

A finalized ordinary CTF binary payout was independently observed with a matching transaction receipt and Gamma token IDs derived from the published CTF algorithm. The live evidence was applied once to an in-memory synthetic position; it is not prospective profitability. `observe_ctf_window`, `Engine.settle_ctf`, and an optional foreground CTF scanner now provide bounded evidence collection and persistent block cursors, with RPC and HTTP run budgets reserved together. Synthetic orchestrator coverage verifies acquisition, scanning, settlement and restart. Live automatic settlement remains unverified. Negative-risk and PositionManager structures remain unsupported and pending.

The provider research guide describes API research, while the terms prohibit certain automated data-gathering and extraction tools. The run was interrupted when this conflict was discovered. Obtain authoritative clarification for the specific collection scope before resuming API collection. The owner confirmed this is independent personal research. An unsent inquiry draft is in `provider_access_request.md`. Continue permitted offline engineering and source review in the meantime.
