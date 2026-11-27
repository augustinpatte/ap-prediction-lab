"""One self-contained local HTML file. No server, no network requests."""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path

import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

from ..config import Config
from .summary import data_inventory, load_campaign, summarize

CSS = """
:root{--bg:#fff;--fg:#16181d;--mut:#5b6270;--line:#dde1e7;--card:#f6f7f9;--bad:#a3241a;--warn:#8a5a00;--ok:#176b35}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
main{max-width:1100px;margin:0 auto;padding:24px}h1{margin:0 0 4px}h2{margin-top:40px;border-bottom:2px solid var(--line);padding-bottom:6px}
nav a{margin-right:14px;color:var(--fg)}.mut{color:var(--mut)}.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px}.card b{display:block;font-size:22px}
.verdict{border:2px solid var(--bad);border-radius:8px;padding:14px;margin:16px 0}.note{background:#fff7e0;border-left:4px solid var(--warn);padding:10px 14px;margin:12px 0}
.tw{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid var(--line);padding:4px 8px;text-align:right}
th{background:var(--card);cursor:pointer}td:first-child,th:first-child{text-align:left}.FAILED{color:var(--bad)}.INCONCLUSIVE{color:var(--warn)}
.PROMISING_RESEARCH{color:var(--ok)}.INVALID_DATA{color:var(--mut)}input{padding:6px;width:260px;margin:8px 0}
"""
JS = """
function sortTable(th){const t=th.closest('table'),i=[...th.parentNode.children].indexOf(th),d=th.dataset.d==='1'?-1:1;th.dataset.d=d===1?'1':'0';
const rows=[...t.tBodies[0].rows];rows.sort((a,b)=>{const x=a.cells[i].innerText,y=b.cells[i].innerText,n=parseFloat(x),m=parseFloat(y);
if(!isNaN(n)&&!isNaN(m))return(n-m)*d;if(!isNaN(n))return-1;if(!isNaN(m))return 1;return x.localeCompare(y)*d});rows.forEach(r=>t.tBodies[0].appendChild(r))}
function filt(inp,id){const q=inp.value.toLowerCase();for(const r of document.querySelectorAll('#'+id+' tbody tr'))r.style.display=r.innerText.toLowerCase().includes(q)?'':'none'}
"""


def esc(x) -> str:
    return html.escape(str(x))


def cents(x) -> str:
    return "n/a" if x is None else f"{100 * x:+.2f}"


def num(x, d=3) -> str:
    return "n/a" if x is None else f"{x:.{d}f}"


def table(headers, rows, tid="", classes=None) -> str:
    head = "".join(f'<th onclick="sortTable(this)">{esc(h)}</th>' for h in headers)
    body = ""
    for i, r in enumerate(rows):
        cls = f' class="{classes[i]}"' if classes else ""
        body += f"<tr{cls}>" + "".join(f"<td>{esc(v)}</td>" for v in r) + "</tr>"
    return f'<div class="tw"><table id="{tid}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def fig_html(fig, title, height=340) -> str:
    fig.update_layout(title=title, template="plotly_white", height=height, margin=dict(l=55, r=20, t=45, b=45))
    return fig.to_html(full_html=False, include_plotlyjs=False, config={"displaylogo": False})


def cards(items) -> str:
    return '<div class="cards">' + "".join(
        f'<div class="card"><span class="mut">{esc(k)}</span><b>{esc(v)}</b></div>' for k, v in items) + "</div>"


