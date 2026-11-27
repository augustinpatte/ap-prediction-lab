"""Extended V2 research report. Every number is read from experiments/results/v2_*.json or the ledger.

Evidence labels used throughout:
  FACT         observed historical fact from public data (counts, frequencies)
  ESTIMATE     statistical estimate with an event-cluster confidence interval
  SENSITIVITY  hypothetical simulation under assumed costs (no quotes exist for datasets A and B)
  EXECUTION    actual execution evidence. There is none: no order was placed, previewed or authenticated.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..config import Config
from ..ingestion.storage import DownloadLedger, dir_size_bytes

LEVEL_FOCUS = [0.85, 0.90, 0.95, 0.97, 0.98, 0.99]


def pct(x, d=1):
    return "n/a" if x is None else f"{100 * x:.{d}f}%"


def c_(x):
    return "n/a" if x is None else f"{100 * x:+.2f}c"


def ci(r, f=c_):
    return f"{f(r.get('diff_est'))} [{f(r.get('diff_lo'))}, {f(r.get('diff_hi'))}]"


def load(cfg: Config, name: str):
    p = cfg.path("experiments", "results", f"v2_{name}.json")
    return json.loads(p.read_text()) if p.exists() else None


def table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    return out


def build(cfg: Config) -> Path:
    cal, wal, man, con, mod, fin = (load(cfg, n) for n in ("calibration", "wallet", "management", "consistency", "models", "final"))
    if fin:     # show the GLOBAL q-values everywhere, not the per-run ones
        for blob in (cal, wal, man, con, mod):
            for r in (blob or {}).get("records", []):
                r["q"] = {s: fin["global_bh"][s]["q_by_id"].get(r["experiment_id"]) for s in ("development", "validation")}
    L = []
    a = L.append
    a("# AP Prediction Lab V2: extended research report")
    a("")
    a("Private research. Simulation only. No order was placed, previewed or authenticated. The owner's belief that an "
      "advantage may exist carries no weight here. An apparent advantage that disappears after realistic costs, "
      "independent validation or multiple-testing correction is not a validated advantage.")
    a("")
    a("Evidence labels: FACT (observed counts and frequencies), ESTIMATE (statistical, event-clustered), "
      "SENSITIVITY (hypothetical costs, no quotes exist), EXECUTION (none exists).")
    a("")
    # ---- conclusion -------------------------------------------------------------------------------
    a("## Conclusion")
    a("")
    if fin:
        g = fin["global_bh"]
        a(f"- {fin['n_registered']} experiments were registered (pre-registered cap {fin['hard_cap']}). Families: "
          + ", ".join(f"{k} {v['executed']}/{v['registered']} executed" for k, v in sorted(fin["families"].items())) + ".")
        for s in ("development", "validation"):
            a(f"- {s}: {g[s]['n_tests']} tests with enough clusters, {g[s]['raw_p_below_0.05']} with raw p below 0.05 "
              f"(about {g[s]['expected_raw_p_below_0.05_if_all_null']} expected if every null were true), "
              f"{g[s]['n_q_below_0.10']} with Benjamini-Hochberg q below 0.10.")
        a(f"- Calibration candidates passing development and validation: {len(fin['calibration_candidates_passing_dev_and_validation'])}; "
          f"after the global correction: {len(fin['candidates_after_global_correction'])}.")
        a(f"- Final holdout ({fin['holdout']['final_period'][0]} to {fin['holdout']['final_period'][1]}): **{fin['holdout']['status']}**.")
    else:
        a("- Finalize has not run: no global conclusion yet.")
    a("")
    # ---- calibration ------------------------------------------------------------------------------
    if cal:
        a("## 1. Statistical calibration (dataset A)")
        a("")
        a("Label: ESTIMATE for differences and intervals, FACT for counts, SENSITIVITY for net returns. Accuracy and "
          "economics are always reported separately: a high success rate is not a positive expected return.")
        a("")
        p1 = cal["primary_C1_P1"]
        a("### Primary question: contracts priced near 90 cents, 72 hours before scheduled end")
        a("")
        rows = []
        for name, res in p1.items():
            for s in ("development", "validation"):
                r = res[s]
                rows.append([name, s, r["n_obs"], r.get("diff_n_clusters"), pct(r.get("mean_q")), pct(r.get("freq")), ci(r),
                             c_((r.get("net_buy") or {}).get("est")), c_((r.get("net_complement") or {}).get("est"))])
        L += table(["variant", "split", "obs", "events", "avg price", "frequency", "freq minus price [95% CI]",
                    "net buy (base cost)", "net buy complement (base cost)"], rows)
        a("")
        main = p1["primary_calibration_subset_weighted"]
        d, v = main["development"], main["validation"]
        a("Reading rule, fixed before looking: the finding counts only if the interval excludes zero in both splits "
          "AND the net return lower bound is above zero in both at the base cost.")
        verdict = []
        key = "net_buy" if (d.get("diff_est") or 0) > 0 else "net_complement"     # direction fixed by the development sign
        for s, r in (("development", d), ("validation", v)):
            excl = r.get("diff_lo") is not None and (r["diff_lo"] > 0 or r["diff_hi"] < 0)
            net_ok = (r.get(key) or {}).get("lo", -1) > 0
            verdict.append(f"{s}: interval {'excludes' if excl else 'includes'} zero; {key} lower bound {'above' if net_ok else 'not above'} zero")
        a("- " + "; ".join(verdict) + ".")
        a("")
        a("### Actual frequencies for high-probability contracts (calibration subset, event-weighted)")
        a("")
        for h in ("72h", "24h", "7d"):
            rows = []
            for r in cal["records"]:
                pr = r["params"]
                if r["family"] == "C1_cells" and pr["horizon"] == h and pr["side"] == "A" and pr["level"] in LEVEL_FOCUS:
                    for s in ("development", "validation"):
                        x = r["results"][s]
                        rows.append([f"{pr['level']:.2f}", s, x["n_obs"], x.get("diff_n_clusters"), pct(x.get("mean_q")),
                                     pct(x.get("freq")), ci(x), f"{(r.get('q') or {}).get(s, None) if (r.get('q') or {}).get(s) is None else round(r['q'][s], 3)}",
                                     c_((x.get("net_buy") or {}).get("est")), c_((x.get("net_complement") or {}).get("est"))])
            a(f"**Horizon {h}**")
            a("")
            L += table(["level", "split", "obs", "events", "avg price", "frequency", "freq minus price [95% CI]", "q", "net buy", "net buy complement"], rows)
            a("")
        a("### All horizons, all levels: where the interval excludes zero")
        a("")
        rows = []
        for r in cal["records"]:
            if r["family"] != "C1_cells" or r["status"] != "executed":
                continue
            for s in ("development", "validation"):
                x = r["results"][s]
                if x.get("diff_lo") is not None and (x["diff_lo"] > 0 or x["diff_hi"] < 0):
                    rows.append([r["experiment_id"], s, x.get("diff_n_clusters"), ci(x), (r.get("q") or {}).get(s)])
        if rows:
            L += table(["cell", "split", "events", "diff [95% CI]", "BH q (calibration family)"], [[*x[:4], "n/a" if x[4] is None else f"{x[4]:.3f}"] for x in rows])
        else:
            a("No cell excludes zero in either split.")
        a("")
        a("### Frozen candidates")
        a("")
        c = cal["candidates"]
        a(f"{len(c)} cells passed the development screen (q below 0.10, net above zero, at least 30 events); "
          f"{len(cal['frozen_candidates_passing_both'])} also passed validation (same sign, p below 0.05, net above zero, at least 20 events).")
        if c:
            L += table(["cell", "direction", "dev q", "dev net", "val net", "val p", "passes validation"],
                       [[x["experiment_id"], x["direction"], f"{x['dev_q']:.3g}", c_(x["dev_net"]), c_(x["val_net"]),
                         "n/a" if x["val_p"] is None else f"{x['val_p']:.3g}", x["passes_validation"]] for x in c])
        a("")
        a("### Calibration models (fitted on development, scored on validation, lower loss than the market price is better)")
        a("")
        rows = [[r["experiment_id"], r["results"]["validation"]["diff_n_clusters"], f"{r['results']['validation']['brier_diff']['est']:+.5f} "
                 f"[{r['results']['validation']['brier_diff']['lo']:+.5f}, {r['results']['validation']['brier_diff']['hi']:+.5f}]",
                 f"{r['results']['validation']['logloss_diff']['est']:+.5f} [{r['results']['validation']['logloss_diff']['lo']:+.5f}, {r['results']['validation']['logloss_diff']['hi']:+.5f}]"]
                for r in cal["records"] if r["family"] == "C5_models"]
        L += table(["model", "events", "Brier difference vs market [95% CI]", "log loss difference vs market [95% CI]"], rows)
        a("")
        a("### Category and time dependence")
        a("")
        rows = []
        for r in cal["records"]:
            if r["family"] in ("C2_category", "C3_drift") and r["status"] == "executed":
                x = r["results"]["development"]
                y = r["results"].get("validation") or {}
                rows.append((x.get("diff_p") if x.get("diff_p") is not None else 1, r["experiment_id"], x, y, r))
        rows.sort(key=lambda t: t[0])
        a(f"Showing the 12 smallest development p-values of {len(rows)} executed category and drift tests. "
          "Most of these are expected to be noise at this test count.")
        a("")
        L += table(["test", "dev events", "dev diff [95% CI]", "dev p", "dev q", "val diff [95% CI]"],
                   [[t[1], t[2].get("diff_n_clusters"), ci(t[2]), f"{t[0]:.3g}", "n/a" if (t[4].get('q') or {}).get('development') is None else f"{t[4]['q']['development']:.3f}",
                     ci(t[3]) if t[3].get("diff_est") is not None else "n/a"] for t in rows[:12]])
        a("")
        a("### Calibration curves")
        a("")
        a("Reliability curves by category and horizon are in `reports/v2_calibration_curves.html` (interactive).")
        a("")
        a("### Liquidity and volatility regimes (activity proxy, not order-book liquidity)")
        a("")
        a("Dataset A has prices only. The 'activity' axis is the fraction of hourly steps with a price change in the previous "
          "72 hours, which is an ACTIVITY PROXY. Spread, depth and price impact are not observable here. Cuts are development medians "
          "within horizon and coarse price region.")
        a("")
        rows = []
        for r in cal["records"]:
            if r["family"] == "C4_regimes" and r["status"] == "executed":
                x, y = r["results"]["development"], r["results"].get("validation") or {}
                rows.append((x.get("diff_p") if x.get("diff_p") is not None else 1, r["experiment_id"], x, y))
        rows.sort(key=lambda t: t[0])
        L += table(["test", "dev events", "dev diff [95% CI]", "dev p", "val diff [95% CI]"],
                   [[t[1], t[2].get("diff_n_clusters"), ci(t[2]), f"{t[0]:.3g}", ci(t[3]) if t[3].get("diff_est") is not None else "n/a"] for t in rows[:12]])
        a("")
    # ---- wallet -----------------------------------------------------------------------------------
    if wal:
        a("## 2. Abnormal wallet activity (dataset B, taker side only)")
        a("")
        cv = wal["coverage"]
        a(f"Label: ESTIMATE. Coverage (FACT): {cv['trades']:,} trades, {cv['wallets']:,} wallets, {cv['markets']} markets, {cv['clusters']} event clusters; "
          f"{cv['trades_with_5_prior_trades']:,} trades have at least 5 earlier trades of the same wallet in the sample. Wallet history exists only "
          "inside this sample, so every 'relative to the wallet's own behaviour' feature is relative to a thin, partial history. "
          "Maker fills are invisible. No wallet wealth is inferred.")
        a("")
        a(f"Frozen thresholds from development trades: {json.dumps({k: round(v, 3) for k, v in wal['thresholds'].items()})}. "
          f"Assumptions: information lag {wal['assumptions']['info_lag_ms']} ms and latency {wal['assumptions']['latency_ms']} ms (ASSUMED), fill = first later trade "
          "(not an executable book). Spread and depth are not matched.")
        a("")
        a("### Abnormal behaviour versus matched ordinary trades: gross edge to resolution")
        a("")
        rows = []
        for r in wal["records"]:
            if r["family"] == "W_wallet" and r["params"]["outcome"] == "edge":
                for s in ("development", "validation"):
                    x = r["results"][s]
                    net = (x.get("edge_net") or {}).get("fee1.0", {})
                    rows.append([r["params"]["feature_group"], s, x.get("n_flagged"), x.get("diff_n_clusters"), c_(x.get("flagged_mean")),
                                 c_(x.get("control_mean")), ci(x), "n/a" if (r.get("q") or {}).get(s) is None else f"{r['q'][s]:.3f}",
                                 c_(net.get("est")) if net else "n/a"])
        L += table(["feature group", "split", "flagged trades", "events", "flagged edge", "matched control edge", "flagged minus control [95% CI]", "q", "flagged net of fee x1 and 1c slippage (SENSITIVITY)"], rows)
        a("")
        a("### Temporary versus persistent price impact")
        a("")
        a("Immediate impact is the trade's own mechanical move. P(h) is displacement still present after h. D(h) is movement after "
          "the trade's own impact (negative D means the impact reversed). Association only: market making, hedging, inventory rebalancing and "
          "manipulation cannot be separated from these data.")
        a("")
        for g in ("W1_size", "W2_size_new_exposure", "W3_size_reduction"):
            rows = []
            for o in ("P_1m", "P_15m", "P_1h", "P_24h", "D_1m", "D_15m", "D_1h", "D_24h"):
                rec = next((r for r in wal["records"] if r["experiment_id"] == f"W|{g}|{o}"), None)
                if rec:
                    x, y = rec["results"]["development"], rec["results"]["validation"]
                    rows.append([o, x.get("diff_n_clusters"), ci(x), ci(y) if y.get("diff_est") is not None else "n/a"])
            a(f"**{g}** (flagged minus matched controls)")
            a("")
            L += table(["outcome", "dev events", "development [95% CI]", "validation [95% CI]"], rows)
            a("")
        sk = wal.get("wallet_skill_vs_accounting")
        if sk:
            a("### Wallet forecasting skill versus accounting profitability (descriptive, in-sample)")
            a("")
            a("; ".join(f"{k}: {v if not isinstance(v, float) else round(v, 3)}" for k, v in sk.items()))
            a("")
        a("### Wallet feature x liquidity (turnover proxy) x volatility")
        a("")
        rows = []
        for r in wal["records"]:
            if r["family"] == "R_interaction" and r["status"] == "executed":
                x, y = r["results"]["development"], r["results"].get("validation") or {}
                rows.append((x.get("diff_p") if x.get("diff_p") is not None else 1, r["experiment_id"], x, y, r))
        rows.sort(key=lambda t: t[0])
        a(f"{len(rows)} executed interaction tests. Smallest development p-values:")
        a("")
        L += table(["test", "dev events", "dev diff [95% CI]", "dev p", "dev q", "val diff [95% CI]"],
                   [[t[1], t[2].get("diff_n_clusters"), ci(t[2]), f"{t[0]:.3g}", "n/a" if (t[4].get('q') or {}).get('development') is None else f"{t[4]['q']['development']:.3f}",
                     ci(t[3]) if t[3].get("diff_est") is not None else "n/a"] for t in rows[:10]])
        a("")
    # ---- consistency ------------------------------------------------------------------------------
    if con:
        a("## 3. Mathematical consistency (THEORETICAL only)")
        a("")
        a(con["labels"] + ". Without synchronized quotes and depth no observation here is executable. Costs not modelled: "
          + ", ".join(con["costs_not_modelled"]) + ".")
        a("")
        a("FACT counts: " + json.dumps(con["notes"]))
        a("")
        ex = con["notes"].get("exhaustive_72h", {})
        if ex.get("complete_neg_risk_events_with_prices") and ex.get("events_with_exactly_one_winner") == ex["complete_neg_risk_events_with_prices"]:
            a("How to read the exhaustive-set rows: every complete set in the sample had exactly one winner, so the basket's gross P&L equals the "
              "absolute deviation |sum of prices - 1| BY IDENTITY. The tiny p-values at zero spread therefore test nothing about information; they "
              "restate that last-trade prices of the legs do not add to one. Whether any of it could be captured depends on quotes, depth and quantity "
              "for every leg at one moment, which dataset A cannot show. Watch how fast the net column falls as the assumed half-spread per leg grows.")
            a("")
        rows = []
        for r in con["records"]:
            for s in ("development", "validation"):
                x = r["results"][s]
                if x.get("diff_n_clusters"):
                    rows.append([r["experiment_id"], s, x.get("n_events", x.get("n_signals")), x.get("diff_n_clusters"), ci(x, lambda z: "n/a" if z is None else f"{z:+.4f}"),
                                 "n/a" if x.get("gross_mean") is None else f"{x['gross_mean']:+.4f}", x.get("classification", "")[:12]])
        L += table(["test", "split", "n", "events", "net basket P&L per basket [95% CI]", "gross mean", "class"], rows)
        a("")
        a("Not testable here: cross-venue equivalents (no second venue on the allowlist).")
        a("")
    # ---- management -------------------------------------------------------------------------------
    if man:
        a("## 4. Simulated position management (identical entries under every policy)")
        a("")
        a(f"Label: SENSITIVITY. No real quotes exist; costs are an assumed half-spread plus the documented fee formula. Positions per set: {json.dumps(man['n_positions'])}. "
          "Drawdown is sequential by close time (no concurrency model), a lower bound.")
        a("")
        a("Reading note: the complement hedge and the sale have identical expected value in this model (symmetric fee, same post-trigger price); they differ "
          "in capital tied up (extra capital column) and in the cash flows, not in expected P&L.")
        a("")
        for name in ("E1", "E2"):
            rows = []
            for r in man["records"]:
                if r["params"]["entry_set"] == name and r["params"]["metric"] == "EV":
                    for s in ("development", "validation"):
                        x = r["results"].get(s)
                        if x:
                            rows.append([r["params"]["policy"], s, x["n_positions"], x["diff_n_clusters"], c_(x["diff_est"]) + f" [{c_(x['diff_lo'])}, {c_(x['diff_hi'])}]",
                                         f"{x['turnover_share']:.2f}", f"{x['exit_failed_share']:.2f}", c_(x["profit_given_up_per_share"]), f"{x['mean_extra_capital_per_share']:.3f}",
                                         f"{x['es5_policy_usd']:+.2f} vs {x['es5_hold_usd']:+.2f}", f"{x['maxdd_policy_usd']:.1f} vs {x['maxdd_hold_usd']:.1f}"])
            if rows:
                a(f"**Entry set {name}** (change in net expected value per share versus hold)")
                a("")
                L += table(["policy", "split", "positions", "events", "EV change [95% CI]", "turnover", "exit failed", "profit given up", "extra capital/share", "ES 5% (USD, policy vs hold)", "max drawdown (USD, policy vs hold)"], rows)
                a("")
        if man.get("stress_exit_spread_E1_development"):
            a("Exit-cost stress (E1, development), change in EV per share when exits cost 1x, 2x, 4x the entry half-spread: "
              + json.dumps({k: {p: c_(v['est']) for p, v in d.items()} for k, d in man["stress_exit_spread_E1_development"].items()}))
            a("")
        sg = man.get("safeguards") or {}
        if sg:
            a("## 5. Portfolio safeguards (controlled comparison on identical signals, SENSITIVITY)")
            a("")
            for s, blk in sg.items():
                rows = []
                for n, r in blk["controlled_comparison"].items():
                    dp = r.get("d_pnl_vs_none")
                    dd = r.get("d_max_drawdown_vs_none")
                    rows.append([n, r["positions"], f"{r['pnl']:+.1f}", f"{r['max_drawdown']:.1f}", f"{r['worst_day']:+.1f}",
                                 "base" if dp is None else f"{dp['est']:+.1f} [{dp['lo']:+.1f}, {dp['hi']:+.1f}]",
                                 "base" if dd is None else f"{dd['est']:+.1f} [{dd['lo']:+.1f}, {dd['hi']:+.1f}]", json.dumps(r["refused"])])
                a(f"**{s}** ({blk['n_signals']} signals)")
                a("")
                L += table(["safeguard", "positions", "P&L (USD)", "max drawdown", "worst day", "P&L change vs none [95% CI]", "drawdown change vs none [95% CI]", "refused"], rows)
                a("")
                a("Stress (P&L / drawdown, no safeguards versus all): " + json.dumps({k: {m: round(x, 1) for m, x in v.items()} for k, v in blk["stress"].items()}))
                a("")
    # ---- models -----------------------------------------------------------------------------------
    if mod and mod.get("validation_scores"):
        a("## 6. Combined models and ablation (dataset B)")
        a("")
        a(f"Observations: {json.dumps(mod['n_obs'])} (events {json.dumps(mod['n_events'])}). Validation scores (event-weighted): ")
        a("")
        L += table(["model", "Brier", "log loss"], [[k, f"{v['brier']:.5f}", f"{v['logloss']:.5f}"] for k, v in mod["validation_scores"].items()])
        a("")
        L += table(["comparison", "events", "Brier difference [95% CI]", "log loss difference [95% CI]", "q"],
                   [[r["experiment_id"], r["results"]["validation"]["diff_n_clusters"],
                     f"{r['results']['validation']['brier']['est']:+.5f} [{r['results']['validation']['brier']['lo']:+.5f}, {r['results']['validation']['brier']['hi']:+.5f}]",
                     f"{r['results']['validation']['logloss']['est']:+.5f} [{r['results']['validation']['logloss']['lo']:+.5f}, {r['results']['validation']['logloss']['hi']:+.5f}]",
                     "n/a" if (r.get('q') or {}).get('validation') is None else f"{r['q']['validation']:.3f}"] for r in mod["records"]])
        a("")
        a("Negative differences mean the first model has lower loss. Rule fixed beforehand: keep added complexity only if the upper bound of the "
          "loss difference is below zero.")
        a("")
    # ---- platforms --------------------------------------------------------------------------------
    a("## 7. Verified official API capabilities and platform compatibility")
    a("")
    a("See `docs/feasibility.md` (read from the official documentation on 2026-11-27, nothing authenticated was called). Summary: both platforms "
      "offer official programmatic trading interfaces with signed authentication; the United States is close-only on the international API; "
      "Polymarket US exposes no public wallet-level data, so the wallet engine cannot be replicated there; calibration findings from the "
      "international platform are not assumed to transfer (different participants, fees, price semantics and settlement). Only simulated execution exists in this project.")
    a("")
    # ---- resources --------------------------------------------------------------------------------
    a("## 8. Resource consumption")
    a("")
    led = DownloadLedger(cfg.path("data", "download_ledger.json"))
    rows = [[e["label"], f"{e['bytes'] / 1e6:.1f} MB", e.get("note", "")[:90]] for e in led.entries]
    L += table(["download entry", "bytes", "note"], rows)
    a("")
    a(f"Total downloaded (all runs, including two estimates): {led.total() / 1e9:.2f} GB of {cfg.budgets.max_download_gb} GB. "
      f"Disk under data/: {dir_size_bytes(cfg.path('data')) / 1e9:.2f} GB of {cfg.budgets.max_storage_gb} GB.")
    a("")
    for nm, p in (("A research raw", cfg.path("data", "raw", "priceset")), ("A protected raw (sealed period)", cfg.path("data", "protected", "priceset")),
                  ("A processed", cfg.path("data", "processed", "priceset")), ("B raw", cfg.path("data", "raw", "walletset")),
                  ("B processed", cfg.path("data", "processed", "walletset"))):
        a(f"- {nm}: {dir_size_bytes(p) / 1e6:.0f} MB")
    a("")
    # ---- limitations ------------------------------------------------------------------------------
    a("## 9. Data and execution limitations")
    a("")
    for t in [
        "Dataset A has prices only: no spreads, depth or quotes. All net returns are SENSITIVITY simulations under assumed costs and the fee schedules differ between sources (fee multiplier grid 0, 1, 2).",
        "History prices are assumed trade-derived (undocumented); grids are filled at every interval, so a flat run does not prove that no trade occurred.",
        "The scheduled end E is the latest value in the listing; it may have been edited after the decision time. closedTime is used only to check that a market was still open.",
        "Listing is the first K events by ascending event id inside each (tag, day) slice: related to creation time, assumed unrelated to outcomes.",
        "Dataset B is taker-only: maker wallets and fills are missing. Wallet history exists only inside the sample, so relative-size features rest on thin history.",
        "Fills in dataset B studies are the first later trade (proxy), not book fills. Information lag and latency are assumed (2 s each).",
        "No sealed holdout exists for dataset B studies; a wallet candidate would require prospective data (dataset D) or new final-period downloads.",
        "Consistency screens are theoretical: no synchronized quotes, depth or quantities. Nothing is risk-free.",
        "Dataset C (order books) is not extended in V2; real-quote validation is outstanding for anything that ever survives.",
        "Dataset D (prospective observation) is not started: no frozen candidate exists."]:
        a(f"- {t}")
    a("")
    # ---- failures ---------------------------------------------------------------------------------
    a("## 10. All failed hypotheses")
    a("")
    a("The complete list of every registered experiment, with its status and q values, is in `experiments/results/registry.jsonl` (campaign V2) and "
      "`experiments/results/v2_*.json`. Nothing was deleted. Summary by family:")
    a("")
    if fin:
        L += table(["family", "registered", "executed", "under-powered"], [[k, v["registered"], v["executed"], v["insufficient"]] for k, v in sorted(fin["families"].items())])
    a("")
    out = cfg.path("reports", "v2_report.md")
    out.parent.mkdir(exist_ok=True)
    text = "\n".join(L) + "\n"
    assert "—" not in text
    out.write_text(text)
    _curves_html(cfg, cal)
    return out


def _curves_html(cfg: Config, cal) -> None:
    if not cal:
        return
    import plotly.graph_objects as go
    from plotly.offline import get_plotlyjs
    rows = cal["curves"]
    parts = []
    for h in ("30d", "14d", "7d", "72h", "24h", "6h", "1h"):
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=[0, 1], y=[0, 1], mode="lines", line=dict(dash="dash", color="#888"), name="perfect calibration"))
        for cat in sorted({r["category"] for r in rows}):
            pts = [r for r in rows if r["horizon"] == h and r["category"] == cat and r["split"] == "development" and r["clusters"] >= 5]
            if pts:
                fig.add_trace(go.Scatter(x=[r["mean_q"] for r in pts], y=[r["freq"] for r in pts], mode="lines+markers",
                                         name=cat, line=dict(width=3 if cat == "ALL" else 1.2),
                                         text=[f"{r['clusters']} events" for r in pts]))
        fig.update_layout(title=f"Reliability, horizon {h}, development split (points with at least 5 events)", template="plotly_white",
                          xaxis_title="average market price", yaxis_title="observed frequency", height=480)
        parts.append(fig.to_html(full_html=False, include_plotlyjs=False, config={"displaylogo": False}))
    html = ("<html><head><meta charset='utf-8'><title>V2 calibration curves</title></head><body style='font-family:sans-serif;max-width:980px;margin:auto'>"
            "<h1>V2 calibration curves</h1><p>Generated from experiments/results/v2_calibration.json. Development split only; validation is in the report tables.</p>"
            f"<script>{get_plotlyjs()}</script>" + "".join(parts) + "</body></html>")
    cfg.path("reports", "v2_calibration_curves.html").write_text(html)
