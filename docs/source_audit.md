# Data source audit (2026-11-26)

## How access was checked
The build environment's network policy allowed GitHub and package registries. Direct requests to the
data hosts were refused (proxy 403). This was respected: no mirror, proxy trick or alternative route.
Some documentation pages were read through the assistant's web reading tool. "Documented" below means
read in documentation, NOT tested.

## Summary
| Source | Reachable from build | Auth | License | Wallet ids | Books / execution | Used |
|---|---|---|---|---|---|---|
| Marketlens sample (GitHub) | yes | none | CC-BY-4.0 | no | L2 snapshots and deltas | **yes** |
| Crowdintel sample (GitHub) | repo only | none | Apache-2.0 | in full set, not obtained | not verified | no |
| Gamma API | no | none (documented) | terms not retrieved | no | no | adapter only |
| Data API v2 | no | none (documented) | terms not retrieved | yes | trades only | adapter only |
| CLOB read endpoints | no | none (documented) | terms not retrieved | no | current book; price history | adapter only |
| Polymarket Institute | no (page fetch failed) | not verified | not verified | not verified | not verified | no |
| PMXT archive v1/v2 | no | not verified | CC BY 4.0 (as stated by PendulumFlow) | not verified | order books (not verified) | no |
| PendulumFlow archive | no | none (documented) | CC BY-NC 4.0 | not verified | hourly L2 Parquet | no |
| Hugging Face SII-WANGZJ | no | not verified | MIT badge | maker and taker | no | no |
| Dune | no | not investigated | not investigated | not investigated | not investigated | no |

## Marketlens sample (used)
- https://github.com/marketlenstrade/polymarket-historical-data, commit
  `6eb9b8efda545eddafb2a8f75acb4bcbca6db019`. Attribution: Marketlens, https://marketlens.trade.
- Free, no auth. 2,278 markets, 17,317,874 rows, about 232 MB on disk.
- Seven chapters: Bitcoin up/down 2026-06-15; Apple week of 2026-06-12; MLB 2026-07-05; NYC weather
  2026-07-15 to 17; World Cup final day 2026-07-19; UFC 330 2026-08-16; Counter-Strike 2026-09-10.
- Granularity: millisecond trades, book snapshots and deltas, outcomes. No pagination (files).
- Wallet analysis: impossible. Execution: approximate reconstruction possible.
- Gaps and risks: vendor-chosen showcase (selection bias); delta rows carry the next trade's time;
  crossed books on about 12% of reconstructed orders; `volume_usd` unreliable; close times are
  placeholders for sports and weather; recorder not verifiable against the exchange.
- Duplicates: 0 duplicate trade ids. Row and file counts match the publisher manifest.

## Crowdintel (not used)
https://github.com/crowdintel-xyz/polymarket-historical-data, commit
`de69f3d78b9291af6de486a536d6df0f72686264`. The repository holds a 2-row sample. The described
7,655,166 fills (218,699 wallets, 2024 election) are hosted outside git and were not obtained.

## Official Polymarket APIs (documented, not tested)
- Data API: v1 retired 2026-10-24. v2 base `https://data-api.polymarket.com/v2`, cursor pagination
  (`pagination.next_cursor` until absent); `offset` returns HTTP 400.
- `/v2/trades`: no auth; filters include user, condition (up to 20), event_id, side; limit up to
  1000; `taker_only` defaults to true (each fill once). start/end apply only to user queries;
  condition and event queries use a fixed 3-year window; the unfiltered feed covers the current and
  previous month. Fields include proxy_wallet, side (wallet's view), size, price, timestamp (block
  time, seconds), outcome_index (999 = unlabeled), transaction_hash. Profile fields are discarded.
- Gamma `/markets/keyset`: limit up to 100, `after_cursor`; `closed` defaults to false.
- CLOB: `/prices-history`, `/book`. No historical books. Only the first part of the CLOB
  specification was read.
- Published rate limits (per 10 s, by IP): Gamma 4000 (markets 300), trades 300, price history
  1000, book 1500. The adapter uses 5 requests per second.
- **Unverified assumptions in the adapter:** wrapper key of the keyset response; parameter names
  `end_date_min`, `end_date_max`, `condition_ids`; `/book` response shape.
- Duplicate risks: overlapping pages; exact duplicate rows are dropped and counted. Two truly
  identical fills in one transaction would be merged: an accepted, logged risk.
- Wallet analysis: possible. One wallet is not one person. Execution reconstruction: not possible.

## Fees (documented)
Taker fee = shares x rate x p x (1 - p); makers pay 0. Rates read: crypto 0.07; sports, economics,
culture, weather, other 0.05; finance, politics, mentions, tech 0.04; geopolitics 0. No effective
dates or history, so applying them to June to September 2026 is an assumption. 0x, 1x and 2x tested.

## Archives (not used)
- PendulumFlow: hourly L2 Parquet, about 1.26 GiB per hour, coverage listed from 2026-02-21 to
  2026-11-26 with gaps, about 27 days of lag. Non-commercial license. The 5 GB budget holds only a
  few unfiltered hours.
- Hugging Face SII-WANGZJ: `trades.parquet` 45.8 GB (1.27 billion rows), about 279 GB in total, listed
  coverage 2022-11-21 to 2026-10-04, `markets.parquet` 0.5 GB. Exceeds the budget.

## Candidate GitHub repositories not inspected
Adding `SoweluAvanzo/intelliFi_anomaly_detection` and `aa9204/ECE473_FinalProject` to the session was
denied by its permission system. They were not cloned another way. Their content is unknown. The owner
can authorize them if wanted.

## Jurisdiction
Treat Polymarket International and Polymarket US as different systems.
- The geoblock documentation lists the United States as close-only for the international platform
  (frontend and API). That page does not address read-only data. A separate page about perpetuals says
  read-only market data is not restricted; it should not be assumed to cover event markets.
- The terms of use were not retrieved. Reading them is the owner's step before any live request.
- Polymarket US is a separate CFTC-regulated exchange (QCX LLC) with its own API documentation at
  https://apidocs.polymarketexchange.com/api-reference. No public wallet-level data was found for it.
  Inference: wallet-following strategies probably do not transfer. Liquidity, fees, contracts and
  participants may also differ.
- No real-money integration is authorized. Any such step needs separate legal, eligibility,
  technical and risk review.
