"""Taker fee model: fee = shares * rate * p * (1 - p) (docs.polymarket.com/trading/fees.md)."""
from __future__ import annotations

import numpy as np


def fee_per_share(price, rate, multiplier: float = 1.0):
    price = np.asarray(price, dtype=float)
    return np.asarray(rate, dtype=float) * multiplier * price * (1.0 - price)


def taker_fee(shares: float, price: float, rate: float, multiplier: float = 1.0) -> float:
    if shares < 0 or not (0.0 <= price <= 1.0) or rate < 0 or multiplier < 0:
        raise ValueError("invalid fee inputs")
    return float(shares * rate * multiplier * price * (1.0 - price))
