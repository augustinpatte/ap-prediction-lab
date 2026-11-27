"""Execution interface. The ONLY implementation is simulated: there is no code path that can
sign, submit or cancel a real order, and no setting that adds one."""
from __future__ import annotations

from abc import ABC, abstractmethod

from ..execution_simulation.fees import taker_fee
from ..execution_simulation.fills import ExecParams, walk_book


class ExecutionInterface(ABC):
    @abstractmethod
    def execute(self, decision: dict, book: dict) -> dict:
        """Return what happened to a decision given a book observed AFTER decision + latency."""


class SimulatedExecutor(ExecutionInterface):
    def __init__(self, params: ExecParams, mode: str = "simulated"):
        if mode != "simulated":
            raise ValueError("only simulated execution exists in this project")
        self.p = params

    def execute(self, decision: dict, book: dict) -> dict:
        """book = {t_ms, bids: [(price, size)] best first, asks: [...]} in YES terms."""
        earliest = decision["decision_ms"] + int(self.p.latency_seconds * 1000)
        if book["t_ms"] < earliest:
            raise AssertionError("causality violation: book predates decision + latency")
        out = {"simulated": True, "book_t_ms": book["t_ms"], "status": "rejected"}
        if book["t_ms"] - earliest > self.p.max_wait_seconds * 1000:
            return {**out, "reason": "no_book_in_time"}
        if not book["bids"] or not book["asks"]:
            return {**out, "reason": "empty_book"}
        bid, ask = book["bids"][0][0], book["asks"][0][0]
        if bid >= ask:
            return {**out, "reason": "crossed_book"}
        if ask - bid > self.p.max_spread + 1e-9:
            return {**out, "reason": "spread_too_wide"}
        ladder = book["asks"] if decision["direction"] == 1 else [(1 - p, s) for p, s in book["bids"]]
        shares, cost = walk_book([p for p, _ in ladder], [s for _, s in ladder], self.p.stake_usd,
                                 decision["limit_price"], self.p.liquidity_factor)
        if shares <= 0:
            return {**out, "reason": "price_beyond_limit"}
        if shares < self.p.min_shares:
            return {**out, "reason": "below_minimum_size"}
        price = cost / shares
        return {**out, "status": "filled", "shares": shares, "cost": cost, "price": price,
                "fee": taker_fee(shares, price, decision["fee_rate"]),
                "partial": cost < self.p.stake_usd * 0.999}