def overview(inv, c, s) -> str:
    q = inv["quality"] or {}
    out = cards([("Markets", f"{inv['markets']:,}"), ("Event clusters", inv["events_clusters"]),
                 ("Trade rows", f"{inv['trade_rows']:,}"), ("Taker orders", f"{inv['taker_orders']:,}"),
                 ("Wallets", f"{inv['wallets']:,}"), ("Book observations", f"{inv['book_observations']:,}"),
                 ("Data on disk", f"{inv['storage_bytes_data'] / 1e6:.0f} MB of {inv['storage_budget_gb']} GB"),
                 ("Experiments executed", s["n_executed"]), ("Registered, not runnable", s["n_registered"] - s["n_executed"]),
                 ("Candidates", s["status_counts"].get("PROMISING_RESEARCH", 0))])
    out += f"<p class='mut'>Trades from {esc(inv['first_trade_utc'])} to {esc(inv['last_trade_utc'])}, discontinuous.</p>"
    out += table(["Status", "Experiments"], sorted(s["status_counts"].items()))
    rows = [[k, v["clusters"], ", ".join(f"{a}: {b}" for a, b in sorted(v["markets_by_category"].items()))]
            for k in ("development", "validation", "final") for v in [c["split_manifest"]["splits"][k]]]
    out += "<h3>Splits</h3>" + table(["Split", "Event clusters", "Markets by category"], rows)
    if q:
        out += "<h3>Coverage and quality</h3>" + table(
            ["Chapter", "Markets", "Orders", "Side consistent with book", "Median completeness"],
            [[r["chapter"], r["markets"], r["orders"], num(r["share_side_consistent"]), num(r["completeness_score"])]
             for r in q["by_chapter"]])
    out += "<h3>Audit checks</h3>" + table(["Check", "Result"], [[k["check"], "PASS" if k["passed"] else "FAIL"]
                                                              for k in c["audit"]["checks"]])
    return out


def leaderboard(c) -> str:
    out = ("<div class='note'>All values in cents per share. Sorting by a development column is "
           "selection on the training data: the top rows are expected to look good by luck. "
           "q = Benjamini-Hochberg across every executed experiment.</div>")
    val_cats = sorted(c["split_manifest"]["splits"]["validation"]["markets_by_category"])
    for split, title in (("development", "Development"),
                         ("validation", f"Validation (categories: {', '.join(val_cats)})")):
        rows, classes = [], []
        for e in c["experiments"]:
            if not e["executed"]:
                continue
            r = e["results"].get(split) or {}
            net, gross = r.get("net") or {}, r.get("gross") or {}
            ci = net.get("ci") or [None, None]
            rows.append([e["experiment_id"], r.get("n_signals", 0), r.get("n_filled", 0), net.get("clusters", 0),
                         cents(gross.get("mean")), cents(net.get("mean")), cents(ci[0]), cents(ci[1]),
                         num((e.get("q") or {}).get(f"{split}_net"), 2), e["status"]])
            classes.append(e["status"])
        rows_cls = sorted(zip(rows, classes), key=lambda rc: (rc[0][3] < 20, rc[0][5] == "n/a",
                                                              -float(rc[0][5]) if rc[0][5] != "n/a" else 0))
        tid = f"lb_{split}"
        out += (f"<h3>{title}</h3><input placeholder='filter' oninput=\"filt(this,'{tid}')\">"
                + "<div style='max-height:460px;overflow:auto'>"
                + table(["Experiment", "Signals", "Filled", "Clusters", "Gross", "Net", "Net CI low",
                         "Net CI high", "q net", "Status"], [r for r, _ in rows_cls], tid,
                        [k for _, k in rows_cls]) + "</div>")
    h = c["holdout"]
    out += f"<h3>Final holdout</h3><p><b>{esc(h.get('status'))}</b>. {esc(h.get('reason', ''))}</p>"
    ml = []
    for e in c["experiments"]:
        for split, p in (e.get("predictive") or {}).items():
            a = p.get("brier_improvement_vs_mid_at_execution") or {}
            ml.append([e["experiment_id"], split, p["n"], num(p["brier_model"], 5), num(p["brier_market"], 5),
                       num(a.get("mean"), 5), num((a.get("ci") or [None])[0], 5)])
    out += "<h3>Models against the market price (out of sample)</h3>" + table(
        ["Model", "Split", "Rows", "Brier model", "Brier market", "Improvement vs price at execution",
         "CI low"], ml)
    return out


