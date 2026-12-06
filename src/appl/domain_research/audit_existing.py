"""POST-HOC EXPLORATORY decomposition of experiment 2 by market category.

Reads the frozen journals, the on-chain settlement proofs and the reduced candidate manifest that already exist locally.
It changes no journal, no strategy parameter and no decision. Outcomes are read here because the question is "where did the
realised losses come from"; that is a description of consumed data, never fresh validation.

Only aggregates are returned: no condition identifier, slug or provider row leaves this module (the provider licence does not
allow republishing them and the GitHub repository is public).
"""
from __future__ import annotations

import json
import math
import random
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

PRIORITY = ('politics', 'geopolitics', 'tech', 'economy', 'finance', 'pop-culture')
EXCLUDED = ('sports', 'weather', 'crypto')
ALL_CATEGORIES = PRIORITY + EXCLUDED
STRATEGIES = ('EM1', 'CAL60-30D', 'CAL70-24H', 'CAL70-6H', 'C5-LOGISTIC-1H', 'C5-HIER-1H', 'FAV90', 'FAV98', 'B1-FAV-BENCH')
ARMS = ('S1-P0-T600', 'TARGET50-T600')
BASES = ('frozen', 'replay')
GROUPS = {'ALL': ALL_CATEGORIES, 'PRIORITY_CATEGORIES': PRIORITY, 'EXCLUDED_CATEGORIES': EXCLUDED}
REGIONS = ((0.0, 0.10), (0.10, 0.25), (0.25, 0.45), (0.45, 0.55), (0.55, 0.75), (0.75, 0.90), (0.90, 0.95), (0.95, 0.98), (0.98, 1.0001))
REGION_LABELS = ('0-10%', '10-25%', '25-45%', '45-55%', '55-75%', '75-90%', '90-95%', '95-98%', '98-100%')
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 20261205
MIN_CLUSTERS_FOR_INTERVAL = 10


def region_of(p: float) -> int:
    """Index of the predetermined probability region containing p (0..1)."""
    for i, (lo, hi) in enumerate(REGIONS):
        if lo <= p < hi:
            return i
    raise ValueError(f'probability outside [0, 1]: {p}')


def journal_path(root: Path, strategy: str, basis: str) -> Path:
    if basis == 'frozen':
        return root / 'data' / 'multi_strategy2' / f'{strategy}__first_row_in_window.db'
    if basis == 'replay':
        return root / 'data' / 'multi_strategy2' / 'ledger' / f'{strategy}__first_row_in_window__ledger.db'
    raise ValueError(basis)


def load_outcomes(proof_path: Path) -> dict:
    """condition id -> winning token id, from verified on-chain resolution proofs only."""
    out = {}
    for line in Path(proof_path).read_text().splitlines():
        r = json.loads(line)
        for item in (r.get('hint') or {}).get('response') or []:
            if item.get('winning_token_id'):
                out[item['condition_id']] = item['winning_token_id']
    return out


def load_usable(manifest_path: Path) -> dict:
    """(market, horizon) -> manifest row for every decision instant usable at decision time."""
    man = json.loads(Path(manifest_path).read_text())
    return {(r['market'], r['horizon']): r for r in man['rows'] if r['usable_at_decision']}


def load_arm(db: Path, arm: str):
    c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    try:
        markets = {r[0]: json.loads(r[1]) for r in c.execute('SELECT id, metadata FROM markets')}
        decisions = [json.loads(r[0]) for r in c.execute('SELECT payload FROM decisions WHERE arm=?', (arm,))]
        positions = {r[0]: json.loads(r[1]) for r in c.execute('SELECT id, payload FROM positions WHERE arm=?', (arm,))}
        settlements = {r[0]: json.loads(r[1]) for r in c.execute('SELECT id, payload FROM settlements WHERE id LIKE ?', (arm + ':%',))}
    finally:
        c.close()
    return markets, decisions, positions, settlements


def _age(d):
    ages = d.get('decision_book_age_seconds') or {}
    return max(ages.values()) if ages else None


def _tok_a(market_meta: dict, d: dict):
    for cand in d.get('candidates') or []:
        if cand.get('side') == 'A':
            return cand['token_id']
    toks = market_meta.get('tokens') or []
    return toks[0] if toks else None


