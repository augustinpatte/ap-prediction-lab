"""Inventory of every active data source, endpoint and research field (V3.1).

Each field carries: source endpoint, authoritative definition (document read, or 'undocumented'), type and unit, timestamp semantics,
historical coverage, pagination, missing-value behaviour, update frequency, known anomalies, whether it is OBSERVED or INFERRED, and
whether its historical availability can be established. `evidence` points to a probe id (data/derived/v31/*.json) or a documented page.
Statements marked ASSUMPTION are not established facts. Nothing here is typed from memory of live numbers: numeric evidence is read
from the probe result files by reports.py and attached under `measured`."""
from __future__ import annotations

DOCS = "docs.polymarket.com (read 2026-11-27)"

ENDPOINTS = [
    {"id": "gamma_markets", "host": "gamma-api.polymarket.com", "path": "/markets, /markets/keyset, /events, /events/keyset", "method": "GET", "used_for": "market and event metadata, listings, live status",
     "pagination": "limit capped at 100; offset or keyset cursor; keyset recommended for stable walks", "rate_limit": "documented, paced by the client at 4 to 12 requests per second",
     "update_frequency": "continuous (fields recomputed server-side; updatedAt per row)", "evidence": ["gamma_market_fields"]},
    {"id": "data_trades", "host": "data-api.polymarket.com", "path": "/v2/trades", "method": "GET", "used_for": "public fills (taker rows by default, maker rows with taker_only=false)",
     "pagination": "keyset cursor on (block_timestamp, sequence_id), page size up to 1000; start/end windows honoured on the user shape only; condition and event shapes serve a fixed three-year window",
     "rate_limit": "429 with Retry-After for heavy queries, per-client allowance", "update_frequency": "ingestion lag bounded by /v2/status watermark; see measured delay", "evidence": ["trade_feed_receipt_delay", "wallet_trade_pagination", "data_status"]},
    {"id": "data_activity", "host": "data-api.polymarket.com", "path": "/v2/activity", "method": "GET", "used_for": "non-trade wallet activity (split, merge, redeem, conversion, rewards, rebates)",
     "pagination": "keyset cursor, DESC default or ASC; type filter; deposits and withdrawals opt-in", "update_frequency": "feed lag per /v2/status", "evidence": ["activity_positions_shape"]},
    {"id": "data_positions", "host": "data-api.polymarket.com", "path": "/v2/positions", "method": "GET", "used_for": "per-wallet open and closed positions with the API's own realized P&L",
     "pagination": "keyset on the active sort key; start/end bound last_event_at", "update_frequency": "per /v2/status", "evidence": ["activity_positions_shape"]},
    {"id": "data_resolutions", "host": "data-api.polymarket.com", "path": "/v2/resolutions", "method": "GET", "used_for": "resolution lifecycle timing (proposal, dispute, resolved_at)",
     "pagination": "non-paginated rows per condition", "update_frequency": "event-driven", "evidence": ["resolution_lag"]},
    {"id": "data_status", "host": "data-api.polymarket.com", "path": "/v2/status", "method": "GET", "used_for": "serving watermark and per-stream ingestion cursors", "update_frequency": "seconds", "evidence": ["data_status"]},
    {"id": "clob_book", "host": "clob.polymarket.com", "path": "/book", "method": "GET", "used_for": "order book of one outcome token",
     "pagination": "none (whole book)", "update_frequency": "on request; book `timestamp` is the time of the last book change, not of the request", "evidence": ["orderbook_s2"]},
    {"id": "clob_quotes", "host": "clob.polymarket.com", "path": "/midpoint, /spread, /price, /last-trade-price, /tick-size", "method": "GET", "used_for": "cross-checks of recorded books", "evidence": ["orderbook_s2"]},
    {"id": "clob_prices_history", "host": "clob.polymarket.com", "path": "/prices-history", "method": "GET", "used_for": "historical price series per token",
     "pagination": "none; windows via startTs/endTs; fine grids limited to short windows (about 14 days)", "evidence": ["orderbook_s2"]},
    {"id": "clob_time", "host": "clob.polymarket.com", "path": "/time", "method": "GET", "used_for": "server clock", "update_frequency": "1 s resolution (integer seconds)", "evidence": ["clock_clob_time"]},
    {"id": "polygon_rpc", "host": "POLYGON_RPC_URL (owner configured)", "path": "eth_blockNumber, eth_getLogs, eth_getBlockByNumber, eth_getTransactionReceipt", "method": "POST (JSON-RPC)",
     "used_for": "on-chain reconciliation", "pagination": "provider-specific block range caps", "rate_limit": "provider-specific; keyless public endpoint measured: refused after <<chain_calls>> calls", "evidence": ["chain_campaign"]},
    {"id": "ws_market", "host": "ws-subscriptions-clob.polymarket.com", "path": "/ws/market (WebSocket)", "method": "NOT IMPLEMENTED", "used_for": "event-level book updates",
     "note": "public and unauthenticated per documentation; blocked by the owner rule in CLAUDE.md until amended; see docs/v31_websocket_assessment.md"},
]

