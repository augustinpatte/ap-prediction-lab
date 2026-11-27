# Automated trading feasibility study (documentation only)

Read on 2026-11-27 from the official documentation. Nothing here was verified by calling a trading,
authenticated or order-preview endpoint. No credentials, funded wallet or signing key was requested or used.
Items marked **not found** or **not read** were not established. Documentation can change: re-read before
relying on any number.

Polymarket International and Polymarket US are **distinct systems** (different hosts, auth, fee formulas,
regulators, data). Nothing is assumed to transfer between them.

## 1. Side by side

| Topic | Polymarket International | Polymarket US |
|---|---|---|
| Docs | docs.polymarket.com | docs.polymarket.us |
| REST hosts | CLOB `clob.polymarket.com`, Gamma, Data API, Relayer | `api.polymarket.us`, public data on `gateway.polymarket.us` |
| Official SDKs | TypeScript `@polymarket/client`, Python `polymarket-client` | Python `polymarket-us` (MIT, Python 3.10+), TypeScript |
| Order types | Limit GTC and GTD (GTD needs at least 3 minutes to expiry); market orders as FAK (FOK also listed); post-only flag; batch up to 15 orders per request | `ORDER_TYPE_LIMIT` (needs price) and `ORDER_TYPE_MARKET`; time in force DAY, GTC, GTD, IOC, FOK; `participateDontInitiate` (maker only); batch create, cancel, modify up to 20 |
| Order management | get order, list open orders, cancel one, many, by market, all; heartbeat (every 5 s, cancel-all queued after 10 s without one) | list, retrieve, cancel, modify, cancel_all, preview, close_position; batch results do not confirm each outcome (follow order update events) |
| Positions | Data API "positions for a user or market" exists (page not read); balance and allowance endpoint **not found** | `portfolio.positions()`, `portfolio.activities()`, `account.balances()` |
| Authentication (described only) | L1: wallet signs an EIP-712 message to derive API key, secret, passphrase. L2: HMAC-SHA256 request signing. Orders are separately EIP-712 signed. Signature types: EOA, proxy, Safe, deposit wallet | Ed25519 request signing with a key generated at the developer page; timestamp must be within 30 s of server time |
| Market data without login | Gamma, Data API, CLOB `/prices-history`, `/book` and the market WebSocket channel are public | `gateway.polymarket.us` price history, book and best bid/offer declare no security scheme; WebSockets need an API key |
| Streams | Public market channel (`book`, `price_change`, `last_trade_price`, ...), authenticated user channel, public sports channel | `ws/markets` and `ws/private`, both listed as API-key authenticated |
| Rate limits | IP based, throttled (queued) rather than rejected. Per 10 s: `/prices-history` 1,000; `/book` 1,500; Gamma `/events` 500; Gamma `/markets` 300; Data `/v2/trades` 300. Trading endpoints: per-signer token buckets (standard tier 40 orders/s burst 60, cancel 80/s burst 120). The page says enforcement start would be announced; its state is **not confirmed** | 25 requests/s general retail limit, 429 on exceed; public price history cited as 20 requests/s/IP; higher limits by email |
| Fees | `fee = shares x rate x p x (1 - p)`, taker only, makers pay 0. Rates by category (crypto 0.01, short-term BTC 0.05, sports 0.05, finance 0.05, tech 0.05, elections 0.05, other politics 0.01, economics 0.01, culture 0.01, weather 0.01, geopolitics 0, other 0.05) | `fee = theta x shares x p x (1 - p)`; API taker theta flat 0.0695; maker rebates by tier; a 70% taker rebate for API traders is advertised from 2026-11-21 to 2026-12-31 |
| Eligibility | Not found beyond geography | KYC with identity and SSN, federal AML rules; some markets bar people connected to the event |
| Geography | `GET polymarket.com/api/geoblock` returns blocked, country, region. Fully blocked: IR, SY, CU, KP and some UA regions. **United States: close-only** (frontend and API) | No jurisdiction list found in the pages read |
| Regulation and settlement | Not stated in the pages read | "CFTC-regulated exchange", cleared by Polymarket Clearing, winners settle at 1.00, rules per market, alternative settlement terms possible |
| Automated trading | No bot ban found in pages read (terms of service not read) | Orders carry `manualOrderIndicator` with an AUTOMATIC value; automated systems are pointed to support for limits; market maker incentives page exists (not read) |
| Historical data | `/prices-history` (GET): `interval`, `fidelity` in minutes, `startTs`, `endTs`; **not documented**: window limit and whether prices are trade-derived or mid. A batch POST variant exists (up to 20 tokens), not used here | Price history is "book-derived Yes and No display prices" (best ask based long price, one minus best bid short price), custom ranges intended for windows up to 24 hours |
| Participant data | Data API trades expose a proxy wallet per trade (taker only in our use; maker side is not in the taker-only feed) | **No public participant or wallet data found.** Time and Sales CSV has time, symbol, price, quantity only. Authenticated trade feeds show only the caller's own trades; trade messages show maker/taker side and intent but no identity in the example |

