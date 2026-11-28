"""Execution-timing and cost-accounting checks for L2 (trade-price sensitivity) simulations. Correctness only.

Evidence levels (execution_simulation/evidence.py) stay separate. Nothing here promotes an L2 result to L3:
a simulated fill at a historical grid price is never an executable quote, so even a fill that passes every timing check here
is only "not contradicted" (UNVERIFIED_BUT_CONSISTENT), never "verified". VERIFIED needs a recorded book (L3).

Statuses of one simulated fill:
  VERIFIED_L3                a recorded book at or after decision + latency, within max quote age, market flagged as accepting orders
                             at that time (only possible for prospective data)
  UNVERIFIED_BUT_CONSISTENT  an L2 grid price, not contradicted by any timing rule below
  CONTRADICTED               a rule below is violated: the fill must not count as a possible fill
  NO_PRICE                   no usable reference price

Timing rules (a-priori, from the execution config; not tuned): the fill timestamp must satisfy
  decision + latency  <=  fill  <=  decision + latency + max_wait        (max_wait = 300 s, config/execution.yaml base.max_wait_seconds)
  fill  <  market close time (Gamma closedTime)   (if closed time is unknown the fill is unverified, not assumed open)
Contract bounds: every price used is inside [tick, 1 - tick] with tick = 0.001 (the finest tick seen live).
"""
from __future__ import annotations

from dataclasses import dataclass

MIN_PRICE, MAX_PRICE = 0.001, 0.999

VERIFIED_L3 = "verified_L3"
CONSISTENT = "unverified_but_consistent"
CONTRADICTED = "contradicted"
NO_PRICE = "no_price"


@dataclass(frozen=True)
class ExecRules:
    max_wait_s: float = 300.0
    require_closed_ts: bool = True       # an unknown close time cannot establish that the market was still open


def check_fill_timing(decision_ts: float, latency_s: float, fill_ts: float | None, closed_ts: float | None,
                      rules: ExecRules = ExecRules()) -> tuple[str, list[str]]:
    """(status, reasons) for one simulated fill. Pure function."""
    if fill_ts is None:
        return NO_PRICE, ["no_fill_timestamp"]
    reasons: list[str] = []
    earliest = decision_ts + latency_s
    if fill_ts < earliest - 1e-9:
        reasons.append("fill_before_decision_plus_latency")
    if fill_ts - earliest > rules.max_wait_s + 1e-9:
        reasons.append(f"fill_waited_{int(fill_ts - earliest)}s_over_max_{int(rules.max_wait_s)}s")
    if closed_ts is not None and fill_ts >= closed_ts:
        reasons.append("fill_at_or_after_market_close")
    if closed_ts is None and rules.require_closed_ts:
        return CONTRADICTED if reasons else CONSISTENT, reasons + ["close_time_unknown_so_open_state_unverified"]
    return (CONTRADICTED if reasons else CONSISTENT), reasons


def in_contract_bounds(p: float | None) -> bool:
    return p is not None and MIN_PRICE - 1e-12 <= p <= MAX_PRICE + 1e-12


def decompose_cost(z: float, reference_price: float, half_spread: float, fee_rate: float, fee_mult: float = 1.0,
                   clip: tuple[float, float] = (MIN_PRICE, MAX_PRICE)) -> dict:
    """Per-share accounting of one purchase, with the spread actually paid after clipping to valid contract prices.

      ask          = clip(reference + half_spread)
      spread_paid  = ask - reference            (can be below half_spread when the ask is clipped; negative if the reference
                                                 itself lies above the upper bound: flagged `reference_out_of_bounds`)
      fee          = rate * mult * ask * (1 - ask)
      gross        = z - reference              payoff relative to the reference price (before spread and fee)
      net          = z - ask - fee
    Identity checked: gross - spread_paid - fee == net (to 1e-12). V3 reported spread_cost = half_spread even when clipped,
    which broke this identity (defect fixed here, regression test in tests/test_v31_execution_checks.py)."""
    lo, hi = clip
    ask = min(max(reference_price + half_spread, lo), hi)
    spread_paid = ask - reference_price
    fee = fee_rate * fee_mult * ask * (1.0 - ask)
    gross = z - reference_price
    net = z - ask - fee
    return {"reference": reference_price, "ask": ask, "half_spread_assumed": half_spread, "spread_paid": spread_paid,
            "clipped": bool(abs(spread_paid - half_spread) > 1e-12), "reference_out_of_bounds": not in_contract_bounds(reference_price),
            "fee": fee, "gross": gross, "net": net, "identity_error": abs((gross - spread_paid - fee) - net)}


TIMING_COLUMNS = ["accepted", "reason", "side", "entry_series", "entry_grid_ts", "decision_ts", "latency_s", "closed_ts", "scheduled_end",
                  "entry_price_A", "assumed_ask", "half_spread_assumed", "fee_rate", "fee_mult", "horizon", "category", "split", "event_id"]


def audit_journal(path, rules: ExecRules = ExecRules()) -> dict:
    """Timing and spread-accounting audit of an existing V3 journal (jsonl). Reads ONLY the timing and price columns named in
    TIMING_COLUMNS: no outcome column is loaded, no P&L is computed. Counts accepted positions whose simulated fill violates the
    rules above, and positions whose spread cost was reported at the assumed half-spread although the ask was clipped."""
    import numpy as np
    import polars as pl
    df = pl.read_ndjson(path, infer_schema_length=None).select([c for c in TIMING_COLUMNS if True])
    acc = df.filter(pl.col("accepted"))
    out = {"journal": str(path).split("/")[-1], "rows": df.height, "accepted_positions": acc.height, "rules": {"max_wait_s": rules.max_wait_s}}
    if acc.height == 0:
        return out
    stat = Counter_()
    wait, clipped, neg_spread, oob = [], 0, 0, 0
    by_series = {}
    for r in acc.iter_rows(named=True):
        s, why = check_fill_timing(r["decision_ts"], r["latency_s"], r["entry_grid_ts"], r["closed_ts"], rules)
        stat.add(s)
        for w in why:
            stat.add("reason:" + ("fill_waited_over_max" if w.startswith("fill_waited") else w))
        wt = r["entry_grid_ts"] - (r["decision_ts"] + r["latency_s"])
        wait.append(wt)
        d = by_series.setdefault(r["entry_series"], {"n": 0, "contradicted": 0})
        d["n"] += 1
        d["contradicted"] += s == CONTRADICTED
        ref = r["entry_price_A"] if r["side"] == "A" else 1.0 - r["entry_price_A"]
        dec = decompose_cost(0.0, ref, r["half_spread_assumed"], r["fee_rate"], r["fee_mult"])
        clipped += dec["clipped"]
        neg_spread += dec["spread_paid"] < -1e-12
        oob += dec["reference_out_of_bounds"]
        if abs(dec["ask"] - r["assumed_ask"]) > 1e-9:
            stat.add("assumed_ask_differs_from_recomputed")
    w = np.array(wait, float)
    out.update({"fill_status": dict(stat.c), "wait_after_decision_plus_latency_s_quantiles": {str(q): float(np.quantile(w, q)) for q in (0.1, 0.5, 0.9, 0.99)},
                "share_waiting_over_max_wait": float((w > rules.max_wait_s).mean()), "by_entry_series": by_series,
                "positions_with_clipped_ask": int(clipped), "positions_with_negative_spread_paid": int(neg_spread),
                "positions_with_reference_price_out_of_bounds": int(oob)})
    return out


class Counter_:
    def __init__(self):
        self.c: dict[str, int] = {}

    def add(self, k):
        self.c[k] = self.c.get(k, 0) + 1
