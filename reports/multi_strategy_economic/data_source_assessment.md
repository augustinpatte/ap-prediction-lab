# Data source assessment

## Vike archive (in use)
Two category partitions for 2026-11-16 (politics, technology), 509 conditions, hashed in the registration. Personal non-commercial research licence. Free plan: 400 requests per UTC day, files newer than 14 days need a paid plan (not purchased). No event identity, no categories per market, change-only quotes, top of book only. End dates cost one request per condition.

## Hugging Face `trentmkelly/polymarket_historical_data` (assessed, NOT acquired)
Facts read from the public dataset card and file tree on 2026-12-01 (the API listing exceeded the fetch size limit, so per-file sizes were not obtained):

* **License:** declared `cc-by-4.0`. The README adds: "The CC BY 4.0 license applies to rights the maintainer is authorized to license. This is an independent research dataset."
* **Upstream terms:** not stated. The README does not mention Polymarket terms of service. Permitted research use of the upstream data is therefore NOT verified.
* **Size:** 52.9 GB total, 215,977,543 rows. This exceeds the 50 GB cumulative allowance by itself, so only a selective slice could ever be fetched, and only after per-file sizes are known.
* **Versions:** legacy V1 tables (`market_snapshots`, `order_book_depth`, `top_holders`) and independent V2 tables (`v2_*`, including `v2_market_outcomes` and `v2_resolutions` as separate tables; `v2_markets` under `lookups/`).
* **Coverage:** per-table date ranges are not stated on the card. The only dated statement: "The intentional legacy pause began 2026-11-13T14:01:23Z." The owner's recollection of November 13 to 15 coverage is therefore unverified.
* **Timestamps:** V2 "UTC nanoseconds", with "collector receipt/availability times for causal strategies"; which column is which is not named on the card (a schema file exists and was not opened).
* **Transport:** files resolve at `https://huggingface.co/datasets/trentmkelly/polymarket_historical_data/resolve/main/<path>`, Xet-backed storage; redirect hosts were not observed because nothing was downloaded. Gating not stated.

**Decision.** (1) Any coverage between 2026-10-01 and 2026-11-15 lies in the protected V2 final window; `holdout_guard.py` refuses it for evaluation and no outcome table was opened. (2) Upstream data terms are unconfirmed. (3) Size and file sizes are unknown. A narrow read-only redirect validator (`hf_guard.py`) is prepared and tested but is NOT wired into the HTTP allowlist; the allowlist is unchanged. Next step if the owner wants it: obtain per-file sizes through one small metadata request, confirm the upstream terms with the maintainer, and look for admissible dates after 2026-11-15 (the card reports a pause from 2026-11-13, so later coverage may not exist).

## Polygon RPC (Alchemy free tier)
See `blockchain_access_audit.json` and `settlement_capacity.json`: archive depth works, `eth_getLogs` limited to 10 blocks, 1.5 s blocks, 100 percent success over the audited calls, no throttling observed, receipts for recent and 11-day-old resolutions available.

## Historical fee evidence
None obtainable for the archive day. Fees remain an assumed per-category schedule with 0x, 1x and 2x sensitivity, identical for every strategy.
