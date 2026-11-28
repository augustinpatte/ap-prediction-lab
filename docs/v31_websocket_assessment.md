# WebSocket assessment (V3.1, 2026-11-27)

**Decision: appropriate for the research question, NOT implemented. Blocked by the owner rule in CLAUDE.md.**

## What the official documentation says (docs.polymarket.com, read 2026-11-27)
- Public market channel: `wss://ws-subscriptions-clob.polymarket.com/ws/market`. No authentication for market data. The authenticated user channel (own orders and fills) is a different channel and is never to be used here.
- Subscribe with a list of token ids; an initial book snapshot is sent unless disabled. Event types: `book`, `price_change`, `last_trade_price`, `tick_size_change`, and (opt-in) `best_bid_ask`, `new_market`, `market_resolved`.
- Messages carry the exchange `timestamp` in milliseconds and a content `hash`. The client must send `PING` about every 10 seconds; the server answers `PONG`.
- NOT documented: any per-stream sequence number. Gaps therefore cannot be detected by counting messages.

## What it would improve over 30 second REST polling
- Event-level book changes and trades with millisecond exchange timestamps (the REST book gives only the time of its last change, and a poll collapses any number of changes into one observation).
- Lower observation latency and no missed intermediate quotes while connected.

## What it would not fix
- No history before the connection. Gaps while disconnected (a reconnect must be followed by a REST book to re-anchor).
- No sequence numbers: gap detection is indirect (stated best bid/ask versus reconstruction, heartbeat silence, reconnect), always followed by REST reconciliation.
- Historical datasets (A, A2, B, B2) remain without any receipt time.

## Why nothing was built
CLAUDE.md (Safety): "No WebSocket client: live market data is REST polling via http.py" and "exactly one more network module, ingestion/rpc.py". Adding a WebSocket client is a change to a rule marked never negotiable, and only the owner can change it. What was built is the part that needs no socket: `src/appl/v31/stream.py` (duplicates, out-of-order messages, heartbeat silence, change-before-snapshot, best-quote disagreement, REST reconciliation), tested with synthetic messages. It is not evidence about the live stream.

## If the owner decides to allow it
Suggested replacement for the CLAUDE.md line, to be edited by the owner:

> Owner decision (date): one additional read-only network module, `ingestion/ws.py`, may connect ONLY to `wss://ws-subscriptions-clob.polymarket.com/ws/market`, subscribe ONLY to public token ids, send ONLY subscribe, unsubscribe and PING messages, never use the user channel, any credential or any other host, and run only in the foreground started by hand. A test must prove that it refuses every other host, channel and message type.

Then Claude Code would add the module, its refusal tests, a recorder that persists every message with local wall and monotonic receipt times, reconnect plus REST re-anchoring using `v31/stream.py`, and a bounded `--minutes` run. Budget impact would be measured on a 10 minute run before any longer one.
