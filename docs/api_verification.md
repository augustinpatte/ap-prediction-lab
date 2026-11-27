# Live API verification, 2026-11-27

First contact with the real public APIs from the owner's Mac. Read-only GET requests through
`ingestion/http.py` only. No credentials. Figures below come from the saved survey
(`data/raw/polymarket_smoke/listing_state.json`) and from probe scripts run that day.

## Why the first command looked frozen

The old adapter walked the whole Gamma listing in memory, printed nothing, and saved nothing until the
last page. The listing for one month is very large (below), so it ran about six minutes with no output
and then failed. No partial data existed afterwards: `data/` was empty.

## Confirmed behaviour (no longer assumptions)

| Item | Result |
|---|---|
| `/markets/keyset` response | `{"markets": [...], "next_cursor": "..."}` |
| Page size | Capped at 100 rows (requests for 500 or 1000 still return 100) |
| `closed`, `end_date_min`, `end_date_max` | Honoured. The adapter still checks every row against the window |
| Gamma row size | About 5.8 KB per market (descriptions, images). Stored samples are now slimmed |
| `/v2/trades` filter | `condition=<id>` honoured, 0 mismatching rows in 60,000 |
| Trades pagination | `pagination.next_cursor` plus `has_more`; 60 consecutive pages of 1,000 worked |
| Trade order | Newest first, so a cap on trades removes the oldest trades |
| `outcome_index` 999 | Appears in the unfiltered global feed (with empty `outcome`). In three condition-filtered markets every `token_id` matched the market's own `clobTokenIds`. The index is never trusted: `token_id` decides the outcome, and disagreements are counted in `normalize_stats.json` |
| Truncated condition ids | In the global feed some `condition_id` values end in a long run of zeros. Condition-filtered rows carry the full 66-character id. Rows whose id differs from the requested one are dropped and counted |

## Universe size (this is a design problem)

The one-month smoke window (closes 2026-09-01 to 2026-09-30) held at least **286,000** closed markets
when the run was stopped by hand at listing page 2,860, and the listing was not finished.

- Sports 239,593 (84%), crypto 23,228, esports 7,997, weather 7,967, everything else under 3,000 each.
- Duration: 181,125 longer than 7 days, 65,107 up to 7 days, 38,236 up to 24 hours, 1,532 up to 1 hour.
- All were two-outcome and `resolved`.
- Cost: about 0.74 MB per 100 markets, so about 2.1 GB downloaded for the part of the listing read.

A hash sample of "every closed market" therefore needs a listing of millions of rows for the 9-month research
window. That cannot fit the 5 GB budget, and the sample would be mostly sports markets.

## Wallet completeness

`taker_only=true` returns every fill exactly once (no duplicate keys, every token maps to its market) but
only the taker wallet. In three small markets, wallets seen only when maker rows are included:
36 of 60, 16 of 42 and 14 of 25. Transaction counts were identical (72/72, 69/69, 34/34), so the fills are
complete; the maker-side wallets are what is missing. Wallet-history strategies built on taker-only data
see only part of each wallet's activity. This is a limitation, not yet a decision.

## Still assumptions

- That Gamma lists every closed market in a window (checked by counts only).
- That `taker_only=true` is a clean subset of the all-rows feed (true in the three markets checked).
- Polygon RPC is not needed for anything found so far: the Data API already returns wallets and
  transaction hashes. It would only be requested to reconcile a specific discrepancy.

## Download budget

`data/download_ledger.json` now records bytes downloaded by every run, interrupted or not, and refuses to
start when the 5 GB budget is used up. After this session it holds about 2.2 GB, two entries marked as
estimates (the stopped run and the manual probes).
