"""Would any of this matter at a realistic account size? Portfolio simulation per capital level.

Development and validation are simulated separately and never pooled. The calendar span of this
sample is discontinuous (a few showcase days), so nothing here is annualized and monthly figures are
arithmetic on the span, not a forecast.
"""
from __future__ import annotations

import numpy as np

from ..execution_simulation.fills import OK
from ..validation.evaluate import per_signal
from .engine import RiskLimits, Signal, portfolio_metrics, run_portfolio


def make_signals(campaign, rows, d, model_limit=None, split="development") -> list[Signal]:
    ctx, ex = campaign.ctx, campaign.ex
    market = campaign.ds.features["market_id"].to_numpy()
    last = campaign.ds.features["last_px"].to_numpy()
    offset = campaign.cfg.execution.base.limit_offset
    out = []
    for k, (r, direction) in enumerate(zip(rows.tolist(), np.asarray(d).tolist())):
        y = ctx.y[r]
        if ctx.split[r] != split or y != y:
            continue
        token_last = last[r] if direction == 1 else 1 - last[r]
        limit = token_last + offset
        if model_limit is not None:
            limit = min(limit, float(model_limit[k]))
        idx = int(ex["obs_idx"][r])
        out.append(Signal(market[r], ctx.cluster[r], ctx.category[r], int(ctx.t[r]), idx, int(direction),
                          float(limit), int(y), int(ctx.resolved[r]), float(ctx.fee_rate[r])))
    return out


def limits(cfg, capital: float) -> RiskLimits:
    r = cfg.risk["portfolio"]
    return RiskLimits(capital, r["stake_fraction"], r["min_stake_usd"], r["max_stake_usd"],
                      r["max_cluster_exposure_fraction"], r["max_total_exposure_fraction"],
                      r["max_market_positions"])


def cluster_pnl_ci(trades: list, B: int, seed: int):
    by: dict[str, float] = {}
    for t in trades:
        by[t["cluster_id"]] = by.get(t["cluster_id"], 0.0) + t["pnl"]
    v = np.array(list(by.values()))
    if v.size < 2:
        return [None, None]
    rng = np.random.default_rng(seed)
    draws = v[rng.integers(0, v.size, (B, v.size))].sum(axis=1)
    return [float(np.quantile(draws, 0.025)), float(np.quantile(draws, 0.975))]


def _curve(res, points: int = 400) -> dict:
    n = len(res.equity_t)
    if n == 0:
        return {"t": [], "equity": [], "cash": [], "exposure": []}
    idx = np.unique(np.linspace(0, n - 1, min(points, n)).astype(int))
    return {k: [getattr(res, a)[i] for i in idx] for k, a in
            (("t", "equity_t"), ("equity", "equity"), ("cash", "cash"), ("exposure", "exposure"))}


def _contribution(trades: list, key: str, top: int = 15) -> dict:
    by: dict[str, float] = {}
    for t in trades:
        by[t[key]] = by.get(t[key], 0.0) + t["pnl"]
    return dict(sorted(by.items(), key=lambda kv: -abs(kv[1]))[:top])


def simulate(campaign, strategies: dict[str, str], random_replays: int = 30) -> dict:
    """`strategies` maps experiment id -> label explaining why it is shown."""
    cfg, store = campaign.cfg, campaign.ds.store
    if store is None:
        return {"available": False, "reason": "no order books: portfolio results would not be executable"}
    from ..validation.dataset import exec_params, execution_for
    base_p = exec_params(cfg)
    op_costs = cfg.risk["operating_cost_usd_per_month_scenarios"]
    out = {"available": True, "strategies": {}}
    for eid, label in strategies.items():
        if eid not in campaign.signals:
            continue
        rows, d, model_limit = campaign.signals[eid]
        entry = {"label": label, "splits": {}}
        for split in ("development", "validation"):
            sigs = make_signals(campaign, rows, d, model_limit, split)
            if not sigs:
                continue
            table = {}
            for capital in cfg.risk["portfolio"]["capital_scenarios_usd"]:
                res = run_portfolio(sigs, store, base_p, limits(cfg, capital))
                m = portfolio_metrics(res)
                m["net_pnl_ci95_cluster_bootstrap"] = cluster_pnl_ci(res.trades, 2000, cfg.seed)
                months = m["span_days"] / 30.0
                m["operating_cost_scenarios"] = {str(c): m["net_pnl"] - c * months for c in op_costs}
                m["breakeven_monthly_operating_cost"] = (m["net_pnl"] / months
                                                         if months > 0 and m["net_pnl"] > 0 else 0.0)
                table[str(capital)] = m
                if capital == 1000:
                    table["curve_1000"] = _curve(res)
                    table["by_category_1000"] = _contribution(res.trades, "category")
                    table["by_cluster_1000"] = _contribution(res.trades, "cluster_id")
            sensitivity = {}
            for name, ex_over, fee in (("base", {}, 1.0), ("latency_10s", {"latency_seconds": 10.0}, 1.0),
                                       ("latency_60s", {"latency_seconds": 60.0}, 1.0), ("fee_x0", {}, 0.0),
                                       ("fee_x2", {}, 2.0), ("liquidity_25pct", {"liquidity_factor": 0.25}, 1.0)):
                p = exec_params(cfg, **ex_over)
                use = sigs
                if "latency_seconds" in ex_over:  # the first causal book moves with latency
                    ex2 = execution_for(cfg, campaign.ds, **ex_over)
                    keep_ex, campaign.ex = campaign.ex, ex2
                    use = make_signals(campaign, rows, d, model_limit, split)
                    campaign.ex = keep_ex
                m = portfolio_metrics(run_portfolio(use, store, p, limits(cfg, 1000), fee_multiplier=fee))
                sensitivity[name] = {k: m[k] for k in ("net_pnl", "n_trades", "max_drawdown_usd", "fees")}
            table["sensitivity_1000"] = sensitivity
            # baseline: same timing and exposure, coin-flip direction
            rng = np.random.default_rng(cfg.seed)
            nets = []
            market_last = campaign.ds.features["last_px"].to_numpy()
            for _ in range(random_replays):
                flip = rng.integers(0, 2, len(rows)).astype(np.int8) * 2 - 1
                rs = make_signals(campaign, rows, flip, None, split)
                nets.append(portfolio_metrics(run_portfolio(rs, store, base_p, limits(cfg, 1000)))["net_pnl"])
            del market_last
            table["random_direction_baseline_1000"] = {
                "replays": random_replays, "median_net_pnl": float(np.median(nets)),
                "q05": float(np.quantile(nets, 0.05)), "q95": float(np.quantile(nets, 0.95))}
            entry["splits"][split] = table
        out["strategies"][eid] = entry
    return out