def outcome_a(market_meta, d, outcomes):
    win = outcomes.get(d['market'])
    ta = _tok_a(market_meta, d)
    if win is None or ta is None:
        return None
    return 1.0 if win == ta else 0.0


def _bootstrap_ratio(cluster_rows, draws=BOOTSTRAP_DRAWS, seed=BOOTSTRAP_SEED):
    """Cluster bootstrap of sum(num)/sum(den); cluster_rows = list of (num, den) per cluster. Deterministic."""
    n = len(cluster_rows)
    if n < MIN_CLUSTERS_FOR_INTERVAL:
        return None
    rng = random.Random(seed)
    stats = []
    for _ in range(draws):
        num = den = 0.0
        for _ in range(n):
            a, b = cluster_rows[rng.randrange(n)]
            num += a
            den += b
        if den > 0:
            stats.append(num / den)
    if len(stats) < draws * 0.9:
        return None
    stats.sort()
    return [stats[int(0.025 * len(stats))], stats[int(0.975 * len(stats)) - 1]]


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.fmean(xs) if xs else None


def _cell(markets, decisions, positions, settlements, outcomes, usable, cats, holdout_note=None):
    """Metrics for one strategy/arm/basis restricted to the categories in `cats`."""
    cats = set(cats)

    def cat_of(mid):
        return (markets.get(mid) or {}).get('category')

    dec = [d for d in decisions if cat_of(d['market']) in cats and (d['market'], d['horizon']) in usable]
    invoked = [d for d in dec if d.get('strategy_invoked')]
    accepted = [d for d in dec if d.get('accepted')]
    pos = {pid: p for pid, p in positions.items() if cat_of(p['market']) in cats}
    sett = {pid: settlements[pid] for pid in pos if pid in settlements}
    conds = {d['market'] for d in dec}
    fams = {d['event_id'] for d in dec}
    out = {
        'usable_decision_instants': len(dec),
        'conditions_evaluated': len(conds),
        'event_proxies_slug_families': len(fams),
        'model_invocations': len(invoked),
        'accepted_signals': len(accepted),
        'acquisitions': len(pos),
        'settled_positions': len(sett),
        'pending_positions': len(pos) - len(sett),
    }
    if not sett:
        out.update({k: None for k in (
            'capital_deployed_settled', 'gross_pnl_before_fees', 'fees', 'net_pnl', 'net_return_per_dollar',
            'net_return_interval_95_cluster_bootstrap', 'event_weighted_net_return', 'win_rate', 'breakeven_win_rate',
            'mean_holding_hours', 'mean_execution_price', 'mean_reference_probability_bought_side',
            'mean_model_probability_bought_side', 'win_rate_minus_mean_price')})
        out['settled_clusters'] = 0
    else:
        cost = sum(pos[i]['total_acquisition_cost'] for i in sett)
        gross = sum(s['payout'] - pos[i]['acquisition_notional'] for i, s in sett.items())
        fees = sum(pos[i]['fees'] for i in sett)
        net = sum(s['realized_pnl'] for s in sett.values())
        shares = sum(pos[i]['shares'] for i in sett)
        won = sum(1 for s in sett.values() if s['payout'] > 0)
        by_fam = defaultdict(lambda: [0.0, 0.0])
        for i, s in sett.items():
            f = by_fam[pos[i]['event_id']]
            f[0] += s['realized_pnl']
            f[1] += pos[i]['total_acquisition_cost']
        holds = [s['historical_available_at'] - pos[i]['opened_at'] for i, s in sett.items()
                 if s.get('historical_available_at') is not None and s['historical_available_at'] >= pos[i]['opened_at']]
        prices = [pos[i]['average_execution_price'] for i in sett]
        refs = [pos[i].get('reference_probability_' + pos[i]['side']) for i in sett]
        mods = [pos[i].get('predicted_probability_' + pos[i]['side']) for i in sett]
        wr = won / len(sett)
        out.update({
            'capital_deployed_settled': cost,
            'gross_pnl_before_fees': gross,
            'fees': fees,
            'net_pnl': net,
            'net_return_per_dollar': net / cost if cost else None,
            'net_return_interval_95_cluster_bootstrap': _bootstrap_ratio(list(by_fam.values())),
            'event_weighted_net_return': _mean([a / b for a, b in by_fam.values() if b > 0]),
            'settled_clusters': len(by_fam),
            'win_rate': wr,
            'breakeven_win_rate': cost / shares if shares else None,
            'mean_holding_hours': (statistics.fmean(holds) / 3600.0) if holds else None,
            'mean_execution_price': _mean(prices),
            'mean_reference_probability_bought_side': _mean(refs),
            'mean_model_probability_bought_side': _mean(mods),
            'win_rate_minus_mean_price': (wr - _mean(prices)) if prices else None,
        })
    out['capital_deployed_all_acquisitions'] = sum(p['total_acquisition_cost'] for p in pos.values())
    # Brier on invoked decisions whose market has a verified on-chain outcome
    pairs = []
    for d in invoked:
        y = outcome_a(markets.get(d['market']) or {}, d, outcomes)
        pa, ra = d.get('predicted_probability_A'), d.get('reference_probability_A')
        if y is None or pa is None or ra is None:
            continue
        pairs.append((d['event_id'], (pa - y) ** 2, (ra - y) ** 2))
    if pairs:
        byf = defaultdict(list)
        for f, bm, bk in pairs:
            byf[f].append((bm, bk))
        out['brier'] = {
            'decisions_with_verified_outcome': len(pairs), 'families': len(byf),
            'model': statistics.fmean(p[1] for p in pairs), 'market_reference': statistics.fmean(p[2] for p in pairs),
            'family_weighted_model': statistics.fmean(statistics.fmean(x[0] for x in v) for v in byf.values()),
            'family_weighted_market_reference': statistics.fmean(statistics.fmean(x[1] for x in v) for v in byf.values()),
            'note': 'only decisions whose market settlement was verified; lookups were prioritised by held positions, so this subset is not a random sample',
        }
    else:
        out['brier'] = None
    out['mean_reference_probability_invoked_A'] = _mean([d.get('reference_probability_A') for d in invoked])
    out['mean_model_probability_invoked_A'] = _mean([d.get('predicted_probability_A') for d in invoked])
    ages = [_age(d) for d in invoked]
    ages = sorted(a for a in ages if a is not None)
    pages = sorted(a for a in (_age(d) for d in pos.values()) if a is not None)
    out['decision_quote_age_seconds_invoked'] = ({'median': statistics.median(ages), 'p90': ages[int(0.9 * (len(ages) - 1))], 'max': ages[-1]} if ages else None)
    out['decision_quote_age_seconds_positions'] = ({'median': statistics.median(pages), 'p90': pages[int(0.9 * (len(pages) - 1))], 'max': pages[-1]} if pages else None)
    reasons = defaultdict(int)
    for d in dec:
        reasons[d.get('reason')] += 1
    out['decision_reasons'] = dict(sorted(reasons.items()))
    return out