F = lambda **kw: kw

FIELDS = [
    F(field="market creation time", endpoint="gamma /markets createdAt, startDate", definition="undocumented beyond the field name; createdAt is a timestamptz string with microseconds, startDate is when trading is scheduled to open (ASSUMPTION)",
      type="ISO-8601 string, UTC", timestamp_semantics="wall time of record creation or scheduled open; not an order-book event", coverage="all listed markets", pagination="see gamma_markets",
      missing="populated on 100 percent of live rows in the probe", update="static after creation", anomalies="startDate can precede the first order; createdAt can follow startDate by seconds", kind="OBSERVED", historical_availability="yes, stored with the listing"),
    F(field="scheduled market end", endpoint="gamma /markets endDate (market) and endDate (event)", definition="the date the market is expected to end; NOT the moment trading stops (ASSUMPTION confirmed by data: stored closed time differs from it by days)",
      type="ISO-8601 string, UTC; some rows date-only", timestamp_semantics="schedule, can be edited", coverage="all", missing="populated on 100 percent of live rows", update="can change", anomalies="closedTime minus endDate has 10th percentile <<closed_minus_end_p10_days>> days and 99th <<closed_minus_end_p99_days>> days in <<res_n>> sampled markets", kind="OBSERVED", historical_availability="as stored at listing time only; later edits not observable"),
    F(field="actual trading closure", endpoint="gamma acceptingOrders and acceptingOrdersTimestamp (live only)", definition="flag that the market accepts orders now; the timestamp of its last change",
      type="bool and timestamp", timestamp_semantics="state change time", coverage="LIVE markets only", missing="closedTime absent on live markets", update="continuous", anomalies="no historical series of the flag exists in any endpoint used",
      kind="OBSERVED live, NOT AVAILABLE historically", historical_availability="NO: cannot establish that a historical market was accepting orders at a past instant (execution must stay UNVERIFIED)"),
    F(field="resolution time", endpoint="data /v2/resolutions resolved_at, status, was_disputed", definition="resolution lifecycle: initialized, posed, proposed, challenged, reproposed, disputed, resolved",
      type="ISO or unix seconds (the API mixes both: parser accepts either)", timestamp_semantics="time the resolution reached the stated status", coverage="resolved conditions", missing="resolved_at absent until resolved",
      update="event-driven", anomalies="resolved_at came <<res_lag_p10>> s to <<res_lag_p99>> s after the stored closed time (10th to 99th percentile of <<res_n>> markets); <<res_disputed>> disputed", kind="OBSERVED", historical_availability="yes for resolved markets"),
    F(field="closed time (stored closed_ts)", endpoint="gamma /markets closedTime", definition="undocumented; the data shows it equals the resolution record's last_update_timestamp in a minority of markets and precedes resolved_at by minutes",
      type="timestamptz string", timestamp_semantics="market closure marker, NOT trading stop and NOT final outcome availability", coverage="closed markets", missing="absent on live markets", update="set at closure", anomalies="see chronology.py", kind="OBSERVED", historical_availability="yes"),
    F(field="settlement time", endpoint="data /v2/activity type REDEEM (timestamp); on-chain PayoutRedemption", definition="when a holder redeemed; payout becomes possible after resolution", type="unix seconds",
      timestamp_semantics="redemption is optional and holder-timed: it is NOT the settlement time of the market", coverage="per wallet", missing="losing tokens may never be redeemed", update="event-driven", anomalies="losers need no redemption for the position to be economically over",
      kind="OBSERVED (redemption) / INFERRED (settlement)", historical_availability="redemption yes; economic settlement time = resolved_at (inferred)"),
    F(field="last traded price", endpoint="clob /book last_trade_price; clob /last-trade-price; gamma lastTradePrice", definition="price of the most recent trade of the token", type="decimal string, USDC per share (0 to 1)",
      timestamp_semantics="time of last trade not provided in /book", coverage="live", missing="documented default 0.5 with empty side when none (ASSUMPTION: do not read 0.5 as a trade)", update="per trade",
      anomalies="the /last-trade-price endpoint equalled the book field in <<ob_lasttrade_eq>> of probed markets (different instants)", kind="OBSERVED", historical_availability="no (only live)"),
    F(field="midpoint price", endpoint="clob /midpoint; derived from /book", definition="average of best bid and best ask (docs)", type="decimal string", timestamp_semantics="instant of the request", coverage="live", missing="undefined for one-sided books",
      update="on request", anomalies="endpoint equalled the book midpoint within half a tick in <<ob_mid_eq>> of probed markets", kind="OBSERVED / DERIVED", historical_availability="no (only if recorded)"),
    F(field="best bid, best ask", endpoint="clob /book (authoritative); gamma bestBid and bestAsk (separate snapshot)", definition="highest bid and lowest ask of the token's own book", type="decimal string",
      timestamp_semantics="book `timestamp` (ms) is the time of the LAST CHANGE of the book, so a quiet book looks old; it is not a fetch-latency measure", coverage="live", missing="empty or one-sided books (<<ob_one_sided_tokens>> of probed tokens)",
      update="on request", anomalies="LIST ORDER: bids ascending and asks descending, best last (documented 2026-11 and observed); Gamma bestBid/bestAsk equal the book in <<ob_gamma_bid_eq>> (bid) and <<ob_gamma_ask_eq>> (ask) of markets (different instant)", kind="OBSERVED", historical_availability="NO (not for past dates unless recorded by us)"),
    F(field="historical price series", endpoint="clob /prices-history", definition="documented only as 'historical price data'; the platform displays the midpoint, or the last trade price when the spread exceeds $0.10 (docs, concepts/prices-orderbook)",
      type="[{t: unix s, p: decimal}]", timestamp_semantics="grid time at the requested fidelity; filled at every interval (a flat run means no change, not no trade)", coverage="whole life daily; fine grids only for windows of about 14 days or less",
      missing="empty for closed markets with interval=max and fine fidelity", update="grid", anomalies="live probe: last point matched the midpoint in <<ph_mid>> and the displayed-price rule in <<ph_rule>> of <<ph_n>> probed markets (the preregistered criterion is 95 percent); matched the last trade in <<ph_lt>>. NO executable quote is implied",
      kind="INFERRED semantics (documented, partially confirmed)", historical_availability="series yes; its semantics at past dates NOT verifiable"),
    F(field="transaction size", endpoint="data /v2/trades size", definition="SHARES (docs: bare size is shares, _usdc fields are USD); USD = size x price", type="float, shares", timestamp_semantics="fill", coverage="fills of at least filter_amount (default 0.01 shares)",
      missing="fills below the default minimum are not returned", update="feed", anomalies="default filter_amount hides dust fills", kind="OBSERVED", historical_availability="three years on the condition shape; full history on user shape with start=1"),
    F(field="token identity", endpoint="data /v2/trades token_id + gamma clobTokenIds", definition="token_id is the CLOB asset id; outcome_index is a convenience with sentinel 999 meaning unlabeled", type="decimal string (up to 78 digits)",
      timestamp_semantics="n/a", coverage="all fills", missing="outcome_index 999 in the global feed", update="n/a", anomalies="two position systems exist (CTF ERC-1155 tokenId and PositionManager positionId, docs onchain-position-data); this project's data so far is CTF tokens",
      kind="OBSERVED", historical_availability="yes; <<tok_mismatch>> mismatches in <<tok_rows>> stored rows over <<tok_markets>> markets"),
    F(field="participant identity", endpoint="data /v2/trades proxy_wallet", definition="the wallet that the row belongs to; an account that owns other wallets is returned under its active wallet with each row naming its own wallet (docs)", type="0x address",
      timestamp_semantics="n/a", coverage="all", missing="none", update="n/a", anomalies="one person can control several wallets; wallet is not a person; profile fields discarded at download", kind="OBSERVED", historical_availability="yes"),
    F(field="maker/taker attribution", endpoint="data /v2/trades with taker_only true and false", definition="NO role field and NO per-fill id exist; roles are recovered by multiset matching of the taker-only feed inside the all-rows feed", type="inferred label",
      timestamp_semantics="n/a", coverage="inferred for every row", missing="n/a", update="n/a", anomalies="identical twin rows exist (<<twins>> in the <<recon_markets>>-market sample) and cannot be told apart; <<unbalanced>> of <<tx_total>> transactions do not balance", kind="INFERRED", historical_availability="inferred roles reproducible; truth needs on-chain OrdersMatched (BLOCKED at scale)"),
    F(field="fees", endpoint="none per row; gamma feeType per market", definition="the trade feed has no fee column; fee = size x rate x p x (1-p) is RECOMPUTED with category rates from config (ASSUMPTION; effective dates unknown); on chain: FeeCharged and the fee field of OrderFilled",
      type="USDC", timestamp_semantics="n/a", coverage="recomputed only", missing="n/a", update="n/a", anomalies="rates and schedule changes not verified historically", kind="INFERRED", historical_availability="NO (not observed)"),
    F(field="position balances", endpoint="data /v2/positions", definition="current_size, avg_price (weighted average entry price), entry_cost_usdc (fee-exclusive), total_cost_usdc = entry cost + fees, realized_pnl cumulative per position, total_size = lifetime bought shares (the WAC denominator)",
      type="floats, shares and USDC", timestamp_semantics="last_event_at, first_entry_at", coverage="newest-first by default; start/end bound last_event_at", missing="positions without native economics have no last_event_at", update="per /v2/status",
      anomalies="the replay of public fills did not reproduce realized_pnl (median absolute relative error <<acct_medabs>> over <<acct_n>> wallets); cause only partly understood", kind="OBSERVED (API accounting, convention documented as WAC)", historical_availability="yes, but a position's path is not recoverable from the final row"),
    F(field="market status", endpoint="gamma active, closed, enableOrderBook, acceptingOrders; data /v2/resolutions status", definition="flags; many 'active' and 'not closed' markets have no order book (acceptingOrders false, spread 1)", type="bool / enum",
      timestamp_semantics="state at request time", coverage="live", missing="n/a", update="continuous", anomalies="active=true and closed=false does NOT imply tradable (observed on stale 2025 markets)", kind="OBSERVED", historical_availability="no history"),
]


def render(obj, M: dict):
    """Fill <<key>> placeholders from the measured values M (strings already formatted by reports.py). A missing key stays visible
    as <<key:MISSING>> so that an unmeasured number can never be silently typed in."""
    import re
    if isinstance(obj, str):
        return re.sub(r"<<(\w+)>>", lambda m: str(M.get(m.group(1), f"<<{m.group(1)}:MISSING>>")), obj)
    if isinstance(obj, list):
        return [render(x, M) for x in obj]
    if isinstance(obj, dict):
        return {k: render(v, M) for k, v in obj.items()}
    return obj
