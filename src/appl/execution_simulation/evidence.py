"""Evidence levels for every simulated result. They are never merged into one claimed return.

L1 predictive_signal_only    association between a signal and outcomes; no price or fill involved.
L2 trade_price_sensitivity   prices come from executed trades (the tape). A later trade at a price is NOT proof
                             that OUR order could have executed there: the displayed size, our arrival time and
                             queue position are unknown. Preliminary economic sensitivity, not execution evidence.
L3 recorded_book_simulation  prices and quantities come from recorded order-book snapshots stamped at or after
                             decision time + latency. Still a simulation: no queue position, no market impact
                             beyond walking the displayed depth, snapshots may be sparse.
L4 prospective_paper         decisions were made by a frozen model on data received live and journaled before the
                             outcome. Still simulated execution.
"""
from __future__ import annotations

L1, L2, L3, L4 = "L1_predictive_signal_only", "L2_trade_price_sensitivity", "L3_recorded_book_simulation", "L4_prospective_paper"
ORDER = [L1, L2, L3, L4]
CAN_SUPPORT_EXECUTION_CLAIM = {L3, L4}


def supports_execution_claim(level: str) -> bool:
    return level in CAN_SUPPORT_EXECUTION_CLAIM


def weakest(*levels: str) -> str:
    """The evidence level of a combination is the weakest ingredient."""
    return min(levels, key=ORDER.index)
