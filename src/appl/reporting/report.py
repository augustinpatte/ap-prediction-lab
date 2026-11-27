"""Markdown executive report, generated from saved results."""
from __future__ import annotations

import json
from pathlib import Path

from ..config import Config
from .summary import data_inventory, load_campaign, summarize


def c_(x) -> str:
    return "n/a" if x is None else f"{100 * x:+.2f}c"


def exp_line(e: dict, split: str) -> str:
    r = e["results"][split]
    n, g = r["net"], r.get("gross") or {}
    ci = n.get("ci") or [None, None]
    q = (e.get("q") or {}).get(f"{split}_net")
    return (f"`{e['experiment_id']}`: gross {c_(g.get('mean'))}, net after fees and execution {c_(n.get('mean'))} "
            f"per share, 95% CI [{c_(ci[0])}, {c_(ci[1])}], {n.get('clusters')} event clusters, "
            f"{r.get('n_filled')} fills, BH q = {'n/a' if q is None else f'{q:.2f}'}")


def build(cfg: Config, dataset: str = "marketlens") -> Path:
    c = load_campaign(cfg, dataset)
    s = summarize(cfg, c)
    inv = data_inventory(cfg, dataset)
    q = inv["quality"] or {}
    sp = c["split_manifest"]["splits"]
    prim = s["primary"]
    t = c["primary_two_by_two"]
    L = []
    a = L.append
    a("# AP Prediction Lab: executive report")
    a("")
    a(f"Run `{c['run_id']}`, dataset `{c['dataset_version']}`, features `{c['feature_version']}`, "
      f"config `{c['config_hash'][:12]}`, seed {c['seed']}. Data class: {c['data_classification']}.")
    a("")
    a(f"## Conclusion: {s['decision']}")
    a("")
    a(s["decision_text"])
    a("")
    a("This is not proof that no advantage exists. The sample is small and the test can only see large edges "
      "(see Power below).")
    a("")
    a("## Data")
    a("")
    a(f"- Markets: {inv['markets']:,}. Event clusters: {inv['events_clusters']} (target for serious conclusions: 200).")
    a(f"- Trade rows: {inv['trade_rows']:,}. Reconstructed taker orders: {inv['taker_orders']:,}. "
      f"Book observations: {inv['book_observations']:,}. Wallets: {inv['wallets']}.")
    a(f"- Coverage: {inv['first_trade_utc']} to {inv['last_trade_utc']}, discontinuous.")
    a(f"- Storage under data/: {inv['storage_bytes_data'] / 1e6:.0f} MB (raw {inv['storage_bytes_raw'] / 1e6:.0f} MB). "
      f"Budget: {inv['storage_budget_gb']} GB.")
    rec = inv["reconciliation"]
    if rec:
        a(f"- Reconciliation against the publisher manifest (rows and market files): "
          f"{'all chapters match' if rec['all_match'] else 'MISMATCH'}.")
    if q:
        side = q["share_side_consistent_two_sided_books"]
        side_text = ("taker side could not be checked (no books)" if side is None else
                     f"taker side consistent with the book on {100 * side:.1f}% of orders with a two-sided "
                     f"uncrossed book; {100 * q['share_orders_crossed_book']:.1f}% of orders saw a crossed book")
        mapping = q["outcome_mapping_check_research_splits"]
        a(f"- Quality: {side_text}; outcome mapping agreed with final prices in {mapping['agree']:,} of "
          f"{mapping['checked']:,} research-split markets.")
    rc_path = cfg.path("reports", "reconciliation.json")
    if dataset == "marketlens" and rc_path.exists():
        rc = json.loads(rc_path.read_text())
        rv, bt = rc["raw_vs_processed"], rc["btc_vs_binance"]
        a(f"- Independent re-read of {rv['markets_sampled']} sampled raw files ({rv['raw_trade_rows_checked']:,} "
          f"trade rows): {len(rv['mismatching_markets'])} markets with mismatching totals.")
        if bt.get("available"):
            a(f"- Approximate external outcome check, Bitcoin markets against the Binance tape: {bt['agree']} of "
              f"{bt['checked']} agree. Median move in disagreements: {bt['median_abs_move_bp_disagreements'] or 0:.1f} "
              f"basis points, against {bt['median_abs_move_bp_all']:.1f} across all windows.")
        a("- NOT reconciled against Polymarket's own API or the blockchain: neither was reachable.")
    for name, v in sp.items():
        a(f"- Split {name}: {v['clusters']} clusters, {v['markets_by_category']}.")
    a("")
    a("## Experiments")
    a("")
    a(f"- Families defined: {s['families_implemented']}. Families executed on real data: {s['families_executed']}.")
    a(f"- Registered: {s['n_registered']}. Executed: {s['n_executed']}. Statuses: {s['status_counts']}.")
    a(f"- With at least {cfg.research['statistics']['min_clusters_conclusive']} development clusters: "
      f"{s['n_eligible']}; of those, net positive in development: {s['n_eligible_dev_net_positive']}.")
    a(f"- Development gross edge: {s['n_gross_raw_p_below_05']} of {s['n_gross_tests']} tests had raw p < 0.05 "
      f"(chance alone predicts about {0.05 * s['n_gross_tests']:.0f}). After BH correction at q < 0.10: "
      f"{s['n_dev_gross_q_below_10']} gross, {s['n_dev_net_q_below_10']} net.")
    pbo = c["overfitting"]["pbo"].get("pbo")
    dsr = c["overfitting"]["deflated_sharpe"]
    shown = lambda v: "n/a" if v is None else f"{v:.2f}"  # noqa: E731
    a(f"- Probability of backtest overfitting (CSCV): {shown(pbo)}. Deflated Sharpe of the best development "
      f"strategy ({dsr.get('strategy', 'n/a')}): {shown(dsr.get('dsr'))} (evidence would need about 0.95).")
    a("")
    a("## Best results")
    a("")
    a("Reading note: headline gross covers every signal with an uncrossed book at execution time; headline net "
      "covers only filled orders. They are different samples, so net can exceed gross when the price limit or "
      "spread filter rejects signals that went on to lose. On the same filled trade, net is always below gross.")
    a("")
    a("")
    if s["best_dev"]:
        a(f"- Best development (selected on development, so optimistic): {exp_line(s['best_dev'], 'development')}.")
        a(f"  The same rule on validation: {exp_line(s['best_dev'], 'validation')}.")
    if s["best_val"]:
        a(f"- Best validation among rules with 10+ clusters (also a selection after looking, so it is NOT an "
          f"independent validation): {exp_line(s['best_val'], 'validation')}. "
          f"On development: {exp_line(s['best_val'], 'development')}.")
    a(f"- Independently validated candidates: {s['status_counts'].get('PROMISING_RESEARCH', 0)}.")
    odd = [e for e in c["experiments"] if e["executed"] and ((e.get("q") or {}).get("validation_net") or 1) < 0.10
           and (e["results"]["validation"]["net"]["mean"] or 0) > 0]
    if odd:
        a(f"- Not hidden: {len(odd)} rule(s) have net BH q < 0.10 on VALIDATION. The pre-registered gates require "
          f"development evidence first, and these are their development results: " + "; ".join(
              f"`{e['experiment_id']}` validation {c_(e['results']['validation']['net']['mean'])} on "
              f"{e['results']['validation']['net']['clusters']} clusters, development "
              f"{c_(e['results']['development']['net']['mean'])} on "
              f"{e['results']['development']['net']['clusters']}" for e in odd) + ".")
    a(f"- Final holdout: {c['holdout'].get('status')}. {c['holdout'].get('reason', '')}")
    a("")
    a("## Primary hypothesis (pre-registered): large directional trades in stable markets")
    a("")
    for split in ("development", "validation"):
        r = prim["results"][split]
        a(f"- {split}: {exp_line(prim, split)}.")
        mc = r.get("vs_matched_control") or {}
        inter = t[split]["interaction"]["gross"]
        a(f"  Minus matched controls: {c_(mc.get('mean'))} CI [{c_(mc.get('ci', [None, None])[0])}, "
          f"{c_(mc.get('ci', [None, None])[1])}]. Size x stability interaction: {c_(inter['mean'])} "
          f"CI [{c_(inter['ci'][0])}, {c_(inter['ci'][1])}].")
    lows = [t[s_]["interaction"]["gross"]["ci"][0] for s_ in ("development", "validation")]
    vol_text = ("The size x stability interaction has a 95% CI above zero in both periods."
                if all(x is not None and x > 0 for x in lows)
                else "No evidence that low volatility adds information beyond trade size.")
    a(f"- Verdict: **{prim['status']}**. {prim['reason']}. {vol_text}")
    a("")
    a("## Power: what this study could and could not see")
    a("")
    a(f"- Primary test, development: smallest net edge detectable with 80% power is about "
      f"{c_(prim['results']['development']['net']['mde80'])} per share.")
    a(f"- Median across eligible rules: {c_(s['median_mde80_net_eligible'])}.")
    a(f"- A coin-flip direction at the same moments nets a median of {c_(s['median_random_direction_net'])} per share. "
      f"That is the cost hurdle.")
    if s["clusters_needed_primary"]:
        a("- Rough event clusters needed for the primary rule to detect a net edge of 1c / 2c / 3c: "
          + " / ".join(f"{v:,}" for v in s["clusters_needed_primary"].values())
          + ". This scales the current variance, which will differ in other categories.")
    if (s["median_mde80_net_eligible"] or 0) > 0.02:
        a("- An edge of a few cents, which would matter economically, cannot be ruled out.")
    a("")
    a("## Costs, drawdowns and capital")
    a("")
    port = c.get("portfolio") or {}
    if port.get("available"):
        for eid, entry in port["strategies"].items():
            a(f"### {eid}")
            a(entry["label"])
            a("")
            a("| Split | Capital | Trades | Gross P&L | Fees | Net P&L | Net 95% CI | Max DD | Stress DD | "
              "Net after $50/mo |")
            a("|---|---|---|---|---|---|---|---|---|---|")
            for split, tab in entry["splits"].items():
                for cap, m in tab.items():
                    if not cap.isdigit():
                        continue
                    ci = m["net_pnl_ci95_cluster_bootstrap"]
                    cis = "n/a" if ci[0] is None else f"{ci[0]:.0f} to {ci[1]:.0f}"
                    a(f"| {split} | {int(cap):,} | {m['n_trades']} | {m['gross_pnl_before_fees']:.2f} | "
                      f"{m['fees']:.2f} | {m['net_pnl']:.2f} | {cis} | {m['max_drawdown_usd']:.2f} | "
                      f"{m['stress_drawdown_usd']:.2f} | {m['operating_cost_scenarios']['50']:.2f} |")
            a("")
            dev = entry["splits"].get("development")
            if dev:
                m, sens = dev["1000"], dev["sensitivity_1000"]
                base = dev["random_direction_baseline_1000"]
                skipped = m["rejects"].get("market_position_limit", 0)
                a(f"How to read the $1,000 development line: net {m['net_pnl']:.0f} USD. Without its best event: "
                  f"{m['pnl_without_top1_cluster']:.0f}. Without its best five: {m['pnl_without_top5_clusters']:.0f}. "
                  f"Random direction at the same moments: 5th to 95th percentile {base['q05']:.0f} to "
                  f"{base['q95']:.0f}. With 60s latency instead of 2s: {sens['latency_60s']['net_pnl']:.0f}. "
                  f"The portfolio takes one position per market ({skipped} later signals skipped) and stakes "
                  f"dollars, not shares, so it is a different sample from the per-share statistic and its sign "
                  f"can differ.")
                if sens["latency_60s"]["net_pnl"] > m["net_pnl"]:
                    a("A slower copier doing better than a fast one is not what an information edge looks like.")
                a("")
    if port.get("available"):
        a("USD. Rewards excluded. The portfolio tables show scale effects, not expected income."
          + ("" if s["status_counts"].get("PROMISING_RESEARCH") else
             " No strategy passed, so no break-even capital is meaningful."))
    else:
        a(f"Not simulated: {port.get('reason', 'not computed')}.")
    a("")
    a("## Failed hypotheses")
    a("")
    fam: dict[str, dict] = {}
    for e in c["experiments"]:
        f = fam.setdefault(f"{e['family']} {e['family_name']}", {})
        f[e["status"]] = f.get(e["status"], 0) + 1
    a("| Family | Outcome |")
    a("|---|---|")
    for k, v in sorted(fam.items()):
        a(f"| {k} | {', '.join(f'{n} {s_}' for s_, n in sorted(v.items()))} |")
    a("")
    ml = [e for e in c["experiments"] if e.get("predictive")]
    worse = sum(1 for e in ml for sp_ in e["predictive"].values()
                if (sp_.get("brier_improvement_vs_mid_at_t0") or {}).get("ci", [0, 0])[1] < 0)
    total = sum(len(e["predictive"]) for e in ml)
    better = sum(1 for e in ml for sp_ in e["predictive"].values()
                 if (sp_.get("brier_improvement_vs_mid_at_t0") or {}).get("ci", [0, 0])[0] > 0)
    a(f"Models: of {total} out-of-sample model/split comparisons, {better} beat the market price with a 95% CI "
      f"above zero and {worse} were worse with a CI below zero.")
    a("")
    a("## Audit")
    a("")
    for k in c["audit"]["checks"]:
        a(f"- {'PASS' if k['passed'] else 'FAIL'}: {k['check']}")
    a("")
    for item in c["audit"]["questions"]:
        a(f"- **{item['q']}** {item['a']}")
    a("")
    a("## Limitations")
    a("")
    for x in c["limitations"]:
        a(f"- {x}")
    a("- See docs/limitations.md for the full list, including Amendment 1 and disclosures.")
    a("")
    a("## Tests")
    a("")
    junit = cfg.path("reports", "tests.xml")
    if junit.exists():
        import xml.etree.ElementTree as ET
        suites = ET.parse(junit).getroot()
        suite = suites if suites.tag == "testsuite" else suites[0]
        total, failed, errors, skipped = (int(suite.get(k, 0)) for k in ("tests", "failures", "errors", "skipped"))
        a(f"{total - failed - errors - skipped} passed, {failed} failed, {errors} errors, {skipped} skipped "
          f"(of {total}).")
    else:
        a("No test result file. Run: `.venv/bin/python -m pytest -q --junitxml=reports/tests.xml`")
    rerun = cfg.path("reports", "audit_rerun.json")
    if rerun.exists():
        rr = json.loads(rerun.read_text())
        a(f"Reproducibility (`audit-results`, run `{rr['saved_run_id']}`): {rr['experiments_compared']} experiments "
          f"recomputed, {len(rr['differences'])} differences.")
    a("")
    a("## Blockers")
    a("")
    if dataset.startswith("marketlens"):
        a("- Polymarket's APIs and every external archive were blocked by the build environment's network "
          "policy (proxy 403). Not bypassed. Result: no wallet data.")
        a("- Adding two candidate GitHub repositories was denied by the session's permission system. "
          "Not bypassed.")
        a("- Polymarket's terms of use were not retrieved.")
    else:
        a("- Not assessed automatically for this dataset. See docs/source_audit.md.")
    a("")
    a("## Money and storage")
    a("")
    a(f"Money spent on data, services or infrastructure: 0 USD. Data on disk: "
      f"{inv['storage_bytes_data'] / 1e6:.0f} MB of a {inv['storage_budget_gb']} GB budget.")
    a("")
    a("## Next research, in priority order")
    a("")
    log = cfg.path("docs", "research_log.md")
    if log.exists() and "## Prioritized next research" in log.read_text():
        a(log.read_text().split("## Prioritized next research", 1)[1].strip())
    a("")
    a("## Reproduce")
    a("")
    a("```bash")
    for cmd in ("bash scripts/setup.sh", ".venv/bin/python -m appl research-all",
                ".venv/bin/python -m appl audit-results",
                ".venv/bin/python -m pytest -q --junitxml=reports/tests.xml",
                ".venv/bin/python scripts/independent_check.py", ".venv/bin/python -m appl generate-report"):
        a(cmd)
    a("```")
    a("")
    a("Files: reports/executive_report.md, reports/dashboard.html, reports/data_quality.json, "
      "reports/reconciliation.json, reports/synthetic_calibration.json, experiments/results/registry.jsonl, "
      "docs/.")
    suffix = "" if dataset == "marketlens" else f"_{dataset}"
    out = cfg.path("reports", f"executive_report{suffix}.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L) + "\n")
    cfg.path("reports", f"summary{suffix}.json").write_text(json.dumps(
        {k: v for k, v in s.items() if k not in ("best_dev", "best_val", "primary")}, indent=2))
    return out
