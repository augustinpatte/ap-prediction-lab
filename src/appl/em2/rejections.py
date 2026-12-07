"""Why did the frozen EM1 accept nothing in politics, geopolitics, technology and economy in experiment 2?

DIAGNOSTIC ONLY, on a consumed journal. Reads the frozen decision journal (read-only) and the market metadata. No outcome is
read, nothing here chooses a threshold. Per-market rows stay local (provider quote data); the committed file is aggregate.

For the side the model corrects toward (p_side > midpoint), the edge is removed in a fixed order so that each rejection has
one first binding cause:
    correction      p_side - mid          (what the model claims, before any cost)
    minus spread    p_side - ask
    minus fee       p_side - ask - fee
    minus margin    p_side - se - ask' - fee(ask')   i.e. ask <= ceiling, the registered rule
"""
from __future__ import annotations

import json
import sqlite3
import statistics

import numpy as np
import polars as pl

from ..config import Config
from ..entry_models.pricing import fee, price_ceiling
from ..priceset.build import processed_dir
from .common import EXP2, OUT, ROOT, STATE, clean, jdump, sha_file

PRIMARY_DOMAINS = ('politics', 'geopolitics', 'tech', 'economy')
ARM = 'S1-P0-T600'
CUTOFF_TS = 1790812800          # 2026-10-01, the frozen EM1 training cutoff
EMBARGO = 2 * 86400


def decompose(row: dict, rate: float, k: float = 1.0) -> dict:
    """One evaluated journal row -> the quantities of the side the model leans to."""
    mid_a = row['reference_probability_A']
    ph, se = row['p_hat'], row['se']
    side = 'A' if ph >= mid_a else 'B'
    c = next(x for x in row['candidates'] if x['side'] == side)
    mid = mid_a if side == 'A' else 1 - mid_a
    p = ph if side == 'A' else 1 - ph
    ask, bid = c['ask'], c['bid']
    f = fee(ask, rate)
    ceiling = price_ceiling(p, se, k, rate)
    correction, gross, net, conservative = p - mid, p - ask, p - ask - f, p - k * se - ask - f
    if gross <= 0:
        cause = 'correction_smaller_than_distance_to_ask'
    elif net <= 0:
        cause = 'fee_absorbs_edge'
    elif conservative <= 0:
        cause = 'uncertainty_margin_absorbs_edge'
    else:
        cause = 'not_rejected_by_ceiling'
    return {'side': side, 'market_reference': mid, 'predicted': p, 'uncertainty_se': se, 'ask': ask, 'bid': bid,
            'spread': ask - bid, 'half_spread': (ask - bid) / 2, 'fee_at_ask': f, 'model_correction': correction,
            'gross_edge_at_ask': gross, 'net_edge_at_ask': net, 'conservative_edge_at_ask': conservative,
            'ceiling': ceiling, 'ask_minus_ceiling': None if ceiling is None else ask - ceiling,
            'spread_gate_passed': (ask - bid) / 2 <= 0.010000000001, 'first_binding_cause': cause,
            # counterfactuals (diagnostic): what would remain with a tight book at the same midpoint
            'edge_with_half_cent_half_spread_no_margin': p - min(mid + 0.005, 0.999) - fee(min(mid + 0.005, 0.999), rate),
            'edge_with_half_cent_half_spread_with_margin': p - k * se - min(mid + 0.005, 0.999) - fee(min(mid + 0.005, 0.999), rate)}


def _quantiles(values) -> dict | None:
    v = np.array([x for x in values if x is not None], float)
    if not v.size:
        return None
    q = np.quantile(v, [0, .1, .25, .5, .75, .9, 1])
    return {'n': int(v.size), 'min': q[0], 'p10': q[1], 'p25': q[2], 'median': q[3], 'p75': q[4], 'p90': q[5], 'max': q[6], 'mean': float(v.mean())}


def training_support(cfg: Config) -> dict:
    """Rows and events behind each frozen EM1 horizon x category term. Uses prices and close times only, no outcome."""
    d = processed_dir(cfg)
    obs = pl.read_parquet(d / 'observations.parquet').filter(pl.col('calib'))
    mk = pl.read_parquet(d / 'markets.parquet').select('cid', 'closed_ts')
    obs = obs.join(mk, on='cid', how='left').filter(pl.col('closed_ts') + EMBARGO < CUTOFF_TS)
    out = {}
    for r in obs.group_by('horizon', 'category').agg(pl.len().alias('rows'), pl.col('event_id').n_unique().alias('events')).sort('horizon', 'category').to_dicts():
        out.setdefault(r['horizon'], {})[r['category']] = {'rows': r['rows'], 'events': r['events']}
    return out


