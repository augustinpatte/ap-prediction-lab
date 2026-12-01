# Access and archive assessment

Date: 2026-11-29

## Current access gate

`reports/em1_operational/access_policy_audit.json` still records
`diagnostic_scope_verified: false`. Automated Gamma/CLOB collection remains disabled. The gate was not
changed, and no request was routed around a block, geoblock, rate limit or terms restriction.

The unresolved issue is narrow: the provider terms prohibit automated data-gathering tools, while the
provider research material encourages documented API use. That conflict needs written clarification.
It is not resolved by a market restriction flag, by a geoblock response or by an inference from public
availability.

The prepared inquiry is at `reports/em1_operational/provider_access_request.md`. It has not been sent.
The owner must send it, or authorize sending it, from their own identity.

## Source matrix

| Source | License and use | Coverage | Depth | Size | Independence | Verdict |
|---|---|---|---|---|---|---|
| Vike Polymarket archive | Vike Terms section 7: personal, non-commercial; commercial use needs a written agreement | Daily partitions, coverage note says largest markets plus crypto series, post-cutoff dates available | Full L2 book events, trades and derived top of book | One day of book events is about 25.9 GB; one family/day partition is a few MB | Post-cutoff, not used in prior training or A2 | Best bounded L3 pilot candidate, owner API key required |
| Vike free sample | Same terms; no key required | One crypto 5-minute market, regenerated daily | Full L2 for both tokens | 11 MB local parquet | Post-cutoff | Engineering only; 5-minute markets do not cover EM1 horizons |
| PMXT archive | Listing says CC BY 4.0; direct page previously timed out | Not verified | Archived depth claimed | Not verified | Unknown | Revisit only after metadata access is stable |
| Hugging Face order-book datasets | CC BY 4.0 on reviewed cards | Pre-cutoff, or post-cutoff but pre-freeze | Some snapshots and deltas; collector reports gaps | Hundreds of MB to several GB | Not independent confirmation | Possible diagnostics, not confirmation |
| Google BigQuery public Polygon | Public dataset terms | Chain data | No Polymarket order-book depth | Large | Chain data only | Not a substitute for book depth |
| Local A2 and priceset | Project-owned derived data | Through 2026 | Price history, no depth | About 72 MB processed | Consumed outcomes | Engineering and L2 only |

## Vike specifics

The local manifest at `data/v4_em1/vike_manifest.json` gives the exact coverage note, schema, license
and partition sizes. Important points:

- The archive is partitioned by day and by asset/tenor family. A single family/day partition is small.
- A full day of book events is about 25.9 GB, which exceeds the proposed 10 GB active-storage profile
  even though it fits the proposed 50 GB cumulative download allowance.
- The free sample is one 5-minute crypto market. It is useful for replay tests, not for EM1 horizons.
- The license is personal, non-commercial use. The owner's stated context fits that, but the owner
  must request the key.
- `is_synthetic` in the schema distinguishes recorder-built snapshots from provider snapshots. A
  replay must preserve that distinction and must not silently treat synthetic anchors as provider data.

## Recommended next external action

1. Owner requests a Vike API key through the provider account system.
2. Owner decides whether to activate the research profile:
   `.venv/bin/python -m appl em1-resources --activate research --confirm`
3. Run a bounded metadata and one-family/day pilot. Measure actual bytes before any longer period.
4. Do not download a full day of book events. Start with the smallest family/tenor/day partition that
   covers an EM1 horizon.

## What is still missing for confirmation

- Written clarification of automated research access for Gamma/CLOB.
- Verified fee parameters for each admitted market.
- Evidence that the original historical price-grid input equals a live-observable reference.
- A frozen registration with a future evaluation window.
- New observations that are independent of A2 and of the model freeze.
