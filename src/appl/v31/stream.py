"""Transport-independent processing of a public market-data stream (V3.1). It contains NO network code and NO socket.

WHY THIS EXISTS WITHOUT A CLIENT: the official public market WebSocket (wss://ws-subscriptions-clob.polymarket.com/ws/market, no
authentication, documented at docs.polymarket.com/api-reference/wss/market, read 2026-11-27) would give event-level book and
price changes with millisecond exchange timestamps, which a 30 second REST poll cannot. CLAUDE.md, however, records an owner
decision that live market data is REST polling only and that ingestion/rpc.py is the only additional network module. Adding a
WebSocket client is therefore BLOCKED until the owner amends that rule (docs/v31_websocket_assessment.md has the exact words
to approve). This module is the part that does not need that approval: given any sequence of already-received messages it
tracks heartbeats, duplicates, out-of-order messages, per-asset state and the need to reconcile against a REST book. It is
tested with synthetic messages only; nothing here is evidence that the live stream behaves as modelled.

DOCUMENTED (docs, not verified live): messages carry `event_type` (book, price_change, last_trade_price, tick_size_change,
best_bid_ask, new_market, market_resolved), `asset_id`, `timestamp` in milliseconds and `hash`; the client must send PING about
every 10 seconds. NOT documented: any per-stream sequence number, so gaps cannot be detected by counting. Gaps are therefore
detected indirectly (a price_change whose stated best bid/ask disagrees with the reconstructed book, a heartbeat silence, or a
reconnect) and always trigger a REST reconciliation. ASSUMPTION: the hash algorithm is unknown, so hashes are used only for
equality (duplicates), never recomputed.
"""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field

HEARTBEAT_INTERVAL_S = 10.0
SILENCE_FACTOR = 3.0          # silence longer than 3 heartbeat intervals marks the connection stale


@dataclass
class AssetState:
    bids: dict = field(default_factory=dict)     # price -> size
    asks: dict = field(default_factory=dict)
    last_ts_ms: int | None = None
    last_hash: str | None = None
    needs_reconcile: bool = True                 # no verified state until a snapshot arrives and agrees with REST
    n_applied: int = 0

    def best(self):
        return (max(self.bids) if self.bids else None, min(self.asks) if self.asks else None)