## 2. Facts that changed or conflict (worth knowing)

- The fee schedule read today differs from the schedule saved in `config/execution.yaml` on 2026-11-26
  (for example crypto 0.07 there versus 0.01 or 0.05 now). The page gives no effective dates. Every economic
  statement in this project therefore carries a fee multiplier grid of 0, 1 and 2.
- The International docs state different cancel batch sizes on two pages (3,000 versus 1,000). Unresolved.
- The market details page lists a `feeSchedule.exponent` that the fee page formula does not show. Unreconciled.
- The International geoblock page lists KP in both the blocked and close-only tables.

## 3. What an automated system would need (not built, not requested)

International: a wallet-signed API key, funded collateral (pUSD), allowances, heartbeats for resting orders, and
a location that is not blocked or close-only. US: a KYC-verified account and an Ed25519 key. Both need real
money and identity or wallet credentials. **None of that is in scope.** V2 contains only a simulated executor
(`execution.yaml` `mode: simulated` is enforced by the config schema).

## 4. Is international research relevant to US markets?

Not assumable. Reasons, all from the documents above:

1. **Different markets.** The US list named in the docs covers sports, weather, crypto, gold and silver, oil
   and gas, plus politics. Most of the international sample is sports and crypto too, but contract wording,
   settlement sources and clearing differ.
2. **Different participants and fees.** Different fee formula (0.0695 theta versus category rates) and a
   KYC-only, regulated user base. A calibration pattern created by international participants, bots or fee
   structure is not evidence about US prices.
3. **Different price semantics.** US history is built from the book (ask and bid based display prices);
   international history semantics are undocumented (assumed trade-derived). Calibration tables built from one
   are not comparable to the other.
4. **No wallet transparency in the US.** No public wallet or participant identifiers were found, so the
   wallet engine (abnormal wallet activity) cannot be replicated on US data at all. If that engine ever
   shows anything, it describes international behaviour only.
5. **Legal access.** The International API is close-only for the United States. Using an international signal
   to trade there is outside this project and outside its safety rules.
6. **Transfer test.** Only a US-specific dataset collected through the public, unauthenticated
   `gateway.polymarket.us` price-history endpoint could test whether a calibration finding also appears in
   US prices. That host is not on the allowlist today. Adding it needs the owner's decision, a new
   pre-registration and a new dataset.

## 5. Sources

International: docs.polymarket.com `trading/place-orders`, `api-reference/geoblock`, `trading/manage-orders`,
`trading/fees`, `market-data/realtime-data`, `market-data/market-details`, `api-reference/rate-limits`,
`api-reference/trading-rate-limits`, `api-reference/markets/get-prices-history`,
`api-reference/markets/get-batch-prices-history`, `getting-started/api`.
US: docs.polymarket.us `llms.txt`, `fees`, `api-reference/rate-limits`, `api-reference/orders/create-order`,
`api-reference/websocket/overview`, `api-reference/price-history/get-price-history`,
`learn/trading/access-and-limits/trading-restrictions`, `learn/markets/contract-settlement`,
`learn/markets/market-resolution`, `trader-guide/reporting`, `faqs/execution-tape`, and the
`Polymarket/polymarket-us-python` README.
