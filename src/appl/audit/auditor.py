"""Independent audit. Its job is to invalidate results. It imports strategy code only to replay it,
and its criteria live here: strategy code cannot change them. A fragile candidate is downgraded.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..execution_simulation.fills import OK, BookStore, walk_book
from ..features.build import FORBIDDEN_COLUMNS, build_features
from ..normalization.marketlens import load_orders
from ..statistics import core as st
from ..strategies.registry import Columns, apply_variant, build_variants
from ..validation.dataset import Dataset, exec_params, execution_for, trades_as_observations
from ..validation.evaluate import per_signal, score, subset

FRAGILITY_SCENARIOS = ("latency_10s", "fee_x2", "liquidity_50pct", "missing_10pct_books", "without_top1_cluster")


def _result(name: str, passed: bool, detail) -> dict:
    return {"check": name, "passed": bool(passed), "detail": detail}


def check_no_outcome_columns(features: pl.DataFrame) -> dict:
    bad = sorted(FORBIDDEN_COLUMNS & set(features.columns))
    return _result("no outcome-bearing column in the feature table", not bad, bad)


def truncation_invariance(markets: pl.DataFrame, orders: pl.DataFrame, obs: pl.DataFrame, features: pl.DataFrame,
                          signals_cfg: dict, variants: list, quantile: float = 0.5) -> dict:
    """Rebuild features after deleting everything later than T (per category). Features and
    signals at or before T must be identical. Detects any use of future rows."""
    meta = markets.select("market_id", "category")
    o = orders.join(meta, on="market_id")
    mismatches, compared, signal_mismatch, signals_compared = {}, 0, 0, 0
    wallet_cols = {c for c in features.columns if c.startswith("w_")}
    for cat in sorted(markets["category"].unique().to_list()):
        sub = o.filter(pl.col("category") == cat)
        if sub.height < 20:
            continue
        T = int(sub["t_ms"].quantile(quantile, "lower"))
        ids = meta.filter(pl.col("category") == cat)["market_id"].implode()
        o_cut = sub.filter(pl.col("t_ms") <= T).drop("category")
        b_cut = obs.filter(pl.col("market_id").is_in(ids) & (pl.col("t_ms") <= T))
        rebuilt = build_features(markets.filter(pl.col("category") == cat), o_cut, b_cut,
                                 signals_cfg["percentile_window"], signals_cfg["min_prior_orders"],
                                 signals_cfg["vol_reference_window"])
        original = features.filter((pl.col("category") == cat) & (pl.col("t_ms") <= T))
        key = ["t_ms", "market_id", "seq"]
        a, b = original.sort(key), rebuilt.sort(key)
        if a.height != b.height:
            mismatches[f"{cat}:row_count"] = [a.height, b.height]
            continue
        compared += a.height
        for c in b.columns:
            if c == "row" or c in wallet_cols or not b.schema[c].is_numeric():
                continue
            x, y = a[c].cast(pl.Float64).to_numpy(), b[c].cast(pl.Float64).to_numpy()
            bad = ~(np.isclose(x, y, rtol=1e-9, atol=1e-9, equal_nan=True))
            if bad.any():
                mismatches[f"{cat}:{c}"] = int(bad.sum())
        for v in variants:
            r1, d1 = apply_variant(v, Columns(a))
            r2, d2 = apply_variant(v, Columns(b))
            signals_compared += len(r1)
            signal_mismatch += int(not (np.array_equal(r1, r2) and np.array_equal(d1, d2)))
    return _result("features and signals unchanged when the future is deleted",
                   compared > 0 and not mismatches and signal_mismatch == 0,
                   {"rows_compared": compared, "signals_compared": signals_compared,
                    "mismatching_columns": mismatches, "mismatching_signal_sets": signal_mismatch})


def check_causality(features: pl.DataFrame, ex: dict, latency_s: float) -> dict:
    t = features["t_ms"].to_numpy()
    have = ~np.isnan(ex["exec_t"])
    delay = ex["exec_t"][have] - t[have]
    ok = bool(have.any() and delay.min() >= latency_s * 1000)
    q = lambda p: float(np.quantile(delay, p) / 1000)  # noqa: E731
    return _result("every fill uses a book observed after decision time + latency", ok,
                   {"orders": int(have.sum()), "min_delay_s": float(delay.min() / 1000),
                    "median_effective_delay_s": q(0.5), "p90_effective_delay_s": q(0.9)})


def check_liquidity(features: pl.DataFrame, ex: dict, store: BookStore, factor: float, sample: int = 3000) -> dict:
    rows = np.flatnonzero(ex["status_yes"] == OK)
    rng = np.random.default_rng(0)
    rows = rng.choice(rows, size=min(sample, rows.size), replace=False)
    market, last = features["market_id"].to_numpy(), features["last_px"].to_numpy()
    violations = 0
    for r in rows:
        px, sz = store.token_ladder(market[r], int(ex["obs_idx"][r]), 1)
        available = sum(s for p, s in zip(px, sz) if p <= last[r] + 0.05 + 1e-9) * factor
        violations += int(ex["sh_yes"][r] > available + 1e-6)
    return _result("no simulated fill exceeds displayed liquidity inside the limit", violations == 0,
                   {"sampled": int(rows.size), "violations": violations})


def check_splits(ds: Dataset) -> list[dict]:
    per_cluster = ds.splits.group_by("cluster_id").agg(pl.col("split").n_unique().alias("n"))
    m = ds.manifest["splits"]
    chrono = (m["development"]["last_cluster_resolved_ms"] or 0) <= (m["validation"]["last_cluster_resolved_ms"] or
                                                                     float("inf"))
    final_ids = ds.splits.filter(pl.col("split") == "final")["market_id"]
    leaked = ds.outcomes.filter(pl.col("market_id").is_in(final_ids.implode())).height
    return [
        _result("each event cluster sits in exactly one split", int(per_cluster["n"].max()) == 1,
                {"clusters": per_cluster.height}),
        _result("splits are ordered by cluster resolution time", chrono, m),
        _result("research outcome table contains no final-period outcome", leaked == 0, {"leaked_rows": leaked}),
    ]


def stale_fill_bias(campaign, variant_ids=("S01-abs1000", "S02-pct99", "S03-PRIMARY", "S04-pct95-rv1800")) -> dict:
    """What a naive backtest ("fill at the last known book") would have reported on development."""
    ds, p = campaign.ds, exec_params(campaign.cfg)
    out = {}
    lat = int(p.latency_seconds * 1000)
    for eid in variant_ids:
        if eid not in campaign.signals:
            continue
        rows, d, _ = campaign.signals[eid]
        rec = per_signal(campaign.ctx, campaign.ex, rows, d)
        market, last = ds.features["market_id"].to_numpy(), ds.features["last_px"].to_numpy()
        t = campaign.ctx.t
        naive = np.full(len(rows), np.nan)
        for k, (r, direction) in enumerate(zip(rows.tolist(), d.tolist())):
            if not (rec["live"][k] and rec["split"][k] == "development"):
                continue
            b = ds.store.m[market[r]]
            i = int(np.searchsorted(b["t"], t[r] + lat, side="right")) - 1
            if i < 0 or b["crossed"][i] or not (b["ask"][i] - b["bid"][i] <= p.max_spread + 1e-9):
                continue
            px, sz = ds.store.token_ladder(market[r], i, direction)
            token_last = last[r] if direction == 1 else 1 - last[r]
            sh, cost = walk_book(px, sz, p.stake_usd, token_last + p.limit_offset, p.liquidity_factor)
            if sh >= p.min_shares:
                naive[k] = cost / sh
        both = ~np.isnan(naive) & rec["filled"]
        if not both.any():
            continue
        rate = campaign.ctx.fee_rate[rows][both]
        pay = rec["payoff"][both]
        w, cl = rec["weight"][both], rec["cluster"][both]
        net_naive = pay - naive[both] - rate * naive[both] * (1 - naive[both])
        out[eid] = {"signals_compared": int(both.sum()),
                    "mean_fill_causal": st.weighted_mean(rec["fill"][both], cl, w),
                    "mean_fill_naive": st.weighted_mean(naive[both], cl, w),
                    "net_causal": st.weighted_mean(rec["net"][both], cl, w),
                    "net_naive": st.weighted_mean(net_naive, cl, w)}
        out[eid]["optimism_cents_per_share"] = 100 * (out[eid]["net_naive"] - out[eid]["net_causal"])
    return out


def weighting_bias_on_real_data(campaign, variant_ids=("S11-L300-7c", "S11-L60-3c", "S16-w300-60",
                                                       "S03-PRIMARY")) -> dict:
    """Same signals, two estimators. The equal-cluster mean is biased (see statistics/core.py)."""
    out = {}
    for eid in variant_ids:
        if eid not in campaign.signals:
            continue
        rows, d, _ = campaign.signals[eid]
        rec = per_signal(campaign.ctx, campaign.ex, rows, d)
        rec = subset(rec, rec["split"] == "development")
        _, cm = st.cluster_means(rec["gross"], rec["cluster"])
        if cm.size:
            out[eid] = {"gross_equal_cluster_mean_BIASED": float(cm.mean()),
                        "gross_causal_weighting": st.weighted_mean(rec["gross"], rec["cluster"], rec["weight"])}
    return out


def placebo_random_direction(campaign, eid: str = "S02-pct95", replays: int = 200) -> dict:
    """Keep the timing of real signals, flip each direction by coin toss. About 5% of replays should
    look 'significant'. Many more would mean the test itself is broken."""
    rows, d, _ = campaign.signals[eid]
    rec = per_signal(campaign.ctx, campaign.ex, rows, d)
    m = (rec["split"] == "development") & ~np.isnan(rec["gross"])
    g, cl, w = rec["gross"][m], rec["cluster"][m], rec["weight"][m]
    rng = np.random.default_rng(campaign.cfg.seed)
    hits = 0
    for k in range(replays):
        flip = rng.integers(0, 2, g.size) * 2 - 1  # gross of the opposite token at mid is -gross
        _, s, _w = st.cluster_sums(g * flip, cl, w)
        hits += st.sign_flip_pvalue(s, 1000, k) < 0.05
    rate = hits / replays
    return _result("random-direction placebo stays near the 5% false positive rate", rate <= 0.10,
                   {"timing_taken_from": eid, "replays": replays, "share_p_below_05": rate})


def positive_control_oracle(campaign) -> dict:
    """A deliberately cheating signal that knows the outcome MUST look very profitable. If it did
    not, a null result could simply mean the scoring or the outcome join is broken."""
    ctx = campaign.ctx
    grid = campaign.grid[(ctx.split[campaign.grid] == "development") & ~np.isnan(ctx.y[campaign.grid])]
    d = np.where(ctx.y[grid] == 1, 1, -1).astype(np.int8)
    rec = per_signal(ctx, campaign.ex, grid, d, model_limit=np.ones(len(grid)))
    net = st.weighted_mean(rec["net"], rec["cluster"], rec["weight"])
    anti = per_signal(ctx, campaign.ex, grid, -d, model_limit=np.ones(len(grid)))
    anti_net = st.weighted_mean(anti["net"], anti["cluster"], anti["weight"])
    return _result("positive control: an outcome-peeking signal scores a large profit and its mirror a large loss",
                   net > 0.10 and anti_net < -0.10,
                   {"label": "CHEATING ON PURPOSE, not a strategy", "oracle_net_per_share": net,
                    "mirror_net_per_share": anti_net, "signals": int(len(grid))})


def pre_trade_quote_bias(campaign, variant_ids=("S01-abs1000", "S02-pct99", "S03-PRIMARY", "S04-pct95-rv1800",
                                                "S10-isolated-large", "S16-w300-60")) -> dict:
    """The common shortcut: assume the copier gets the quote shown just BEFORE the signal order."""
    ds, ctx = campaign.ds, campaign.ctx
    bid, ask = ds.features["pre_bid"].to_numpy(), ds.features["pre_ask"].to_numpy()
    out = {}
    for eid in variant_ids:
        if eid not in campaign.signals:
            continue
        rows, d, limit = campaign.signals[eid]
        rec = per_signal(ctx, campaign.ex, rows, d, model_limit=limit)
        m = (rec["split"] == "development") & rec["filled"] & rec["live"]
        shortcut = np.where(d == 1, ask[rows], 1 - bid[rows])
        m &= ~np.isnan(shortcut)
        if not m.any():
            continue
        rate = ctx.fee_rate[rows][m]
        px, cl, w = shortcut[m], rec["cluster"][m], rec["weight"][m]
        net_short = rec["payoff"][m] - px - rate * px * (1 - px)
        a, b = st.weighted_mean(rec["net"][m], cl, w), st.weighted_mean(net_short, cl, w)
        out[eid] = {"signals": int(m.sum()), "net_causal": a, "net_pre_trade_quote_shortcut": b,
                    "optimism_cents_per_share": 100 * (b - a)}
    return out


def thin_books(store: BookStore, obs: pl.DataFrame, share: float, seed: int) -> BookStore:
    rng = np.random.default_rng(seed)
    keep = rng.random(obs.height) >= share
    return BookStore(obs.filter(pl.Series(keep)))


def robustness(campaign, ids: list[str]) -> dict:
    """Re-score selected experiments under harsher and alternative assumptions."""
    cfg, ds = campaign.cfg, campaign.ds
    scenarios: dict[str, dict] = {"base": {"ex": campaign.ex}}
    for lat in cfg.execution.latency_scenarios_seconds:
        if lat != cfg.execution.base.latency_seconds:
            scenarios[f"latency_{lat:g}s"] = {"ex": execution_for(cfg, ds, latency_seconds=lat)}
    for lf in cfg.execution.liquidity_scenarios:
        if lf != 1.0:
            scenarios[f"liquidity_{int(lf * 100)}pct"] = {"ex": execution_for(cfg, ds, liquidity_factor=lf)}
    for fm in cfg.execution.fee_multiplier_scenarios:
        if fm != 1.0:
            scenarios[f"fee_x{fm:g}"] = {"ex": campaign.ex, "fee": fm}
    scenarios["limit_offset_2c"] = {"ex": execution_for(cfg, ds, limit_offset=0.02)}
    scenarios["max_spread_5c"] = {"ex": execution_for(cfg, ds, max_spread=0.05)}
    if ds.store is not None:
        saved = ds.store
        ds.store = thin_books(saved, ds.obs, 0.10, cfg.seed)
        scenarios["missing_10pct_books"] = {"ex": execution_for(cfg, ds)}
        ds.store = saved
    quality = ds.processed / "market_quality.parquet"
    good = None
    if quality.exists():
        q = pl.read_parquet(quality)
        good = np.array(q.filter(pl.col("completeness_score") >= 0.5)["market_id"].to_list(), dtype=object)

    out = {}
    for eid in ids:
        rows, d, limit = campaign.signals[eid]
        table = {}
        for name, sc in scenarios.items():
            rec = per_signal(campaign.ctx, sc["ex"], rows, d, fee_multiplier=sc.get("fee", 1.0), model_limit=limit)
            table[name] = _brief(rec)
        base = per_signal(campaign.ctx, campaign.ex, rows, d, model_limit=limit)
        if good is not None:
            table["high_completeness_markets_only"] = _brief(subset(base, np.isin(base["market"], good)))
        dev = subset(base, base["split"] == "development")
        if len(dev["t"]):
            cut = np.median(dev["t"])
            table["development_first_half"] = _brief(subset(base, (base["split"] == "development") & (base["t"] <= cut)))
            table["development_second_half"] = _brief(subset(base, (base["split"] == "development") & (base["t"] > cut)))
        for cat in sorted(set(base["category"].tolist())):
            table[f"excluding_{cat}"] = _brief(subset(base, base["category"] != cat))
        for split in ("development", "validation"):
            s = score(subset(base, base["split"] == split), None, B=200, P=200, seed=cfg.seed)
            for k in ("top1", "top5"):
                key = f"net_without_{k}_cluster" + ("s" if k == "top5" else "")
                table.setdefault(f"without_{k}_cluster", {})[split] = {"net": s.get(key)}
        fragile = []
        for split in ("development", "validation"):
            b = table["base"].get(split, {}).get("net")
            if b is None or b <= 0:
                continue
            for name in FRAGILITY_SCENARIOS:
                v = table.get(name, {}).get(split, {}).get("net")
                if v is not None and v <= 0:
                    fragile.append(f"{split}: net turns {v:+.4f} under {name}")
        out[eid] = {"scenarios": table, "fragile": fragile}
    return out


def _brief(rec: dict) -> dict:
    out = {}
    for split in ("development", "validation"):
        m = rec["split"] == split
        cl, w = rec["cluster"][m], rec["weight"][m]
        _, s, _ww = st.cluster_sums(rec["net"][m], cl, w)
        net = st.weighted_mean(rec["net"][m], cl, w)
        gross = st.weighted_mean(rec["gross"][m], cl, w)
        out[split] = {"net": None if net != net else net, "gross": None if gross != gross else gross,
                      "clusters": int(s.size), "filled": int(rec["filled"][m].sum())}
    return out


def questions(checks: list[dict], result: dict, rob: dict) -> list[dict]:
    """The fourteen audit questions, answered from the checks that actually ran."""
    def ok(fragment):
        found = [c for c in checks if fragment in c["check"]]
        return None if not found else all(c["passed"] for c in found)

    def yn(v, yes, no):
        return "NOT TESTED" if v is None else (yes if v else no)

    survivors = [e for e in result["experiments"] if e["executed"]
                 and (e["q"].get("development_net") or 1) < 0.10]
    clusters = result["split_manifest"]["splits"]
    total = sum(v["clusters"] for v in clusters.values())
    fragile = {k: v["fragile"] for k, v in rob.items() if v["fragile"]}
    return [
        {"q": "Was future information used?",
         "a": yn(ok("future is deleted"), "No leakage detected by the truncation test.", "LEAKAGE DETECTED.")},
        {"q": "Were data timestamps accurate?",
         "a": "Partly. Timestamps are monotonic per market, but book changes are stamped at the next trade, "
              "and the recorder is a third party that could not be reconciled against the exchange."
         if result["dataset"].startswith("marketlens") else
         "Block times with one-second resolution; not independently verified."},
        {"q": "Were market outcomes actually available when used?",
         "a": "Outcomes are used only for settlement and scoring. Wallet history and model training require "
              "resolved_ms strictly before the decision."},
        {"q": "Were wallet classifications point-in-time correct?",
         "a": "Not applicable: no wallet identifiers." if not result["wallets_available"]
         else "Wallet history only includes markets resolved before each decision (unit tested)."},
        {"q": "Were simulated prices realistically executable?",
         "a": yn(ok("book observed after"), "Fills use books observed after decision plus latency. Queue "
                 "position and market impact are NOT modeled.", "CAUSALITY VIOLATION.")
         if result["data_classification"].startswith("EXECUTION") else
         "NO. There are no order books: fills are proxies from later trades."},
        {"q": "Were transaction costs included?",
         "a": "Taker fees at the current published rates, with 0x and 2x scenarios. Historical rates unverified."},
        {"q": "Was enough liquidity available?",
         "a": yn(ok("displayed liquidity"), "No sampled fill exceeded displayed depth.", "VIOLATIONS FOUND.")},
        {"q": "Was a result driven by a single event?",
         "a": "See without_top1_cluster in the robustness table. Fragile: " + (str(fragile) if fragile else "none flagged")},
        {"q": "Was a result dependent on one wallet?",
         "a": "Not testable without wallet identifiers." if not result["wallets_available"] else "See report."},
        {"q": "Was a result dependent on one market category?",
         "a": "Validation holds a single category (see split manifest), so cross-category dependence cannot be "
              "excluded for anything seen in validation."},
        {"q": "Were there enough independent observations?",
         "a": f"No for historical validation: {total} event clusters in total, 200 are targeted."
         if total < 200 else f"{total} event clusters."},
        {"q": "Was the model selected after observing the test set?",
         "a": "No final-period outcome entered the research path."
         if not result["holdout"].get("opened") else "The holdout was opened once, after freezing."},
        {"q": "Does the improvement survive multiple testing correction?",
         "a": f"{len(survivors)} experiment(s) have development net-P&L BH q < 0.10 across all executed experiments."},
        {"q": "Could the observed performance be explained by chance?",
         "a": "For every experiment without q < 0.10 and a positive validation result: yes, chance is a "
              "sufficient explanation."},
    ]


def run(campaign, result: dict) -> dict:
    cfg, ds = campaign.cfg, campaign.ds
    checks = [check_no_outcome_columns(ds.features)]
    probe = [v for v in build_variants() if v.experiment_id in (
        "S01-abs1000", "S02-pct95", "S02-vol1h10", "S03-PRIMARY", "S10-n5-w60", "S11-L300-7c", "S13-band65-75",
        "S16-w300-80")]
    campaign.log("  audit: truncation invariance (rebuilds features) ...")
    orders = load_orders(ds.processed)
    feature_obs = ds.obs if ds.obs is not None else trades_as_observations(orders)
    checks.append(truncation_invariance(ds.markets, orders, feature_obs, ds.features,
                                        cfg.research["signals"], probe))
    checks.append(check_causality(ds.features, campaign.ex, cfg.execution.base.latency_seconds))
    if ds.store is not None:
        checks.append(check_liquidity(ds.features, campaign.ex, ds.store, cfg.execution.base.liquidity_factor))
    checks.extend(check_splits(ds))
    if "S02-pct95" in campaign.signals:
        checks.append(placebo_random_direction(campaign))
    checks.append(positive_control_oracle(campaign))
    bad_costs = []
    for e in result["experiments"]:
        for split, r in (e.get("results") or {}).items():
            a, n = r.get("after_exec"), (r.get("net") or {}).get("mean")
            if a is not None and n is not None and n > a + 1e-12:
                bad_costs.append((e["experiment_id"], split))
    checks.append(_result("net never exceeds the pre-fee result (fees are applied)", not bad_costs, bad_costs[:10]))

    eligible = [e for e in result["experiments"] if e["executed"] and e["experiment_id"] in campaign.signals
                and (e["results"]["development"]["net"]["clusters"] or 0)
                >= cfg.research["statistics"]["min_clusters_conclusive"]]
    top = sorted(eligible, key=lambda e: -e["results"]["development"]["net"]["mean"])[:5]
    ids = [e["experiment_id"] for e in top]
    ids += [e["experiment_id"] for e in result["experiments"] if e.get("status") == "PROMISING_RESEARCH"]
    if "S03-PRIMARY" in campaign.signals:
        ids.append("S03-PRIMARY")
    ids = list(dict.fromkeys(ids))
    campaign.log(f"  audit: robustness scenarios for {len(ids)} experiments ...")
    rob = robustness(campaign, ids)
    for e in result["experiments"]:
        if e.get("status") == "PROMISING_RESEARCH" and rob.get(e["experiment_id"], {}).get("fragile"):
            e["status"] = "INCONCLUSIVE"
            e["reason"] = "downgraded by audit as fragile: " + "; ".join(rob[e["experiment_id"]]["fragile"])
    if not all(c["passed"] for c in checks):
        for e in result["experiments"]:
            if e["executed"]:
                e["status"], e["reason"] = "INVALID_DATA", "a blocking audit check failed"
    return {"checks": checks, "all_passed": all(c["passed"] for c in checks), "robustness": rob,
            "top_development_ids": [e["experiment_id"] for e in top],
            "stale_fill_bias": stale_fill_bias(campaign) if ds.store is not None else {},
            "pre_trade_quote_bias": pre_trade_quote_bias(campaign) if ds.store is not None else {},
            "weighting_bias_on_real_data": weighting_bias_on_real_data(campaign)}