def availability(usable: dict, markets_cat: dict):
    """Category x horizon availability of usable decision instants (strategy-free)."""
    by = defaultdict(lambda: defaultdict(int))
    fams = defaultdict(set)
    conds = defaultdict(set)
    for (m, h), r in usable.items():
        by[r['category']][h] += 1
        conds[r['category']].add(m)
    return {c: {'usable_decisions': sum(v.values()), 'by_horizon': dict(sorted(v.items())), 'conditions': len(conds[c])} for c, v in sorted(by.items())}


def region_calibration(markets, decisions, outcomes, usable, cats):
    """Strategy-free token-level calibration of the decision-time midpoint, both outcomes of every usable market.

    Each usable decision contributes two rows (first-listed outcome at its midpoint, the complement at 1 - midpoint), so a
    market priced at 0.30 appears in 25-45% and its complement in 55-75%. Rows of one slug family are not independent;
    the interval resamples families."""
    cats = set(cats)
    cells = [[] for _ in REGIONS]
    for d in decisions:
        mid = d['market']
        if (markets.get(mid) or {}).get('category') not in cats or (mid, d['horizon']) not in usable:
            continue
        ra = d.get('reference_probability_A')
        y = outcome_a(markets.get(mid) or {}, d, outcomes)
        if ra is None or y is None:
            continue
        cells[region_of(ra)].append((d['event_id'], ra, y))
        cells[region_of(1.0 - ra)].append((d['event_id'], 1.0 - ra, 1.0 - y))
    out = []
    for label, rows in zip(REGION_LABELS, cells):
        if not rows:
            out.append({'region': label, 'rows': 0, 'families': 0, 'mean_price': None, 'win_frequency': None, 'gap': None, 'gap_interval_95': None})
            continue
        fam = defaultdict(lambda: [0.0, 0.0, 0])
        for f, p, y in rows:
            v = fam[f]
            v[0] += y - p
            v[1] += 1
            v[2] += 1
        mp = statistics.fmean(r[1] for r in rows)
        wf = statistics.fmean(r[2] for r in rows)
        out.append({'region': label, 'rows': len(rows), 'families': len(fam), 'mean_price': mp, 'win_frequency': wf, 'gap': wf - mp,
                    'gap_interval_95': _bootstrap_ratio([(v[0], v[1]) for v in fam.values()])})
    return out


