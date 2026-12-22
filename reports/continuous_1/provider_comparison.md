# Data providers: what about USD 30 a month buys

Read on 2026-12-22 from the public pages linked below. Nothing was bought, no account was created or changed, and no data
request was made. Prices and limits are what the pages say, not what was tested.

## Recommendation: do not buy anything now

1. **No provider found at USD 30 or less documents a continuous full order-book stream for the whole non-sport universe.**
2. **Vike Starter cannot do it.** Its stream has trades, positions, resolutions, new markets and "price moves" (only when the
   mid price moves at least 5 cents within 300 s). It has no order-book channel. Books must be polled, inside 50,000 requests a
   month. It records about 7,400 markets, sports included, not every market.
3. **Vike Starter may not be on sale.** Every paid plan is labelled "Opens soon", with no date. The only button gives a free key.
4. **The unknown that matters is freshness.** Vike does not say how long after an event a REST request can return it. The
   replay rules reject a quote older than 60 s. If REST data lags more than that, polling cannot support live decisions at all.

Free next steps, each needing your approval: (a) a small hand-started measurement of that delay with a free key;
(b) ask Vike when Starter opens, whether it includes live order books, and whether REST data is real time.

## Vike

| Item | What the pages say |
|---|---|
| Price | Starter USD 29 a month or USD 290 a year, VAT added at checkout (merchant: Creem). With 20% French VAT (assumption) USD 34.80, above about USD 30 |
| Renewal and cancellation | Renews until cancelled; cancel any time, access stays to the end of the period. Refund within 14 days only if not used beyond free limits |
| Free trial | None stated. Free sample files; 50 requests a day without a key |
| Requests | Free: 400 a day, 100 a minute. Starter: 50,000 a month, 200 a minute, 25,000 an hour. Failed requests do not count |
| Stream | Starter: 1 connection, 100 subscriptions, up to 200 market ids per filter, an empty filter matches everything. None on Free |
| Stream content | pm.trades, pm.positions, pm.resolutions, pm.price_moves, pm.new_markets (with token ids). No order book |
| Recovery | Resume by cursor up to 3 days; at-least-once, deduplicate on event_id; server ping every 15 s; no sequence numbers |
| Books (REST) | /events: up to 100 tokens, 24 h, 50,000 rows a page, snapshots and changes with best bid and ask. /orderbook: one token, 25 levels |
| Market list | At most 100 a page; category and tags need one request per market |
| Coverage | About 7,400 markets since 2026-11-05 (lifetime-volume set, crypto up/down, busiest 6,000 by 24 h volume). New market joins about 2 minutes after it trades. Gaps of 30 s or more are listed |
| Fees | No fee data |
| Latency | Not stated |
| Licence | Personal, non-commercial, research included; keep data as long as you like; no bulk redistribution; 100 rows per publication with credit |
| History change | Since 2026-12-20 the free plan reads only the last 30 days of trades, events, books and prices (403 before). Paid plans: full history |

Sources: https://vike.io/pricing , https://vike.io/data/api , https://vike.io/data/changelog , https://vike.io/data/licensing ,
https://vike.io/terms , https://vike.io/data/polymarket/ai , https://vike.io/data/polymarket/historical-data

## Other providers

| Provider | Price a month | Live stream | Order-book depth | Fits the need? |
|---|---|---|---|---|
| pmxt Starter | USD 29.99 | 20 WebSocket streams, 250,000 credits, 0.1 credit a message | yes (watchOrderBook) | No: see the credit arithmetic in sizing.md. "Message" is not defined, behaviour at the limit not stated, terms forbid building a database without written permission, no refunds |
| Resolved Markets | USD 17 (Pro), 49 (Scale) | Pro: one connection, one coin; Scale: 5 connections | 2 s snapshots | Pro is crypto only; Scale is above budget |
| PolyOrderbooks | USD 19 to 49 | history, crypto only | yes, crypto | No |
| Predexon | USD 49 (Dev) | WebSocket on paid plans; 3-day trial | not verified | Above budget |
| Marketlens | free, USD 39 (Pro) | not stated | historical L2 since 2026-03 | Above budget for live use |
| PMData | free, USD 49 | none (daily files) | historical | No live data |
| Telonex | 5 free files, USD 99 | none read | historical files | No |
| Qelso (ex PolymarketData) | from USD 49 | not verified | not verified | Above budget |
| Bitquery Personal | USD 29 | no streaming on that plan | not stated | No |
| PolyBacktest | from USD 69.90 | not verified | not verified | Above budget |
| Dome | shut down 2026-04-28 | | | |

Polynode and Radion pages could not be read and are not assessed. None of the above was tested.

Sources: https://pmxt.dev/pricing , https://pmxt.dev/terms , https://pmxt.dev/docs/api-reference/watch-all-order-books ,
https://resolvedmarkets.com/docs/billing.md , https://polyorderbooks.com/pricing , https://predexon.com/pricing ,
https://marketlens.trade , https://pmdata.dev/pricing , https://telonex.io/ , https://polymarketdata.co/ ,
https://bitquery.io/pricing , https://docs.polybacktest.com/rate-limits

## Official Polymarket interfaces

The documentation describes a public market WebSocket (book, price_change, last_trade_price, best_bid_ask, new_market,
market_resolved) and REST limits far above what this project needs. No sequence numbers or connection limit are documented.
**This route stays closed.** The project's own earlier reading is that the terms (section 4.2) bar automated access including
the API, so permission is not established; your standing rule keeps direct collection off; and secondary news sources report a
French blocking order of July 2026. The documentation pages could not be re-read today (certificate error, not worked around),
so this rests on search results and the repository's earlier record.

## What the request and storage arithmetic says

See [sizing.md](sizing.md). In short: a continuous full stream of 500 markets is about 1.2 billion rows a month. Polling is only
possible as samples, for example one look at 2,000 markets about every 40 minutes, and the project's download ceiling binds
before the request allowance does.

Contains aggregates derived from data (c) Vike (vike.io).