def smart_money(c) -> str:
    if c["wallets_available"]:
        out = ("<div class='note'>Wallet identifiers are present. Results below are for wallet-based RULES "
               "(S05 to S09). Per-wallet ranking and skill-persistence views are not built. Abnormal activity "
               "is not evidence of improper conduct.</div>")
        rows = [[e["experiment_id"], (e["results"].get("development") or {}).get("n_signals", 0),
                 cents(((e["results"].get("development") or {}).get("net") or {}).get("mean")),
                 cents(((e["results"].get("validation") or {}).get("net") or {}).get("mean")), e["status"]]
                for e in c["experiments"] if e["executed"] and e["family"] in ("S05", "S06", "S07", "S08", "S09")]
        out += table(["Experiment", "Dev signals", "Dev net c", "Val net c", "Status"], rows)
    else:
        out = ("<div class='note'><b>Wallet analysis: NOT AVAILABLE.</b> This dataset has no wallet "
               "identifiers. Wallet rankings, specialization, consensus and skill persistence were not "
               "computed. Families S05 to S09 are registered as INVALID_DATA. No wallet is labelled anything."
               "</div><p>What can be studied without wallets is whether <i>trade size and market state</i> "
               "carry information.</p>")
    t = c["primary_two_by_two"]
    for split in ("development", "validation"):
        cells = t[split]["cells"]
        names = list(cells)
        vals = [cells[n]["gross"]["mean"] for n in names]
        lo = [cells[n]["gross"]["ci"][0] for n in names]
        hi = [cells[n]["gross"]["ci"][1] for n in names]
        fig = go.Figure(go.Scatter(
            x=names, y=[None if v is None else 100 * v for v in vals], mode="markers", marker=dict(size=11),
            error_y=dict(type="data", symmetric=False,
                         array=[0 if h is None or v is None else 100 * (h - v) for v, h in zip(vals, hi)],
                         arrayminus=[0 if a is None or v is None else 100 * (v - a) for v, a in zip(vals, lo)])))
        fig.add_hline(y=0, line_dash="dot")
        fig.update_yaxes(title="gross edge, cents per share (95% CI)")
        out += fig_html(fig, f"Primary test, {split}: trade size x volatility")
        inter = t[split]["interaction"]["gross"]
        out += (f"<p>Interaction (does low volatility add information beyond size?): {cents(inter['mean'])}c, "
                f"CI {cents(inter['ci'][0])} to {cents(inter['ci'][1])}.</p>")
    rel = c["calibration"]["by_split"]["development"]["ALL"]["reliability"]
    fig = go.Figure(go.Scatter(x=[r["mean_p"] for r in rel if r.get("mean_p") is not None],
                               y=[r["freq"] for r in rel if r.get("mean_p") is not None], mode="lines+markers",
                               name="market"))
    fig.add_trace(go.Scatter(x=[0, 1], y=[0, 1], mode="lines", line=dict(dash="dot"), name="perfect"))
    fig.update_xaxes(title="market probability")
    fig.update_yaxes(title="observed frequency")
    out += fig_html(fig, "Is the market price itself calibrated? (development)")
    out += table(["Split", "Category", "Rows", "Clusters", "Brier market", "Brier category base rate", "ECE"],
                 [[s, k, v["n"], v["clusters"], num(v["brier_market"]), num(v["brier_category_base_rate"]),
                   num(v["ece_market"])] for s, d in c["calibration"]["by_split"].items() for k, v in d.items()])
    return out


