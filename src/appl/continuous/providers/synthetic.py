"""Deterministic synthetic markets and book rows. They test machinery and speed. They are not evidence about any market."""
from __future__ import annotations

import random

from ...multi_strategy.negrisk import USDC_E, binary_position_id
from ..interface import Event, MarketInfo

CATEGORIES = ('weather', 'pop-culture', 'politics', 'economy', 'tech', 'crypto', 'finance', 'geopolitics')
DAY = 86_400


def market(i: int, end_ts: int, category: str | None = None, start_ts: int | None = None, **over) -> MarketInfo:
    cid = '0x' + f'{i + 1:064x}'
    tokens = tuple(str(binary_position_id(cid, k, USDC_E)) for k in (1, 2))
    return MarketInfo(**{'cid': cid, 'tokens': tokens, 'slug': f'synthetic-market-{i}-question', 'end_ts': end_ts,
                         'category': category or CATEGORIES[i % len(CATEGORIES)], 'event_id': f'synthetic-event-{i // 3}',
                         'start_ts': end_ts - 40 * DAY if start_ts is None else start_ts} | over)


def snapshot(token: str, t_ms: int, bid: float, ask: float, size: float = 500.0, lag_ms: int = 200, seq: int = 1) -> Event:
    return Event(token=token, kind='book', src_ms=t_ms, recv_ms=t_ms + lag_ms, seq=seq,
                 bids=((round(bid, 4), size), (round(max(bid - 0.01, 0.001), 4), size)),
                 asks=((round(ask, 4), size), (round(min(ask + 0.01, 0.999), 4), size)))


def change(token: str, t_ms: int, side: str, price: float, size: float, bid: float, ask: float, lag_ms: int = 200,
           seq: int = 2) -> Event:
    return Event(token=token, kind='delta', src_ms=t_ms, recv_ms=t_ms + lag_ms, seq=seq, side=side, price=price, size=size,
                 best_bid=bid, best_ask=ask)


def generate(markets: list, start_ms: int, events: int, rate_per_token_minute: float = 27.8, seed: int = 1):
    """`events` rows spread over all tokens at the measured average rate: a snapshot per token first, then changes of the size at
    the best levels with occasional moves of the whole book."""
    rng = random.Random(seed)
    tokens = [t for m in markets for t in m.tokens]
    mids = {m.tokens[0]: rng.uniform(0.05, 0.95) for m in markets}
    first = {m.tokens[1]: m.tokens[0] for m in markets}
    step = 60_000 / (rate_per_token_minute * len(tokens))
    seq: dict = {}
    top: dict = {}
    for n in range(events):
        t = start_ms + int(n * step)
        token = tokens[n % len(tokens)] if n < len(tokens) else tokens[rng.randrange(len(tokens))]
        base = mids[first.get(token, token)]
        mid = 1 - base if token in first else base
        seq[token] = seq.get(token, 0) + 1
        if token not in top or rng.random() < 0.02:
            bid, ask = round(max(mid - 0.01, 0.002), 3), round(min(mid + 0.01, 0.998), 3)
            top[token] = (bid, ask)
            yield snapshot(token, t, bid, ask, seq=seq[token])
        else:
            bid, ask = top[token]
            side = 'buy' if rng.random() < 0.5 else 'sell'
            yield change(token, t, side, bid if side == 'buy' else ask, float(rng.randrange(10, 900)), bid, ask, seq=seq[token])
