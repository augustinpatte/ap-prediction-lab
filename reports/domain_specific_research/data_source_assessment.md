# Data source assessment

Facts below come from the public Vike manifest saved 2026-12-05 (generated 2026-12-05T07:12:50Z), the public Vike pricing, licensing and coverage pages read 2026-12-05, and local files. No request was made to any provider for this report.

## Vike Polymarket archive (in use since experiment 1)
* Dates: 133 UTC days, 2026-07-25 to 2026-12-04, every stream, no missing day.
* Category partitions: 17 provider tags per day (including politics, elections, geopolitics, world, tech, ai, science, economy, finance, earnings, business, pop-culture). Provider tags are assumptions about domain; the mapping used is in `coverage_forecast.json`.
* Sizes: l1_quotes for the priority tags are small (table in the executive report). Book_events are about 10 times larger and are not needed for top-of-book simulation.
* Free plan (pricing page): "Free plan: 2 days in Parquet files older than 14 days"; 400 requests a day; downloading a file is not a request, asking for its link is one. **Meaning of "2 days" not stated; rolling cutoff not stated.** Paid "Files" add-on at $25 a month, marked "Opens soon". Not authorised.
* Licence (summary, the terms govern): personal, non-commercial research, files not for passing on; aggregated results, charts, tables and up to 100 rows per publication may be published with "(c) Vike (vike.io)". This is why the repository gets aggregates only.
* Coverage: until 2026-11-05 18:30 UTC about 2,140 markets, the largest 2,100 by lifetime volume plus crypto up/down series (17 to 19 percent of traded markets, 75 to 82 percent of notional). Since 2026-11-05 19:01 UTC about 7,400 markets (62 percent of markets, 98.6 percent of notional). Gaps of 30 seconds or more are tabulated by the provider; the largest is about 6 hours (2026-07-28 to 29).
* Markets endpoint: query by slug words only, 100 per page, offset 10,000 maximum; returns condition id, slug, end date (ms), neg-risk flag, tick size, token ids. **No category, no event id, no outcome names.** Single lookups cost one request each. Settlements: bulk endpoint, up to 5,000 rows per request, no category filter.
* Quota state: 3 of 400 left at the last observation; resets 2026-12-07 00:00 UTC (time zone of the header assumed UTC).

## Hugging Face dataset trentmkelly/polymarket_historical_data
Assessed on 2026-12-01, not acquired. 52.9 GB, upstream terms unconfirmed, coverage dates unstated, legacy pause from 2026-11-13. Unchanged: not usable until terms and per-file sizes are known.

## Public Polymarket APIs (Gamma, CLOB, Data)
Read-only and allowlisted in `ingestion/http.py`. Gamma would supply event ids, categories, end dates and neighbouring-market groups, which would remove the metadata and independence bottlenecks. **Not used**: the owner asked that no direct Polymarket collection start while the provider access gate is open. Listed as option for the owner's decision.

## Polygon RPC
Settlement proofs: free tier works, 10-block log windows. A bulk Vike settlement call is cheaper for the same conditions.

## Own prospective recording
Excluded by the current gate and by the rule that observation runs only in the foreground by hand.

## Consumed and protected data
* 2026-11-16 is consumed: its decisions and outcomes cannot serve as independent evidence.
* Sealed V2 window: scheduled end 2026-10-01 to 2026-11-15 (existing guard). Not touched.
* Experiment 1 identifiers and slug families are excluded.

## Fees
No historical fee evidence for archive days; the assumed per-category schedule with 0x, 1x, 2x sensitivity stays.
