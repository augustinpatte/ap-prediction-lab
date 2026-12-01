# Archive source assessment

## Vike (used)
* Licence: Vike Terms of Service section 7, personal non-commercial use, not for passing on. It does not authorize direct automated
  Polymarket collection, and none was done.
* Free-plan key is configured (`VIKE_API_KEY`, never printed). Free plan quota: **400 requests per day** (`x-vike-quota-limit`),
  shown by the response headers, although the docs advertise 20,000 per hour. The quota is the binding limit.
* **Files from the last 14 days need the paid Files plan.** The API answered HTTP 403 with that text. This was not worked around and no
  payment was requested. On 2026-12-01 UTC, partitions up to 2026-11-16 were reachable.
* Category partitions (`category=<name>`) exist only from 2026-11-16, so the usable small partitions are a single UTC day. The earlier
  whole-day layout is 0.7 to 3.4 GB per day for `l1_quotes` and 7 to 30 GB for `book_events`; the previous report's suggested small
  "family/day" partitions cover crypto up/down series, which cannot test the 30d to 1h horizons.
* The API provides condition id, token ids, `end_date`, slug, `neg_risk` and tick size. It provides **no event id, no category and no
  outcome labels** for a market. Category therefore comes from the partition (export-time label) and clusters are a slug-family heuristic.
* Range requests: the manifest says `range_requests: true` and the docs say to download whole files. Remote Parquet pruning was not needed
  at this size and was not tested; **not verified**. Transferred bytes were measured from the stream (equal to file size).
* Pilot download: 2 files, 30.53 MB transferred (politics, tech).

## Alternatives (assessed, not downloaded)
* Hugging Face `trentmkelly/polymarket_historical_data` (CC BY 4.0, ungated): v2 products cover only 2026-11-13 18:00 UTC to about
  2026-11-15 02:00 UTC. They include market metadata versions with availability clocks, event and series tables, quotes, book snapshots and
  deltas, and **separate outcome tables** (usable with outcome-blind projections). The card says coverage is not complete, reference prices
  are credential-gated and settlement references are unimplemented. Using it needs `huggingface.co` and its CDN hosts added to the
  read-only allowlist and redirect handling, which is a deliberate safety-surface change left to the owner.
* PMXT and Marketlens were not re-examined in this session (the earlier campaign could not reach PMXT).

Every candidate keeps the same constraints: observations must be after the 2026-10-01 training cutoff, free of overlap with studied ids, and
free to read outcome-blind.
