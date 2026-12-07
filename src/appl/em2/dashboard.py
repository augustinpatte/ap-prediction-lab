"""Local EM1 against EM2-MF dashboard: one self-contained HTML file built from reports/em2, no network, no external asset.
Interval dot plots (one axis each, zero marked) with the same numbers in a table under every chart."""
from __future__ import annotations

import html
import json
import math

from .common import OUT, STATE
from .report import ATTRIBUTION, ci, merits, money, num, pct

TARGET = OUT / 'dashboard.html'
CSS = """
:root{color-scheme:light}
.viz-root{--surface:#ffffff;--text:#191919;--text2:#666666;--grid:#e6e6e6;--s1:#257de0;--s2:#f47230}
@media (prefers-color-scheme: dark){:root{color-scheme:dark}.viz-root{--surface:#191919;--text:#efefef;--text2:#9c9c9c;--grid:#333333;--s1:#338ced;--s2:#e76624}}
body{margin:0;background:var(--surface)}
.viz-root{background:var(--surface);color:var(--text);font:14px/1.5 system-ui,sans-serif;max-width:980px;margin:0 auto;padding:24px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:32px 0 8px}
.sub,caption,.mut{color:var(--text2)}.banner{border:1px solid var(--grid);border-radius:8px;padding:10px 14px;margin:12px 0}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.tile{border:1px solid var(--grid);border-radius:8px;padding:12px}.tile b{display:block;font-size:24px}
.legend span{margin-right:16px}.legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px}
svg{width:100%;height:auto;display:block}svg text{fill:var(--text2);font-size:12px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid var(--grid);padding:5px 8px;text-align:right;white-space:nowrap}th:first-child,td:first-child{text-align:left}
details{margin-top:8px}
"""


def esc(x) -> str:
    return html.escape(str(x))


def ticks(lo, hi, wanted=5) -> list:
    """Round values (1, 2 or 5 times a power of ten) inside [lo, hi], always including zero."""
    raw = (hi - lo) / wanted
    base = 10 ** math.floor(math.log10(raw))
    step = next(m * base for m in (1, 2, 5, 10) if m * base >= raw)
    return [k * step for k in range(math.ceil(lo / step), math.floor(hi / step) + 1)]


def interval_plot(rows, series, title, fmt, better) -> str:
    """rows: [(label, [(est, lo, hi) or None per series])]. series: [(name, css var)]."""
    values = [v for _, pts in rows for p in pts if p for v in p]
    lo, hi = min(values + [0.0]), max(values + [0.0])
    pad = (hi - lo) * 0.06 or 1e-3
    lo, hi = lo - pad, hi + pad
    left, width, step = 190, 960, 18 * len(series) + 10
    height = step * len(rows) + 34
    x = lambda v: left + (v - lo) / (hi - lo) * (width - left - 48)
    out = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{esc(title)}">']
    for v in ticks(lo, hi):
        out.append(f'<text x="{x(v):.1f}" y="{height - 6}" text-anchor="middle">{esc(fmt(v))}</text>')
        out.append(f'<line x1="{x(v):.1f}" y1="4" x2="{x(v):.1f}" y2="{height - 22}" stroke="var(--grid)"/>')
    out.append(f'<line x1="{x(0):.1f}" y1="4" x2="{x(0):.1f}" y2="{height - 22}" stroke="var(--text2)" stroke-width="1.5"/>')
    for i, (label, pts) in enumerate(rows):
        top = 8 + i * step
        out.append(f'<text x="{left - 10}" y="{top + step / 2:.1f}" text-anchor="end">{esc(label)}</text>')
        for j, p in enumerate(pts):
            if not p:
                continue
            est, a, b = p
            y = top + 9 + j * 18
            tip = f'{label}, {series[j][0]}: {fmt(est)} (95% interval {fmt(a)} to {fmt(b)})'
            out.append(f'<g><title>{esc(tip)}</title><rect x="{left}" y="{y - 9}" width="{width - left}" height="18" fill="transparent"/>'
                       f'<line x1="{x(a):.1f}" y1="{y}" x2="{x(b):.1f}" y2="{y}" stroke="var({series[j][1]})" stroke-width="2"/>'
                       f'<circle cx="{x(est):.1f}" cy="{y}" r="5" fill="var({series[j][1]})" stroke="var(--surface)" stroke-width="2"/></g>')
    out.append('</svg>')
    legend = '' if len(series) < 2 else '<div class="legend">' + ''.join(f'<span><i style="background:var({c})"></i>{esc(n)}</span>' for n, c in series) + '</div>'
    return legend + ''.join(out) + f'<div class="mut">{esc(better)}</div>'