def run() -> dict:
    from ..em1_paper.engine import RATES
    manifest = json.loads((EXP2 / 'candidate_manifest.json').read_text())
    usable = {(r['market'], r['horizon']) for r in manifest['rows'] if r['usable_at_decision']}
    db_path = EXP2 / 'EM1__first_row_in_window.db'
    db = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    meta = {r[0]: json.loads(r[1]) for r in db.execute('SELECT id,metadata FROM markets')}
    rows = [json.loads(r[0]) for r in db.execute('SELECT payload FROM decisions WHERE arm=?', (ARM,))]
    db.close()
    domain = [r for r in rows if meta[r['market']]['category'] in PRIMARY_DOMAINS and (r['market'], r['horizon']) in usable]
    evaluated, skipped = [], []
    for r in domain:
        category = meta[r['market']]['category']
        if 'p_hat' in r:
            evaluated.append({'category': category, 'horizon': r['horizon'], 'market': r['market'], 'reason': r['reason'],
                              **decompose(r, RATES[category])})
        else:
            ref = r.get('reference_probability_A')
            why = r['reason']
            if why == 'no_model_or_input_outside_valid_range' and ref is not None:
                why = 'reference_outside_valid_range_0.02_0.98' if not 0.02 <= ref <= 0.98 else 'no_model_for_horizon'
            skipped.append({'category': category, 'horizon': r['horizon'], 'market': r['market'], 'why': why, 'market_reference_A': ref})

    def count(items, key):
        out = {}
        for x in items:
            out[x[key]] = out.get(x[key], 0) + 1
        return dict(sorted(out.items()))

    keys = ('market_reference', 'predicted', 'uncertainty_se', 'ask', 'spread', 'half_spread', 'fee_at_ask', 'model_correction',
            'gross_edge_at_ask', 'net_edge_at_ask', 'conservative_edge_at_ask', 'ask_minus_ceiling')
    support = training_support(Config())
    used_cells = {(x['horizon'], x['category']) for x in evaluated}
    frozen = json.loads((ROOT / 'experiments/manifests/frozen_v3_candidates.json').read_text())['body']['entry_model']
    summary = {
        'label': 'DIAGNOSTIC on the consumed experiment 2 journal. Not tuned on, not independent evidence.',
        'attribution': 'Quote data © Vike (vike.io).',
        'journal': {'file': db_path.name, 'sha256': sha_file(db_path), 'arm': ARM},
        'primary_domains': list(PRIMARY_DOMAINS),
        'usable_decisions': len(domain), 'model_evaluations': len(evaluated), 'not_evaluated': len(skipped),
        'not_evaluated_reasons': count(skipped, 'why'),
        'journal_rejection_reasons': count(evaluated, 'reason'),
        'evaluated_by_category': count(evaluated, 'category'), 'evaluated_by_horizon': count(evaluated, 'horizon'),
        'first_binding_cause': count(evaluated, 'first_binding_cause'),
        'first_binding_cause_by_category': {c: count([x for x in evaluated if x['category'] == c], 'first_binding_cause')
                                            for c in count(evaluated, 'category')},
        'distributions': {k: _quantiles([x[k] for x in evaluated]) for k in keys},
        'books': {'half_spread_within_one_cent': sum(x['spread_gate_passed'] for x in evaluated),
                  'spread_above_10_cents': sum(x['spread'] > 0.10 + 1e-9 for x in evaluated),
                  'spread_above_50_cents': sum(x['spread'] > 0.50 + 1e-9 for x in evaluated)},
        'among_tight_books_only': {'n': sum(x['spread_gate_passed'] for x in evaluated),
                                   'first_binding_cause': count([x for x in evaluated if x['spread_gate_passed']], 'first_binding_cause'),
                                   'model_correction': _quantiles([x['model_correction'] for x in evaluated if x['spread_gate_passed']])},
        'counterfactual_same_midpoint_half_cent_half_spread': {
            'positive_edge_without_margin': sum(x['edge_with_half_cent_half_spread_no_margin'] > 0 for x in evaluated),
            'positive_edge_with_margin': sum(x['edge_with_half_cent_half_spread_with_margin'] > 0 for x in evaluated),
            'warning': 'a midpoint of a wide book is not a price anyone offered; this only isolates the size of the correction'},
        'coefficient_support': {h: {c: support.get(h, {}).get(c, {'rows': 0, 'events': 0}) for c in sorted({c for hh, c in used_cells if hh == h})}
                                for h in sorted({h for h, _ in used_cells})},
        'frozen_model': {h: {'n_train': s['n_train'], 'category_ridge': s['lam_c']} for h, s in frozen.items()},
    }
    jdump(STATE / 'em1_rejection_rows.json', clean({'evaluated': evaluated, 'not_evaluated': skipped}))
    jdump(OUT / 'em1_rejection_analysis.json', clean(summary))
    return summary


if __name__ == '__main__':
    print(json.dumps(clean(run()), indent=1))