def position_regions(markets, positions, settlements, cats):
    """Settled positions grouped by the predetermined region of the execution price actually paid."""
    cats = set(cats)
    cells = [[] for _ in REGIONS]
    for pid, p in positions.items():
        if (markets.get(p['market']) or {}).get('category') in cats and pid in settlements:
            cells[region_of(p['average_execution_price'])].append((p, settlements[pid]))
    out = []
    for label, rows in zip(REGION_LABELS, cells):
        if not rows:
            out.append({'region': label, 'settled_positions': 0, 'capital': None, 'net_pnl': None, 'net_return_per_dollar': None, 'win_rate': None, 'breakeven_win_rate': None})
            continue
        cost = sum(p['total_acquisition_cost'] for p, _ in rows)
        shares = sum(p['shares'] for p, _ in rows)
        out.append({'region': label, 'settled_positions': len(rows), 'capital': cost, 'net_pnl': sum(s['realized_pnl'] for _, s in rows),
                    'net_return_per_dollar': sum(s['realized_pnl'] for _, s in rows) / cost,
                    'win_rate': sum(1 for _, s in rows if s['payout'] > 0) / len(rows), 'breakeven_win_rate': cost / shares})
    return out


def build_existing_results(root: Path) -> dict:
    root = Path(root)
    ms2 = root / 'data' / 'multi_strategy2'
    outcomes = load_outcomes(ms2 / 'proof_cache.jsonl')
    usable = load_usable(ms2 / 'candidate_manifest.json')
    result = {
        'label': 'POST-HOC EXPLORATORY decomposition of experiment 2 (one UTC day, 2026-11-16). Not fresh independent validation.',
        'basis_notes': {
            'frozen': 'registered basis: journal as frozen before any outcome; no payout is reused',
            'replay': 'accounting replay: settled cash reused from its historical availability time; same frozen decisions',
            'arms': {'S1-P0-T600': 'reference portfolio, $1,000, first recorded row after 600 s',
                     'TARGET50-T600': 'TARGET50 portfolio, $1,000, 50 percent target committed capital'},
            'independence': 'slug families are a proxy for events; all decisions come from ONE observation day',
            'categories_priority': list(PRIORITY), 'categories_excluded_from_new_primary': list(EXCLUDED),
        },
        'strategies': {},
    }
    cat_markets = None
    for s in STRATEGIES:
        result['strategies'][s] = {}
        for arm in ARMS:
            for basis in BASES:
                db = journal_path(root, s, basis)
                markets, decisions, positions, settlements = load_arm(db, arm)
                cat_markets = cat_markets or markets
                cells = {}
                for g, cats in GROUPS.items():
                    cells[g] = _cell(markets, decisions, positions, settlements, outcomes, usable, cats)
                for c in ALL_CATEGORIES:
                    cells[c] = _cell(markets, decisions, positions, settlements, outcomes, usable, (c,))
                result['strategies'][s].setdefault(arm, {})[basis] = {
                    'by_category': cells,
                    'settled_position_regions': {g: position_regions(markets, positions, settlements, cats) for g, cats in GROUPS.items()},
                }
    em1_markets, em1_decisions, _, _ = load_arm(journal_path(root, 'EM1', 'frozen'), 'S1-P0-T600')
    result['availability_of_usable_decisions'] = availability(usable, None)
    result['availability_of_usable_decisions']['_total'] = len(usable)
    result['verified_outcome_coverage'] = _coverage(usable, outcomes)
    result['market_calibration_by_region'] = {
        g: region_calibration(em1_markets, em1_decisions, outcomes, usable, cats) for g, cats in GROUPS.items()}
    result['market_calibration_by_region'].update({c: region_calibration(em1_markets, em1_decisions, outcomes, usable, (c,)) for c in ALL_CATEGORIES})
    result['region_labels'] = list(REGION_LABELS)
    return result