def table(head, rows) -> str:
    return ('<div class="scroll"><table><thead><tr>' + ''.join(f'<th>{esc(h)}</th>' for h in head) + '</tr></thead><tbody>'
            + ''.join('<tr>' + ''.join(f'<td>{esc(c)}</td>' for c in r) + '</tr>' for r in rows) + '</tbody></table></div>')


def build(comp, stats, cats, eco, rej) -> str:
    h = stats['primary_family']
    l2 = eco['L2_development']
    l3 = eco['L3_replay']
    verdict = merits(stats, l2)['verdict']
    pt = lambda d: (d['difference'], d['lo'], d['hi'])
    models = ('EM2-MF-0', 'EM2-MF-A', 'EM2-MF-AX', 'EM2-MF-NL', 'EM1-WF', 'C5-LOGISTIC', 'C5-HIER')
    parts = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
             f'<title>EM1 vs EM2-MF</title><style>{CSS}</style></head><body><div class="viz-root">',
             '<h1>EM1 against EM2-MF</h1><div class="sub">Non-sports markets. Local file, paper simulation only.</div>',
             '<div class="banner"><b>Developmental evidence only. NO INDEPENDENT VALIDATION AVAILABLE.</b> Every dataset had been read before. ' + esc(ATTRIBUTION) + '</div>',
             '<div class="tiles">',
             f'<div class="tile"><span class="mut">EM2 vs market, log loss</span><b>{esc(num(h["H1"]["log_loss"]["difference"]))}</b>not distinguishable from zero (negative would favour EM2)</div>',
             f'<div class="tile"><span class="mut">EM2 vs EM1, log loss</span><b>{esc(num(h["H2"]["log_loss"]["difference"]))}</b>Holm p {h["H2"]["holm_p"]:.2f}</div>',
             f'<div class="tile"><span class="mut">Simulated net per dollar (development)</span><b>{esc(pct(l2["models"]["EM2-MF-AX"]["base"]["portfolio"]["net_per_dollar"]))}</b>{esc(pct(l2["models"]["EM2-MF-AX"]["base"]["portfolio"]["net_per_dollar_event_weighted"]["estimate"]))} event-weighted, interval includes zero; {esc(pct(l2["models"]["EM2-MF-AX"]["measured_v3_spread_bands"]["portfolio"]["net_per_dollar"]))} with measured spreads</div>',
             f'<div class="tile"><span class="mut">Prospective evaluation</span><b>{"Yes" if verdict else "No"}</b>registered criterion</div></div>',
             '<h2>Prediction against the market price</h2>',
             interval_plot([(m, [pt(comp['models'][m]['vs_market']['log_loss'])]) for m in models], [('log-loss difference', '--s1')],
                           'Log loss difference against the market by model', lambda v: f'{v:+.4f}' if v else '0', 'Left of zero is better than the market.'),
             '<details><summary>Table</summary>' + table(['Model', 'Rows', 'Events', 'Log-loss difference (95%)', 'Calibration slope'],
                 [[m, comp['models'][m]['vs_market']['n_rows'], comp['models'][m]['vs_market']['n_events'], ci(comp['models'][m]['vs_market']['log_loss']),
                   f"{comp['models'][m]['calibration']['slope']:.3f}"] for m in models]) + '</details>',
             '<h2>By category</h2>',
             interval_plot([(d, [pt(v['EM2-MF-AX']['log_loss']), pt(v['EM1-WF']['log_loss'])]) for d, v in cats['predictive'].items()],
                           [('EM2-MF-AX', '--s1'), ('EM1 (walk-forward)', '--s2')], 'Log loss difference against the market by category', lambda v: f'{v:+.3f}' if v else '0',
                           'Left of zero is better than the market. Intervals are per category, before the multiple-testing correction.'),
             '<details><summary>Table</summary>' + table(['Category', 'Events', 'EM2-MF-AX (95%)', 'EM1 (95%)', 'BH q'],
                 [[d, v['EM2-MF-AX']['n_events'], ci(v['EM2-MF-AX']['log_loss']), ci(v['EM1-WF']['log_loss']), f"{v['bh_q']:.2f}"] for d, v in cats['predictive'].items()]) + '</details>',
             '<h2>Development simulation: net return per dollar (no order book)</h2>']
    names = {'base': '1c half-spread', 'half_spread_0.005': '0.5c half-spread', 'half_spread_0.02': '2c half-spread', 'double_fees': 'double fees',
             'measured_v3_spread_bands': 'V3 measured spreads'}

    def ew(m, s):
        r = l2['models'][m][s]['portfolio']['net_per_dollar_event_weighted']
        return (r['estimate'], r['lo'], r['hi'])
    parts += [interval_plot([(names[s], [ew('EM2-MF-AX', s), ew('EM1-WF', s)]) for s in names], [('EM2-MF-AX', '--s1'), ('EM1 (walk-forward)', '--s2')],
                            'Event weighted net return per dollar by cost scenario', lambda v: f'{100 * v:+.1f}%' if v else '0', 'Event-weighted. Right of zero is a profit in the simulation.'),
              '<details><summary>Table</summary>' + table(['Scenario', 'Model', 'Positions', 'Win rate', 'Break-even', 'Net per dollar', 'Event-weighted (95%)'],
                  [[names[s], m, p['acquisitions'], f"{p['win_rate']:.1%}", f"{p['breakeven_win_rate']:.1%}", pct(p['net_per_dollar']),
                    f"{pct(p['net_per_dollar_event_weighted']['estimate'])} ({pct(p['net_per_dollar_event_weighted']['lo'])} to {pct(p['net_per_dollar_event_weighted']['hi'])})"]
                   for s in names for m in ('EM2-MF-AX', 'EM1-WF') for p in [l2['models'][m][s]['portfolio']]]) + '</details>',
              '<h2>Replay on recorded quotes, one day (16 November), no sports</h2><div class="mut">Too few positions and one day: no conclusion either way.</div>']
    rows = []
    for sid, arms in l3['combined_non_sports'].items():
        for arm, v in arms.items():
            fb, pb = v['frozen_basis'], v['pending_bounds']
            rows.append([sid, 'TARGET50' if arm.startswith('TARGET') else 'Reference', v['funnel']['valid_rule_invocations'], v['funnel']['eligible_signals'], fb['acquisitions'],
                         fb['settled_positions'], pb['pending_positions'], money(fb['net_realized_pnl']), pct(fb['return_on_deployed_capital_settled'])])
    parts += [table(['Strategy', 'Portfolio', 'Invocations', 'Signals', 'Bought', 'Settled', 'Pending', 'Net settled', 'Per dollar'], rows),
              '<h2>Why opportunities are rejected</h2>',
              table(['Reason (share of evaluations, development)', 'EM2-MF-AX', 'EM1'],
                    [[k.replace('_', ' '), f"{l2['rejection_profile_base']['EM2-MF-AX'].get(k, 0):.1%}", f"{l2['rejection_profile_base']['EM1-WF'].get(k, 0):.1%}"]
                     for k in sorted(set(l2['rejection_profile_base']['EM2-MF-AX']) | set(l2['rejection_profile_base']['EM1-WF']))]),
              f'<p class="mut">Experiment 2, primary domains: EM1 proposed a median correction of {100 * rej["distributions"]["model_correction"]["median"]:.1f} cents '
              f'against a median half-spread of {100 * rej["distributions"]["half_spread"]["median"]:.1f} cents.</p>',
              '</div></body></html>']
    return ''.join(parts)


def run() -> dict:
    load = lambda n: json.loads((OUT / n).read_text())
    TARGET.write_text(build(load('predictive_comparison.json'), load('statistical_evaluation.json'), load('category_results.json'),
                            load('economic_results.json'), load('em1_rejection_analysis.json')))
    return {'dashboard': str(TARGET)}
