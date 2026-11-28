"""Portfolio simulation of the positions selected by a frozen entry model, with cash limits, a minimum order size,
mark-to-market on a time grid and the optional effect of one management policy. Evidence level L2: depth is unobserved,
so the marked bid is the assumed `price - half_spread` with unlimited size. Respects cash, no leverage."""
from __future__ import annotations

import numpy as np
import polars as pl

from ..entry_models import decide as D
from ..portfolio.mtm import Ledger, Quote

MIN_SHARES = 5.0
GRID_S = 6 * 3600


def build_paths(E_: pl.DataFrame, store: D.SeriesStore) -> dict:
    paths = {}
    for r in E_.iter_rows(named=True):
        t, p = D.merged_path(store.get(r["market_id"]), r["scheduled_end"])
        sel = (t >= r["entry_grid_ts"]) & (t <= r["scheduled_end"])
        t, p = t[sel], p[sel]
        paths[r["market_id"] + "|" + r["horizon"]] = (t.astype(float), p if r["side"] == "A" else 1.0 - p)
    return paths


def simulate(E_: pl.DataFrame, M: pl.DataFrame | None, paths: dict, capital: float, policy: str = "M01", stake_frac: float = 0.01) -> dict:
    """E_: accepted+settled positions (economics()). M: management rows (per position and policy) or None for hold."""
    mg = {}
    if M is not None and policy != "M01":
        for r in M.filter(pl.col("policy") == policy).iter_rows(named=True):
            mg[(r["market_id"], r["horizon"], r["event_id"])] = r
    stake = capital * stake_frac
    pos = sorted(E_.iter_rows(named=True), key=lambda r: r["entry_grid_ts"])
    L = Ledger(capital, fee_rate=0.05)
    refused = {"below_min_order_size": 0, "no_cash": 0}
    opened, events = [], []
    for r in pos:
        ask = r["assumed_ask"]
        shares = stake / ask
        if shares < MIN_SHARES:
            refused["below_min_order_size"] += 1
            continue
        events.append((r["entry_grid_ts"], 0, r))
    # settlement / exit events are generated after opening succeeds; process in time order with marks
    t0 = min((e[0] for e in events), default=None)
    if t0 is None:
        return {"capital0": capital, "executed": 0, "refused": refused, "note": "no executable position at this capital"}
    t_end = max(int(r["closed_ts"]) for r in pos) + 1
    sched, exec_ids = [], {}
    for ts, _, r in events:
        sched.append((ts, 1, "open", r))
    sched.sort(key=lambda x: (x[0], x[1]))
    pending = []            # (ts, kind, pid, payload)
    grid = list(range(int(t0), int(t_end), GRID_S))
    gi = 0

    def quote_fn(pid, ts):
        r = exec_ids[pid]
        t, q = paths[r["market_id"] + "|" + r["horizon"]]
        if len(t) == 0:
            return None
        i = int(np.searchsorted(t, ts, side="right")) - 1
        if i < 0:
            return None
        hs = r["half_spread_assumed"]
        return Quote([max(q[i] - hs, 0.001)], [1e9], [min(q[i] + hs, 0.999)], [1e9])

    def drain(upto):
        nonlocal pending
        pending.sort(key=lambda x: x[0])
        keep = []
        for item in pending:
            ts, kind, pid, payload = item
            if ts <= upto and pid in L.pos:
                if kind == "settle":
                    L.settle(ts, pid, payload)
                elif kind == "exit":
                    frac, value, r = payload
                    sh = L.pos[pid].shares * frac
                    L.close(ts, pid, sh, proceeds_net=sh * value)
            elif ts > upto:
                keep.append(item)
        pending = keep

    def advance_marks(upto):
        nonlocal gi
        while gi < len(grid) and grid[gi] <= upto:
            drain(grid[gi])
            L.mark(grid[gi], quote_fn)
            gi += 1

    for ts, _, kind, r in sched:
        advance_marks(ts - 1)
        drain(ts)
        pid = r["market_id"] + "|" + r["horizon"]
        shares = stake / r["assumed_ask"]
        fee = r["fee_rate"] * r["fee_mult"] * r["assumed_ask"] * (1 - r["assumed_ask"]) * shares
        if L.open(ts, pid, r["event_id"], r["category"], shares, shares * r["assumed_ask"], fee):
            exec_ids[pid] = r
            pending.append((int(r["closed_ts"]), "settle", pid, float(r["z"])))
            m = mg.get((r["market_id"], r["horizon"], r["event_id"]))
            if m and m["traded"] and m["exit_t"]:
                frac = 0.5 if policy == "M03" else 1.0
                if policy == "M07":
                    continue
                pending.append((int(m["exit_t"]), "exit", pid, (frac, float(m["exit_value"]) if m.get("exit_value") is not None else 0.0, r)))
        else:
            refused["no_cash"] += 1
    advance_marks(t_end)
    drain(t_end)
    s = L.summary()
    s.update({"depth_basis": "ASSUMED_UNLIMITED (recorded depth does not exist at evidence level L2; quote size is 1e9)",
              "valuation_basis": "assumed_bid = path price - assumed half-spread; not an observed executable quote",
              "mark_grid_seconds": GRID_S, "mark_grid_note": "equity is marked every 6 hours: the reported maximum drawdown is a sampled lower bound, never a continuously observed maximum"})
    s.update({"executed": len(exec_ids), "refused": refused, "policy": policy, "capital0": capital,
              "return_on_initial_capital": s["realized_pnl"] / capital,
              "return_on_deployed_capital": s["realized_pnl"] / max(sum(r["assumed_ask"] * (stake / r["assumed_ask"]) for r in exec_ids.values()), 1e-9)})
    return s
