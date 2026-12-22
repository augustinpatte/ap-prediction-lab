"""How data reaches the engine, for any provider. This is the whole surface an approved connection has to fill:

  * a polled provider implements interface.Provider (capabilities, discover, fetch) and is driven by `poll_once`;
  * a streaming provider turns its messages into interface.Event objects, Disconnected and Heartbeat markers, and is driven by
    `consume`.

Neither function loops, sleeps, schedules itself or opens a connection. Nothing here starts a process.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import planner
from .engine import LOOKBACK_MS, Engine


@dataclass(frozen=True)
class Disconnected:
    t_ms: int


@dataclass(frozen=True)
class Heartbeat:
    t_ms: int              # the connection is alive and nothing changed: scheduled looks and expiries may run


def consume(engine: Engine, messages) -> None:
    for m in messages:
        if isinstance(m, Disconnected):
            engine.disconnect(m.t_ms)
        elif isinstance(m, Heartbeat):
            engine.tick(m.t_ms)
        else:
            engine.on_event(m)


def poll_once(engine: Engine, provider, last_polled: dict, clock, sweep_s: float, max_requests: int) -> dict:
    """One pass: first the closed execution windows (they expire), then one sweep by priority. `clock` returns ms."""
    used = fills = 0
    for order in engine.due_orders(clock()):
        if used >= max_requests:
            break
        events, complete = provider.fetch([order['token']], order['from_ms'], order['to_ms'], clock())
        engine.fill_from_window(order['token'], order['from_ms'], order['to_ms'], events, complete, clock())
        used, fills = used + 1, fills + 1
    now = clock()
    plan = planner.plan(engine.markets, last_polled, now / 1000, sweep_s, max_requests - used)
    for batch in plan['batches']:
        to_ms = clock()
        events, complete = provider.fetch(batch, to_ms - LOOKBACK_MS, to_ms, to_ms)
        engine.ingest(batch, to_ms - LOOKBACK_MS, to_ms, events, complete, max([clock()] + [e.recv_ms for e in events]))
        used += 1
    for cid in plan['markets_polled']:
        last_polled[cid] = now / 1000
    engine.tick(clock())
    return {'requests': used, 'execution_windows': fills, 'markets_polled': len(plan['markets_polled']),
            'markets_not_polled': plan['markets_not_polled'], 'urgent_not_polled': plan['urgent_not_polled']}