def portfolio(c) -> str:
    p = c.get("portfolio") or {}
    if not p.get("available"):
        return f"<p>{esc(p.get('reason', 'not computed'))}</p>"
    out = ("<div class='note'>Simulated. Fixed stake of 2% of starting capital (1 to 200 USD), positions held "
           "to settlement, platform rewards excluded. The sample is a few separate days, so nothing is "
           "annualized. Operating-cost columns multiply a monthly cost by the calendar span. Break-even is "
           "arithmetic on a point estimate whose interval includes zero: it is not an income estimate. No "
           "strategy passed the research gates.</div>")
    for eid, entry in p["strategies"].items():
        out += f"<h3>{esc(eid)}</h3><p class='mut'>{esc(entry['label'])}</p>"
        for split, t in entry["splits"].items():
            rows = []
            for cap, m in t.items():
                if not cap.isdigit():
                    continue
                ci = m["net_pnl_ci95_cluster_bootstrap"]
                ops = m["operating_cost_scenarios"]
                rows.append([int(cap), m["n_trades"], num(m["gross_pnl_before_fees"], 2), num(m["fees"], 2),
                             num(m["net_pnl"], 2), f"{num(ci[0], 1)} to {num(ci[1], 1)}",
                             num(m["max_drawdown_usd"], 2), num(m["stress_drawdown_usd"], 2),
                             num(m["capital_utilization"], 3), num(ops.get("10"), 2), num(ops.get("50"), 2),
                             num(m["breakeven_monthly_operating_cost"], 2), sum(m["rejects"].values())])
            out += f"<h4>{esc(split)}</h4>" + table(
                ["Capital", "Trades", "Gross P&L", "Fees", "Net P&L", "Net 95% CI", "Max DD",
                 "Stress DD", "Utilization", "Net after $10/mo", "Net after $50/mo", "Break-even $/mo",
                 "Rejected"], rows)
            base = t["random_direction_baseline_1000"]
            out += (f"<p>Baseline at $1,000, same timing, random direction: median net "
                    f"{base['median_net_pnl']:.2f} USD (5th to 95th percentile {base['q05']:.2f} to "
                    f"{base['q95']:.2f}). Doing nothing: 0.00 USD.</p>")
            out += table(["Sensitivity at $1,000", "Net P&L", "Trades", "Max DD", "Fees"],
                         [[k, num(v["net_pnl"], 2), v["n_trades"], num(v["max_drawdown_usd"], 2), num(v["fees"], 2)]
                          for k, v in t["sensitivity_1000"].items()])
            curve = t.get("curve_1000")
            if curve and curve["t"]:
                x = list(range(len(curve["t"])))
                dates = [datetime.fromtimestamp(v / 1000, tz=timezone.utc).strftime("%m-%d %H:%M") for v in curve["t"]]
                fig = go.Figure()
                for key in ("equity", "cash", "exposure"):
                    fig.add_trace(go.Scatter(x=x, y=curve[key], name=key, text=dates))
                fig.update_xaxes(title="event number (hover for UTC time; gaps between sample days removed)")
                out += fig_html(fig, f"{eid} {split}: equity, cash and exposure at $1,000")
                peak, dd = float("-inf"), []
                for v in curve["equity"]:
                    peak = max(peak, v)
                    dd.append(v - peak)
                out += fig_html(go.Figure(go.Scatter(x=x, y=dd, fill="tozeroy")), "Drawdown (USD)", 230)
                monthly: dict[str, float] = {}
                prev = curve["equity"][0]
                for ts, v in zip(curve["t"], curve["equity"]):
                    key = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m")
                    monthly[key] = monthly.get(key, 0.0) + v - prev
                    prev = v
                out += table(["Calendar month (by settlement)", "Equity change USD"],
                             [[k, num(v, 2)] for k, v in monthly.items()])
                for label, key in (("category", "by_category_1000"), ("event cluster", "by_cluster_1000")):
                    d = t.get(key) or {}
                    out += fig_html(go.Figure(go.Bar(x=[str(k)[:38] for k in d], y=list(d.values()))),
                                    f"P&L by {label} (USD)", 300)
    return out


