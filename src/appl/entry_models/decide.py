"""From a model and point-in-time observations to ACCEPTED or REJECTED opportunities, with a full journal record.

Evidence level L2 (execution_simulation/evidence.py): dataset A has no order book. The accessible ask is therefore an
ASSUMPTION built from the first grid price at or after (decision time + latency) plus a half-spread, and the available
quantity is unobserved (None). Nothing here can support an execution claim.

Causality: the decision uses the price at t (grid value at or before t, age recorded). The earliest simulated entry
is t + latency. The entry price is the first grid value at or after that moment, never an earlier one. If the
accessible price is above the ceiling the opportunity is REJECTED, never filled at the earlier price.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..calibration.observations import COVER, Series
from ..execution_simulation.evidence import L2
from ..priceset.build import processed_dir
from . import pricing

MODEL_VERSION = "v3.em1"


class SeriesStore:
    def __init__(self, cfg, name: str = "priceset"):
        d = processed_dir(cfg, name)
        self.raw = {k: pl.read_parquet(d / f"series_{n}.parquet").partition_by("cid", as_dict=True)
                    for k, n in (("d", "daily"), ("h", "hourly"), ("m", "five"))}

    def get(self, cid: str) -> dict[str, Series | None]:
        out = {}
        for k in ("d", "h", "m"):
            part = self.raw[k].get((cid,))
            out[k] = Series(part["t"].to_numpy(), part["p"].to_numpy()) if part is not None else None
        return out


def first_price_at_or_after(series: dict, t_exec: float, E: float, max_wait_s: float | None = 300.0):
    """(price, grid_ts, kind) of the first grid value at or after t_exec from the finest series covering t_exec.

    V3 had NO maximum waiting time: an hourly or daily grid value up to a day after t_exec was accepted as "the first
    accessible price" (audit finding 3, confirmed in reports/v3_1_quality/execution_integrity.json). `max_wait_s=None` keeps that
    legacy behaviour (needed to reproduce frozen V3 results); a number makes a value later than t_exec + max_wait_s count as NO price,
    and the search then falls through to coarser grids only if they are also inside the limit (they never are, by construction)."""
    for kind in ("m", "h", "d"):
        s = series.get(kind)
        if s is None or s.t.size == 0:
            continue
        if COVER[kind] is not None and t_exec < E - COVER[kind]:
            continue
        i = int(np.searchsorted(s.t, t_exec, side="left"))
        if i < s.t.size:
            if max_wait_s is not None and s.t[i] - t_exec > max_wait_s:
                continue
            return float(s.p[i]), int(s.t[i]), kind
    return None


def merged_path(series: dict, E: float) -> tuple[np.ndarray, np.ndarray]:
    """Time-ordered path: daily points before the hourly window, hourly before the five-minute window, then
    five-minute. Used for management paths. Resolution therefore increases toward the scheduled end."""
    ts, ps = [], []
    h0 = E - COVER["h"] if series.get("h") is not None else None
    m0 = E - COVER["m"] if series.get("m") is not None else None
    for kind, lo, hi in (("d", -np.inf, h0 if h0 is not None else np.inf), ("h", h0, m0 if m0 is not None else np.inf),
                         ("m", m0, np.inf)):
        s = series.get(kind)
        if s is None or lo is None:
            continue
        sel = (s.t >= lo) & (s.t < hi)
        ts.append(s.t[sel]), ps.append(s.p[sel])
    if not ts:
        return np.array([]), np.array([])
    t, p = np.concatenate(ts), np.concatenate(ps)
    o = np.argsort(t, kind="stable")
    return t[o], p[o]


def half_spread_at(price: float, bands: list) -> float:
    """bands: [(lo, hi, half_spread)] by contract price of the side bought."""
    for lo, hi, hs in bands:
        if lo <= price < hi or (hi >= 1.0 and price <= 1.0 and price >= lo):
            return hs
    return bands[-1][2]


def decide(obs: pl.DataFrame, bundle, store: SeriesStore, costs: dict, latency_s: float, k: float = 1.0,
           fee_mult: float = 1.0, spread_mult: float = 1.0, bands: list | None = None, exec_rules=None,
           closed_ts: dict | None = None, *, legacy_v3: bool = False) -> pl.DataFrame:
    """One journal row per observation. `obs` must carry the V2 observation columns and NO outcome.

    exec_rules (v31.execution_checks.ExecRules or None): None reproduces the V3 behaviour exactly (no maximum wait, no
    market-close check) and journals `exec_verification="not_checked"`. With rules, a fill later than decision + latency + max_wait
    or at/after the market close time is rejected as `fill_contradicted:<reason>`, and a fill that passes is journaled as
    `unverified_but_consistent` (an L2 grid price is never an executable quote). closed_ts: {condition_id: unix seconds}."""
    from ..v31 import execution_checks as XC
    if not legacy_v3 and exec_rules is None:
        exec_rules = XC.ExecRules()
    bands = bands or [(0.0, 1.0, costs["base_half_spread"])]
    rows = []
    in_range = {h: m.in_range(obs.filter(pl.col("horizon") == h)) for h, m in bundle.models.items()}
    pos = {h: 0 for h in bundle.models}
    # model predictions per horizon in row order
    preds = {}
    for h, m in bundle.models.items():
        sub = obs.filter(pl.col("horizon") == h)
        preds[h] = (m.predict(sub), in_range[h], dict(zip(sub["cid"].to_list(), range(sub.height))))
    for r in obs.iter_rows(named=True):
        h = r["horizon"]
        base = {"model_version": MODEL_VERSION + (".regime" if bundle.regime else ""), "event_id": r["event_id"],
                "market_id": r["cid"], "horizon": h, "category": r["category"], "signal_ts": r["t"],
                "information_available_ts": int(r["t"] - r["age_s"]), "decision_ts": r["t"],
                "earliest_exec_ts": int(r["t"] + latency_s), "latency_s": latency_s, "observed_price_at_signal": r["p"],
                "features": {"p": r["p"], "age_s": r["age_s"], "market_age_days": r["market_age_days"],
                             "vol_72h": r["vol_72h"], "actfrac_72h": r["actfrac_72h"], "category": r["category"]},
                "evidence_level": L2, "available_qty": None, "best_bid_observed": None, "best_ask_observed": None,
                "scheduled_end": r["E"], "split": r["split"]}
        if h not in preds:
            rows.append({**base, "accepted": False, "reason": "no_model_for_horizon"})
            continue
        (ph, se), ok, idx = preds[h][0], preds[h][1], preds[h][2]
        i = idx[r["cid"]]
        base.update(p_hat=float(ph[i]), se=float(se[i]), k=k)
        if not ok[i]:
            rows.append({**base, "accepted": False, "reason": "input_outside_valid_range"})
            continue
        # Find the first candidate even when late so the journal records why it was rejected.
        got = first_price_at_or_after(store.get(r["cid"]), r["t"] + latency_s, r["E"], max_wait_s=None)
        if got is None:
            rows.append({**base, "accepted": False, "reason": "no_price_after_latency"})
            continue
        q, gts, kind = got
        if not legacy_v3 and (not XC.in_contract_bounds(q) or not XC.in_contract_bounds(r["p"])):
            rows.append({**base, "accepted": False, "reason": "price_out_of_contract_bounds"})
            continue
        rate = costs["fee_rate_by_category"].get(r["category"], costs["fee_rate_by_category"]["other"])
        base.update(entry_grid_ts=gts, entry_delay_s=gts - r["t"], entry_series=kind, entry_price_A=q)
        if exec_rules is None:
            base["exec_verification"] = "not_checked"
        else:
            vstat, why = XC.check_fill_timing(r["t"], latency_s, gts, (closed_ts or {}).get(r["cid"]), exec_rules)
            base["exec_verification"] = vstat
            if vstat == XC.CONTRADICTED:
                rows.append({**base, "accepted": False, "side": None, "reason": "fill_contradicted:" + "|".join(why)})
                continue
        # 1) DECISION at t, from the price at t (the information we actually had): choose the side and fix its ceiling.
        #    The order is a LIMIT order: side and ceiling never change after this point.
        best = None
        for side, p_side, price_t, price_x in (("A", float(ph[i]), r["p"], q), ("B", 1.0 - float(ph[i]), 1.0 - r["p"], 1.0 - q)):
            hs_t = half_spread_at(price_t, bands) * spread_mult
            ask_t = min(price_t + hs_t, 0.999)
            ceil = pricing.price_ceiling(p_side, float(se[i]), k, rate, fee_mult)
            ev_t = pricing.ev_at(p_side, ask_t, rate, fee_mult)
            hs_x = half_spread_at(price_x, bands) * spread_mult
            cand = {"side": side, "p_side": p_side, "ask_decision": ask_t, "ev_decision": ev_t, "ceiling": ceil,
                    "ok": ceil is not None and ask_t <= ceil + 1e-12, "price_x": price_x, "hs_x": hs_x,
                    "ask_exec": min(price_x + hs_x, 0.999)}
            if best is None or (cand["ok"], cand["ev_decision"]) > (best["ok"], best["ev_decision"]):
                best = cand
        base.update(ceiling_chosen_side=best["ceiling"], assumed_ask_at_decision=best["ask_decision"],
                    ev_at_decision_ask=best["ev_decision"], fee_rate=rate, fee_mult=fee_mult,
                    candidate_side=best["side"])
        if not best["ok"]:
            why = "no_positive_ev_price" if best["ceiling"] is None else "no_positive_ev_at_decision"
            rows.append({**base, "accepted": False, "side": None, "reason": why})
            continue
        # 2) EXECUTION at the first accessible price after latency: fill only if it is still at or below the ceiling
        ev_x = pricing.ev_at(best["p_side"], best["ask_exec"], rate, fee_mult)
        base.update(assumed_ask=best["ask_exec"], half_spread_assumed=best["hs_x"], ev_at_assumed_ask=ev_x,
                    entry_reference_price=best["price_x"], spread_paid=best["ask_exec"] - best["price_x"])
        if best["ask_exec"] <= best["ceiling"] + 1e-12:
            rows.append({**base, "accepted": True, "side": best["side"], "reason": "ask_at_or_below_ceiling"})
        else:
            rows.append({**base, "accepted": False, "side": None, "reason": "assumed_ask_above_ceiling"})
    return pl.DataFrame(rows, infer_schema_length=None)
