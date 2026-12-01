# Settlement scalability

Date: 2026-11-29

## Existing scanner

`poll_ctf_scans` inspects at most four windows of ten blocks per poll. At the documented free-tier
ten-block limit, that is 40 blocks per poll. At a 2.1 second Polygon block time, the chain produces
about 28.6 blocks per minute. A one-minute poll cadence can therefore keep up with the chain in raw
block throughput, but only if the scanner is not asked to rescan every condition from admission.

## Why lifetime scanning fails

The scanner keeps a per-condition cursor. If a condition is admitted 30 days before resolution, a
lifetime scan needs about 1.23 million blocks for that condition. With ten open conditions, that is
about 308,572 polls at 40 blocks per poll, or about 214 days of one-minute polling for a single day of
new positions. The backlog grows with both horizon and the number of open conditions.

`reports/em1_next/settlement_scalability.json` contains the exact arithmetic for 1h, 6h, 24h, 7d and
30d horizons with ten open conditions. A targeted one-hour lead window reduces the 30-day case by a
factor of 720, from 308,572 polls to 429 polls.

## Required changes before a long observation period

1. Start each condition scan near its scheduled end, not at admission.
2. Use a verified Gamma or UMA resolution status to narrow the window where permitted.
3. Keep the ordinary binary CTF verifier. Do not infer payout from a title or a flag.
4. Leave negative-risk and unsupported structures pending or exclude them under a registered
   admission policy. Never fabricate payout or redeemability.
5. Measure real RPC throughput and backlog before committing to a long period.
6. Do not scan the entire chain independently for every position.

## Safety

No state-changing blockchain transaction is authorized. The scanner is read-only and remains limited
to the documented RPC methods and the configured endpoint.
