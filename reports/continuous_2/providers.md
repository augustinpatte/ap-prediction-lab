# Data providers: second pass

Public pages read on 2026-12-22. Nothing was bought, no account was created, and no data request was made to any provider except the
Vike pilot. Prices and limits are what the pages say; only Vike's delay was measured. Arithmetic: [capacity.md](capacity.md).

## Short answer

No provider was found that, at USD 50 a month or less and on sale today, documents current full books for the non-sport universe
with terms that clearly cover this research.

| Provider | Price a month | On sale | Live books | Reach at this price | Terms for research | Verdict |
|---|---|---|---|---|---|---|
| Vike Starter | 29 (34.80 with 20% VAT, assumed) | **No, "Opens soon"** | by polling only, 100 books a request; no book stream | about 7,400 recorded markets, sports included | personal, non-commercial, research included | cannot be bought |
| Vike Requests | 49 (58.80) | **No, "Opens soon"** | same, 150,000 requests | same | same | cannot be bought, above 50 with VAT |
| Predexon Dev | 49 (58.80) | yes | WebSocket book channel in the docs; **the pricing page does not list it** | 100 "items" in total; all markets at once needs the USD 249 plan | dated 2025-01, silent on research and storage | **best lead, unconfirmed** |
| Predexon Free | 0 | yes | REST book history only, one book a request, 1 a second | coverage not stated | same | possible free delay test |
| Resolved Markets Scale | 49 | yes | one WebSocket per crypto coin; REST one market a request | 184 recurring series, not all markets | none stated in its llms.txt | no: coverage |
| pmxt Starter | 29.99 | yes | whole-venue book stream, filter by venue only | 250,000 credits, 0.1 a message | terms bar automated access and building a database without written permission | no |
| PolymarketData (moving to Qelso) | 49 | yes | history, one market a request | 100 units a minute | not read (PDF on another host) | no: no batch, delay not stated |
| Marketlens Pro | 39 | yes | history only | | not read | no |
| PolyOrderbooks | 19 to 49 | yes | history, crypto (and possibly sports) | | not read | no |
| PolyRouter | 0 (open beta) | yes | REST endpoint, batch not documented | 100 requests a minute | none stated | no: nothing to rely on |
| FinFeedAPI | 64 and up | yes | WebSocket top of book only | | not stated | no |
| Oddpool | 30 | **No new subscriptions** | | | | no |
| Polynode | | **Shut down 2026-12-20** | | | | gone |

Two of these services closed or stopped selling this month, and Dome closed in April. Paying more than one month ahead is a bad idea.

Sources: https://vike.io/pricing , https://vike.io/data/api , https://vike.io/data/changelog , https://predexon.com/pricing ,
https://docs.predexon.com/websocket/orderbook.md , https://docs.predexon.com/rate-limits.md , https://predexon.com/terms ,
https://resolvedmarkets.com/llms.txt , https://pmxt.dev/pricing , https://pmxt.dev/terms , https://polymarketdata.co/ ,
https://polyorderbooks.com/ , https://marketlens.trade/ , https://docs.polyrouter.io/ ,
https://www.finfeedapi.com/products/prediction-markets-api , https://oddpool.com/pricing , https://polynode.dev/pricing

## Predexon: what would have to be true

Ask these before paying anything. None is established today.

1. Is the Polymarket order book channel included in the USD 49 Dev plan?
2. Does one "item" mean one market (both outcomes), so that 100 items are 100 markets?
3. May subscriptions be changed during a connection, as markets enter and leave model windows?
4. Are all Polymarket markets carried, and are gaps marked?
5. May a private, non-commercial research project store the data, and publish aggregates?
6. On what basis does Predexon redistribute Polymarket data?
7. Is VAT added for a French customer?

A USD 49 plan is over the indicative USD 30 budget, and over USD 50 if VAT is added. Using it also needs a new network module (a
WebSocket client for one more host), which is an owner decision like the one for `ingestion/ws.py`.

## Official Polymarket interfaces

**Stays closed. Nothing was requested from them.**

* `docs.polymarket.com` and `polymarket.com/tos` could not be read: the fetch tool reported an expired certificate. This was not
  worked around, so **every point below is second hand**.
* Search results describe a public market WebSocket without authentication, and a batch `/books` endpoint. An unofficial copy of the
  docs states `/book` 1,500 and `/books` 500 requests per 10 s, no connection limit on `/ws/market`, and no subscription limit.
  `/books` is a POST: the project's REST client sends GET only, so using it would need a rule change.
* Search excerpts of the Terms of Use (effective 2026-08-11) say scraping tools are prohibited, API access is restricted for
  professional capital-markets entities, and users in restricted jurisdictions may use content features only.
* **France:** the gambling regulator ordered internet providers to block polymarket.com on 2026-07-16
  (https://anj.fr/promotion-illegal-gambling-services-blocking-polymarket-website). The notice names the website, not the API. You are
  in France, and the project rule is never to route around a block.
* No formal process for obtaining collection permission was found. The only route is a written request. A draft is in
  [permission_request_draft.md](permission_request_draft.md). It has not been sent, and no contact address was verified.