def failures(c) -> str:
    out = "<p>Every experiment that did not pass stays here and in experiments/results/registry.jsonl.</p>"
    rows, classes = [], []
    for e in c["experiments"]:
        if e["status"] != "PROMISING_RESEARCH":
            rows.append([e["experiment_id"], e["family_name"], e["status"], e["reason"]])
            classes.append(e["status"])
    out += "<input placeholder='filter' oninput=\"filt(this,'fails')\"><div style='max-height:500px;overflow:auto'>"
    out += table(["Experiment", "Family", "Status", "Reason"], rows, "fails", classes) + "</div>"
    out += "<h3>Fragility found by the audit</h3>" + table(
        ["Experiment", "Breaks under"],
        [[k, "; ".join(v["fragile"]) or "not flagged"] for k, v in c["audit"]["robustness"].items()])
    out += "<h3>Bias in this project's own first estimator, measured on real development signals</h3>" + table(
        ["Signals", "Equal weight per cluster (biased) c/share", "Causal weighting c/share"],
        [[k, cents(v["gross_equal_cluster_mean_BIASED"]), cents(v["gross_causal_weighting"])]
         for k, v in c["audit"]["weighting_bias_on_real_data"].items()])
    out += "<h3>Backtest shortcut: filling at the quote shown before the signal order</h3>" + table(
        ["Signals", "Net causal c", "Net with shortcut c", "Optimism c"],
        [[k, cents(v["net_causal"]), cents(v["net_pre_trade_quote_shortcut"]),
          f"{v['optimism_cents_per_share']:+.2f}"] for k, v in c["audit"].get("pre_trade_quote_bias", {}).items()])
    return out


def synthetic(cfg) -> str:
    path = cfg.path("reports", "synthetic_calibration.json")
    if not path.exists():
        return "<p>Synthetic calibration has not been run.</p>"
    d = json.loads(path.read_text())
    out = ("<div class='note'><b>SYNTHETIC DATA. These are not market results.</b> They test whether the "
           "instrument raises false alarms and whether it can see a planted edge.</div>")
    for world, res in d.items():
        if world == "label" or not isinstance(res, dict):
            continue
        out += f"<h4>{esc(world)}</h4>" + table(
            ["Rule", "Seeds", "Mean gross c", "Mean net c", "Share gross p<0.05", "Share net p<0.05"],
            [[k, v["evaluable"], cents(v["mean_gross"]), cents(v["mean_net"]), num(v["share_p_gross_below_05"], 2),
              num(v["share_p_net_below_05"], 2)] for k, v in res.items()])
    return out


def build(cfg: Config, dataset: str = "marketlens") -> Path:
    c = load_campaign(cfg, dataset)
    s = summarize(cfg, c)
    inv = data_inventory(cfg, dataset)
    sections = [("overview", "Research overview", overview(inv, c, s)),
                ("leaderboard", "Strategy leaderboard", leaderboard(c)),
                ("smart", "Smart money analysis", smart_money(c)),
                ("portfolio", "Portfolio simulation", portfolio(c)),
                ("failures", "Research failures", failures(c)),
                ("synthetic", "Instrument checks (synthetic)", synthetic(cfg))]
    nav = "".join(f'<a href="#{i}">{t}</a>' for i, t, _ in sections)
    body = "".join(f'<h2 id="{i}">{t}</h2>{h}' for i, t, h in sections)
    page = (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
            f"content='width=device-width,initial-scale=1'><title>AP Prediction Lab</title><style>{CSS}</style>"
            f"<script>{get_plotlyjs()}</script><script>{JS}</script></head><body><main><h1>AP Prediction Lab</h1>"
            f"<p class='mut'>Run {esc(c['run_id'])}, dataset {esc(c['dataset_version'])}. Simulation only. "
            f"{esc(c['data_classification'])}</p><div class='verdict'><b>Conclusion {esc(s['decision'])}.</b> "
            f"{esc(s['decision_text'])}</div><nav>{nav}</nav>{body}</main></body></html>")
    suffix = "" if dataset == "marketlens" else f"_{dataset}"
    out = cfg.path("reports", f"dashboard{suffix}.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    return out