class StreamProcessor:
    def __init__(self, dedup_window: int = 5000):
        self.assets: dict[str, AssetState] = defaultdict(AssetState)
        self._seen: OrderedDict = OrderedDict()
        self._dedup_window = dedup_window
        self.last_message_mono_ns: int | None = None
        self.counters = defaultdict(int)
        self.log: list[dict] = []                # every anomaly, preserved (never silently dropped)

    # -- helpers --------------------------------------------------------------------------------------------------
    def _note(self, kind: str, **kw):
        self.counters[kind] += 1
        self.log.append({"kind": kind, **kw})

    @staticmethod
    def _key(msg: dict, change: dict | None = None):
        c = change or {}
        return (msg.get("event_type"), msg.get("asset_id") or c.get("asset_id"), msg.get("timestamp"), msg.get("hash") or c.get("hash"),
                c.get("price"), c.get("size"), c.get("side"))

    def _is_duplicate(self, key) -> bool:
        if key in self._seen:
            self._seen.move_to_end(key)
            return True
        self._seen[key] = True
        while len(self._seen) > self._dedup_window:
            self._seen.popitem(last=False)
        return False

    # -- heartbeat -------------------------------------------------------------------------------------------------
    def heartbeat_stale(self, now_mono_ns: int) -> bool:
        """True when nothing (not even a PONG) arrived for SILENCE_FACTOR heartbeat intervals. The caller must reconnect and
        reconcile; assets are flagged here so that no stale state can be used meanwhile."""
        if self.last_message_mono_ns is None:
            return False
        stale = (now_mono_ns - self.last_message_mono_ns) / 1e9 > SILENCE_FACTOR * HEARTBEAT_INTERVAL_S
        if stale:
            for st in self.assets.values():
                st.needs_reconcile = True
            self._note("heartbeat_silence", silence_s=(now_mono_ns - self.last_message_mono_ns) / 1e9)
        return stale

    def on_reconnect(self):
        for st in self.assets.values():
            st.needs_reconcile = True
        self._note("reconnect")

    # -- messages ---------------------------------------------------------------------------------------------------
    def feed(self, msg: dict, recv_wall_ms: int, recv_mono_ns: int) -> dict:
        """Process ONE message. Returns a record to persist: the message plus how it was classified. The arrival order is the
        persisted order; nothing is reordered (reordering would invent an event order the source did not establish)."""
        self.last_message_mono_ns = recv_mono_ns
        et = msg.get("event_type")
        rec = {"recv_wall_ms": recv_wall_ms, "recv_mono_ns": recv_mono_ns, "event_type": et, "exchange_ts_ms": _ts(msg), "classification": "applied"}
        if et is None:
            rec["classification"] = "ignored_no_event_type"
            return rec
        changes = msg.get("price_changes") if et == "price_change" else [None]
        for ch in changes or [None]:
            if self._is_duplicate(self._key(msg, ch)):
                self._note("duplicate", event_type=et, asset=msg.get("asset_id") or (ch or {}).get("asset_id"))
                rec["classification"] = "duplicate"
                continue
            asset = msg.get("asset_id") or (ch or {}).get("asset_id")
            if asset is None:
                continue
            st = self.assets[asset]
            ts = _ts(msg)
            if et == "book":
                st.bids = {float(x["price"]): float(x["size"]) for x in msg.get("bids", [])}
                st.asks = {float(x["price"]): float(x["size"]) for x in msg.get("asks", [])}
                if st.last_ts_ms is not None and ts is not None and ts < st.last_ts_ms:
                    self._note("out_of_order_snapshot", asset=asset, ts=ts, last=st.last_ts_ms)
                    rec["classification"] = "applied_out_of_order"
                st.last_ts_ms, st.last_hash, st.n_applied = ts if ts is not None else st.last_ts_ms, msg.get("hash"), st.n_applied + 1
                # a snapshot is the exchange's own statement of the book, but only agreement with REST makes it verified
            elif et == "price_change" and ch is not None:
                if ts is not None and st.last_ts_ms is not None and ts < st.last_ts_ms:
                    self._note("out_of_order_change", asset=asset, ts=ts, last=st.last_ts_ms)
                    st.needs_reconcile = True          # an older change after a newer one: the book may now be wrong
                    rec["classification"] = "out_of_order_not_applied"
                    continue
                if st.last_ts_ms is None and not st.bids and not st.asks:
                    st.needs_reconcile = True          # change before any snapshot: cannot apply to an unknown book
                    rec["classification"] = "change_before_snapshot"
                    self._note("change_before_snapshot", asset=asset)
                    continue
                side = st.bids if str(ch.get("side", "")).upper() == "BUY" else st.asks
                px, sz = float(ch["price"]), float(ch["size"])
                if sz <= 0:
                    side.pop(px, None)
                else:
                    side[px] = sz
                st.last_ts_ms, st.last_hash, st.n_applied = ts if ts is not None else st.last_ts_ms, ch.get("hash") or msg.get("hash"), st.n_applied + 1
                bb, ba = st.best()
                sb, sa = ch.get("best_bid"), ch.get("best_ask")
                if sb not in (None, "") and sa not in (None, "") and bb is not None and ba is not None and (abs(float(sb) - bb) > 1e-9 or abs(float(sa) - ba) > 1e-9):
                    self._note("best_quote_disagrees_with_reconstruction", asset=asset, stated=[sb, sa], rebuilt=[bb, ba])
                    st.needs_reconcile = True          # indirect gap detection: some earlier change was missed
                    rec["classification"] = "applied_but_reconstruction_disagrees"
            elif et == "last_trade_price":
                st.last_ts_ms = max(st.last_ts_ms or 0, ts or 0) or None
        return rec

    # -- REST reconciliation -----------------------------------------------------------------------------------------
    def reconcile(self, asset: str, rest_bids: list[tuple], rest_asks: list[tuple], tol: float = 1e-9) -> dict:
        """Compare the reconstructed book with a REST book fetched AFTER the stream messages being compared. Differences are
        recorded, then the state is replaced by the REST book (the stream state is not trusted after a disagreement)."""
        st = self.assets[asset]
        rb, ra = dict(rest_bids), dict(rest_asks)
        def diff(a, b):
            keys = set(a) | set(b)
            return sorted(k for k in keys if abs(a.get(k, 0.0) - b.get(k, 0.0)) > tol)
        db, da = diff(st.bids, rb), diff(st.asks, ra)
        out = {"asset": asset, "agrees": not db and not da, "bid_levels_differ": len(db), "ask_levels_differ": len(da),
               "was_flagged_needs_reconcile": st.needs_reconcile}
        if not out["agrees"]:
            self._note("reconcile_disagreement", **{k: v for k, v in out.items() if k != "agrees"})
        st.bids, st.asks, st.needs_reconcile = rb, ra, False
        return out


def _ts(msg: dict):
    t = msg.get("timestamp")
    try:
        return int(t) if t not in (None, "") else None
    except (TypeError, ValueError):
        return None