def _coverage(usable, outcomes):
    conds = defaultdict(set)
    for (m, _), r in usable.items():
        conds[r['category']].add(m)
    return {c: {'usable_conditions': len(v), 'with_verified_outcome': sum(1 for m in v if m in outcomes)} for c, v in sorted(conds.items())}


def build_loss_attribution(results: dict) -> dict:
    """Which categories produced the realised losses, and why (market-implied versus realised frequency)."""
    out = {'label': results['label'], 'strategies': {}, 'note': (
        'Share of loss is not share of observations. Compare the shares of usable decisions, accepted signals, acquisitions, '
        'deployed capital and net P&L. "win_rate_minus_mean_price" is the gross per-share edge (win frequency minus the mean '
        'execution price); fees are separate.')}
    for s, arms in results['strategies'].items():
        out['strategies'][s] = {}
        for arm, bases in arms.items():
            for basis, body in bases.items():
                cells = body['by_category']
                tot = cells['ALL']
                rows = {}
                for c in ALL_CATEGORIES:
                    x = cells[c]

                    def share(key, x=x):
                        t = tot.get(key)
                        return (x[key] / t) if (t and x.get(key) is not None) else None
                    rows[c] = {
                        'usable_decisions': x['usable_decision_instants'], 'share_of_usable_decisions': share('usable_decision_instants'),
                        'accepted_signals': x['accepted_signals'], 'share_of_accepted_signals': share('accepted_signals'),
                        'acquisitions': x['acquisitions'], 'share_of_acquisitions': share('acquisitions'),
                        'capital_deployed_settled': x['capital_deployed_settled'], 'share_of_capital': share('capital_deployed_settled'),
                        'net_pnl': x['net_pnl'], 'share_of_net_pnl': share('net_pnl'),
                        'net_return_per_dollar': x['net_return_per_dollar'], 'net_return_interval_95': x['net_return_interval_95_cluster_bootstrap'],
                        'win_rate': x['win_rate'], 'breakeven_win_rate': x['breakeven_win_rate'],
                        'win_rate_minus_mean_price': x['win_rate_minus_mean_price'],
                        'mean_model_probability_bought_side': x['mean_model_probability_bought_side'],
                        'settled_clusters': x['settled_clusters'],
                    }
                loo = {}
                for c in ALL_CATEGORIES:
                    rest = [k for k in ALL_CATEGORIES if k != c]
                    n = sum((cells[k]['net_pnl'] or 0.0) for k in rest)
                    d = sum((cells[k]['capital_deployed_settled'] or 0.0) for k in rest)
                    loo[c] = {'net_pnl_without_category': n, 'net_return_without_category': (n / d if d else None)}
                out['strategies'][s].setdefault(arm, {})[basis] = {
                    'total_net_pnl': tot['net_pnl'], 'total_capital_deployed_settled': tot['capital_deployed_settled'],
                    'by_category': rows, 'leave_one_category_out': loo,
                    'priority_categories_only': {'net_pnl': cells['PRIORITY_CATEGORIES']['net_pnl'], 'acquisitions': cells['PRIORITY_CATEGORIES']['acquisitions'],
                                                 'accepted_signals': cells['PRIORITY_CATEGORIES']['accepted_signals'],
                                                 'usable_decisions': cells['PRIORITY_CATEGORIES']['usable_decision_instants']},
                }
    return out


def dumps(obj) -> str:
    def clean(o):
        if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
            return None
        if isinstance(o, dict):
            return {k: clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [clean(v) for v in o]
        return o
    return json.dumps(clean(obj), indent=1, sort_keys=True, allow_nan=False) + '\n'
