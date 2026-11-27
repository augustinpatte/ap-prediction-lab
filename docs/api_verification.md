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

## V2 additions, 2026-11-27 (live probes through `ingestion/http.py`, GET only)

| Item | Result |
|---|---|
| `GET clob /prices-history`, `interval=max&fidelity=1440` | Whole market life, about one point per day (113 points for a 108-day market). Works for closed markets |
| Same with `fidelity=60` and `interval=max` | Empty for closed markets. Fine grids need `startTs` and `endTs` |
| Window size with `startTs`/`endTs`, `fidelity=60` | 1, 3, 7 and 14 day windows worked. 30 and 90 day windows returned HTTP 400. Fidelity 1, 5, 15, 60, 360 all worked inside a 7 day window |
| Grid shape | Filled at every interval (167 points for a 7 day window at fidelity 60; 10,056 at fidelity 1), so a flat run means "no price change", not "no trade" |
| Complement | In four markets the NO token history equalled 1 minus the YES history at the sampled points (assumption in general; a separate check is run in the V2 campaign) |
| Price meaning | Not documented (trade-derived versus midpoint). Labelled an assumption wherever it matters |
| `GET gamma /events/keyset` | Honours `closed`, `end_date_min`, `end_date_max`, `tag_slug`, `limit`. Default order is ascending event id. About 60 KB per event because markets are nested. `volume` ordering is accepted but is never used for selection |
| Documented rate limits (docs, not measured) | `/prices-history` 1,000 requests per 10 s, Gamma `/events` 500 per 10 s, `/v2/trades` 300 per 10 s. The project paces itself at 12 requests per second in total |
| `POST /batch-prices-history` | Documented (up to 20 tokens). It is a read-only POST, but the permanent rule is GET only, so it is NOT used. It would need an explicit decision from the owner |

## V3 additions, 2026-11-27 (live probes through `ingestion/http.py` and `ingestion/rpc.py`)

Source of the numbers: `data/derived/*.json` and `reports/v3/*.json` (generated), plus the notes below recorded from probe
output. Endpoint behaviour is labelled VERIFIED (observed live) or ASSUMPTION.

| Item | Result |
|---|---|
| `/v2/trades?taker_only=false` | VERIFIED: returns taker AND maker rows. In 30 whole markets: 35,071 rows against 14,058 taker rows (2.49x). The taker feed is an exact sub-multiset of the all-rows feed (0 unmatched taker rows). |
| Role of a row | VERIFIED: the API exposes NO role field, NO per-fill id, NO log index and NO block number. Role is recovered by multiset matching of the two feeds. |
| Per-transaction balance | VERIFIED on 14,058 transactions: the taker size equals the summed maker size (direct opposite-side match plus complementary mint/merge match) in 13,722; 336 do not balance within 0.1% (worst relative error 16.7%). Cause not established (fees, rounding, rows beyond the cap are candidates). |
| Volume double counting | VERIFIED: summing every row counts volume 2.0x. Volume must be counted from taker rows only. |
| Wallets missed by taker-only data | VERIFIED: 19.7% of the wallets seen in these 30 markets appear only as makers. |
| `user=` history | VERIFIED: `start=1` returns history from the beginning, newest first, 1,000 per page. Heavy wallets produce 3,000 trades in 1 hour to 5 weeks (median 36 days). |
| `/v2/activity`, `/v2/positions` | VERIFIED to exist and answer to GET. Activity has SPLIT, MERGE, REDEEM, CONVERSION, YIELD, MAKER_REBATE, TAKER_REBATE. Positions give a per-token realized P&L whose convention is undocumented (ASSUMPTION). |
| Profile fields | The feed returns name, pseudonym, bio and images with every trade. They are discarded at download and never stored. |
| `/book` list order | VERIFIED CONTRADICTION: the documentation says bids descending and asks ascending. The live service returned bids ASCENDING and asks DESCENDING (best price last). The code never relies on list order. |
| `/book` timestamp | VERIFIED: a string of Unix milliseconds. Tick size and minimum order size (5 shares) are in the payload. |
| `/time` | VERIFIED: integer seconds (1 s resolution), so clock offset is known to about 0.5 s plus half the round trip. |
| Data API `timestamp` | VERIFIED on 3 recent transactions: equals the block timestamp (1 s resolution). |
| Exchange contract | VERIFIED on 3 recent receipts: `to` = `0xE111180000d2663C0091e4f400237545B87B996B`, the "CTF Exchange" address in docs.polymarket.com/resources/contracts. |
| Event layout | VERIFIED on those receipts: keccak256 of `OrderFilled(bytes32,address,address,uint8,uint256,uint256,uint256,uint256,bytes32,bytes32)`, `OrdersMatched(bytes32,address,uint8,uint256,uint256,uint256)` and `FeeCharged(address,uint256)` equal the topic0 seen in real logs. The older 8-field OrderFilled layout did not appear. In one transaction the OrdersMatched amounts (2.000000 and 5.000000) equal the API taker row (5 shares at 0.40) and the taker wallet equals the indexed taker. |
| Historical exchange versions | NOT VERIFIED. The documentation lists current addresses only. A May 2026 transaction returned no receipt from the free node (pruned). Reconciling older periods needs an archive-capable endpoint. |
| Free RPC endpoints | Two keyless endpoints failed the TLS handshake from this Mac, a third answered for a few receipts then returned 410. See `docs/polygon_rpc_setup.md`. Chain reconciliation at scale is BLOCKED until the owner supplies a personal free endpoint. |
| Rate limits (docs) | Data API v2: 300 per 10 s on `/v2/trades`, 200 on activity and positions. CLOB `/book` 1,500 per 10 s. Gamma `/events` returned HTTP 429 at 8 requests per second during A2 listing; 3 per second was clean. |
| Protocol V2 | docs: phase 1 trading started 2026-11-23 for some short-dated crypto and weather markets; existing markets keep their contracts. |
