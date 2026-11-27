"""SYNTHETIC markets with known ground truth, used only to test the measuring instrument.

Prices follow an exact probability martingale: X is a Brownian motion, y = [X_T > 0] and
p_t = Phi(X_t / sqrt(T - t)), so the null market is efficient by construction.
`whale_q` > 0 plants large orders that know the outcome with extra probability and are not
priced in. `skill_q` > 0 plants a few wallets with the same property at ordinary sizes.
Nothing produced here may ever be reported as a market result.
"""
from __future__ import annotations

import numpy as np
import polars as pl
from scipy.stats import norm

from ..normalization.schema import MARKETS_SCHEMA, OBS_SCHEMA, ORDERS_SCHEMA, OUTCOMES_SCHEMA


def generate(seed: int, n_clusters: int = 60, orders_per_market: int = 500, duration_s: int = 6 * 3600,
             whale_q: float = 0.0, skill_q: float = 0.0, n_wallets: int = 150, n_skilled: int = 8):
    rng = np.random.default_rng(seed)
    markets, outcomes, order_rows, obs_rows = [], [], [], []
    base = 1_700_000_000_000
    for k in range(n_clusters):
        mid_id = f"syn-{seed}-{k}"
        start = base + k * (duration_s + 600) * 1000
        t = np.sort(rng.choice(np.arange(1, duration_s - 60) * 1000, size=orders_per_market, replace=False))
        times = np.concatenate([[0], t]) / 1000.0
        vol = np.where((times // 3600).astype(int) % 2 == 0, 0.6, 1.4)  # alternating regimes
        var = np.concatenate([[0], np.cumsum(np.diff(times) * vol[1:] ** 2)])
        steps = np.concatenate([[0], rng.normal(0, np.sqrt(np.diff(var)))])
        total_var = var[-1] + (duration_s - times[-1]) * 1.0
        x = np.cumsum(steps)
        x_final = x[-1] + rng.normal(0, np.sqrt(total_var - var[-1]))
        y = int(x_final > 0)
        p = norm.cdf(x / np.sqrt(total_var - var))
        p = np.clip(p[1:], 0.01, 0.99)
        size_usd = np.exp(rng.normal(3.0, 1.2, orders_per_market))
        side = rng.choice([-1, 1], size=orders_per_market)
        wallet = rng.integers(n_skilled, n_wallets, size=orders_per_market)
        right = 1 if y == 1 else -1

        whale = rng.random(orders_per_market) < 0.02
        size_usd[whale] *= 60
        side[whale & (rng.random(orders_per_market) < whale_q)] = right

        skilled = rng.random(orders_per_market) < 0.05
        wallet[skilled] = rng.integers(0, n_skilled, size=skilled.sum())
        side[skilled & (rng.random(orders_per_market) < skill_q)] = right

        resolved = start + (duration_s + 120) * 1000
        markets.append({"market_id": mid_id, "source": "SYNTHETIC", "chapter": "synthetic",
                        "condition_id": mid_id, "series": "synthetic", "category": "other",
                        "event_label": f"synthetic event {k}", "cluster_id": f"syn:{k:04d}", "group_id": None,
                        "question": "SYNTHETIC", "yes_label": "Yes", "no_label": "No", "open_ms": start,
                        "scheduled_close_ms": start + duration_s * 1000})
        outcomes.append({"market_id": mid_id, "y": y, "resolved_ms": resolved, "status": "resolved"})

        def book(ts, price):
            bid, ask = float(max(price - 0.005, 0.005)), float(min(price + 0.005, 0.995))
            bpx = [bid - 0.01 * i for i in range(10) if bid - 0.01 * i > 0]
            apx = [ask + 0.01 * i for i in range(10) if ask + 0.01 * i < 1]
            return (mid_id, int(ts), bid, ask, 10000.0, 10000.0, False, bpx, [2000.0] * len(bpx),
                    apx, [2000.0] * len(apx))

        obs_rows.append(book(start, 0.5))
        for i in range(orders_per_market):
            ts = start + int(t[i])
            b = book(ts, p[i])
            obs_rows.append(b)
            bid, ask = b[2], b[3]
            d = int(side[i])
            px = ask if d == 1 else bid
            shares = float(size_usd[i] / (px if d == 1 else 1 - px))
            order_rows.append((mid_id, ts, i, d, 1, shares, px, px, float(size_usd[i]), bid, ask,
                               10000.0, 10000.0, False, f"0xsyn{int(wallet[i]):04d}", None))

    def frame(rows, schema):
        cols = list(zip(*rows))
        return pl.DataFrame({n: pl.Series(n, list(c), dtype=d) for (n, d), c in zip(schema.items(), cols)})

    return (pl.DataFrame(markets, schema=MARKETS_SCHEMA), frame(order_rows, ORDERS_SCHEMA),
            frame(obs_rows, OBS_SCHEMA), pl.DataFrame(outcomes, schema=OUTCOMES_SCHEMA))
