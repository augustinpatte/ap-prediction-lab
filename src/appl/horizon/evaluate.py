"""Scoring of the walk-forward predictions, as registered. Every difference is paired on rows where both predictions exist."""
from __future__ import annotations

import json

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..calibration.stats import ratio_summary
from ..config import Config
from ..em2 import evaluate as E2
from ..em2.common import clean, jdump
from ..vike_research import culture_model
from . import OUT, STATE
from . import data as H
from . import model as M
from .walkforward import VARIANTS, support_cells

EXISTING = ('EM1-WF', 'EM2-MF-0', 'EM2-MF-AX', 'C1-WF')


def compare(d: pl.DataFrame, model: str, base: str = 'B0', *, equal_event: bool = False) -> dict:
    """Loss of `model` minus loss of `base` (negative favours the model), with event, end-week and family intervals."""
    pm = d[f'p:{model}'].to_numpy()
    pb = d['p'].to_numpy() if base == 'B0' else d[f'p:{base}'].to_numpy()
    ok = np.isfinite(pm) & np.isfinite(pb)
    if not ok.any():
        return {'n_rows': 0}
    s = d.filter(pl.Series(ok))
    y = s['y'].to_numpy()
    w = s.select((1.0 / pl.len().over('event_id')).alias('w'))['w'].to_numpy() if equal_event else T.event_weights(s)
    out = {'n_rows': int(ok.sum()), 'n_events': s['event_id'].n_unique()}
    lm, lb = E2.losses(pm[ok], y), E2.losses(pb[ok], y)
    clusters = {'event': s['event_id'].to_numpy(), 'end_week': (s['E'] // 604800).to_numpy(), 'family': s['family'].to_numpy()}
    for metric in ('log_loss', 'brier'):
        diff = lm[metric] - lb[metric]
        out[metric] = {'model': float(np.sum(w * lm[metric]) / w.sum()), 'base': float(np.sum(w * lb[metric]) / w.sum())}
        for name, cl in clusters.items():
            r = ratio_summary(diff, w, cl, E2.B, E2.SEED)
            out[metric][name] = {k: r[k] for k in ('est', 'lo', 'hi', 'se', 'p', 'n_clusters')}
        out[metric]['difference'] = out[metric]['event']['est']
    return out


def one_per_market(d: pl.DataFrame) -> pl.DataFrame:
    """The first drawn instant of each market, in an order that ignores everything but the hash of its identity."""
    return d.sort(['cid', 'horizon', 'draw']).with_columns(r=pl.struct('cid', 'horizon', 'draw').hash(seed=H.SEED)) \
        .sort(['cid', 'r']).unique('cid', keep='first', maintain_order=True)


def post_hoc(base: pl.DataFrame) -> dict:
    """Added AFTER the registered results were seen, to explain why the sensitivities (which cover fewer weeks) differ from the
    main run. It changes no gate and no verdict."""
    first = int(base['block_start'].min())
    out = {'note': 'chosen after seeing the registered results; the registered numbers stay primary',
           'first_block': {'start': first, 'rows': base.filter(pl.col('block_start') == first).height,
                           **{m: compare(base.filter(pl.col('block_start') == first), m) for m in M.CANDIDATES}},
           'without_first_block': {m: compare(base.filter(pl.col('block_start') != first), m) for m in M.CANDIDATES + ('S0',)},
           'variants_on_their_own_blocks': {}}
    for v in VARIANTS:
        if v == 'base':
            continue
        d = pl.read_parquet(STATE / f'predictions_{v}.parquet')
        common = base.filter(pl.col('block_start').is_in(d['block_start'].unique().to_list()))
        out['variants_on_their_own_blocks'][v] = {
            m: {'main_run': compare(common, m)['log_loss']['difference'], 'variant': compare(d, m)['log_loss']['difference']}
            for m in M.CANDIDATES}
    return out


def gates(results: dict) -> dict:
    out = {}
    for name in M.CANDIDATES:
        r = results['primary'][name]
        ll = r['log_loss']
        sens = [results['sensitivity'][v][name]['log_loss']['difference'] for v in VARIANTS if v != 'base']
        g = {'G1': bool(results['holm'][name] < 0.05 and ll['difference'] < 0),
             'G2': all(results['by_period'][p][name]['log_loss']['difference'] < 0 for p in ('P1', 'P2', 'P3')),
             'G3': bool(ll['end_week']['hi'] < 0 and ll['family']['hi'] < 0),
             'G4': results['monotone_violation_share_max'][name] == 0.0,
             'G5': all(x < 0 for x in sens)}
        out[name] = g | {'passes_predictive_gates': all(g.values())}
    return out


def frozen_c1(exact: pl.DataFrame) -> pl.DataFrame:
    frozen = json.loads(culture_model.FROZEN.read_text())
    where = ((exact['domain'] == 'pop-culture') & exact['horizon'].is_in(list(culture_model.HORIZONS))).to_numpy()
    ph = np.full(exact.height, np.nan)
    ph[where] = culture_model.predict(frozen, exact['p'].to_numpy()[where])[0]
    return exact.with_columns(pl.Series('p:C1-FROZEN', ph))


def run(cfg: Config) -> dict:
    base = pl.read_parquet(STATE / 'predictions_base.parquet')
    exact = frozen_c1(pl.read_parquet(STATE / 'predictions_exact.parquet'))
    cells = support_cells()
    models = M.CANDIDATES + ('S0', 'CT-E')
    out = {'id': 'CONTINUOUS-3 predictive results', 'evidence': 'DEVELOPMENTAL. NO INDEPENDENT VALIDATION AVAILABLE.',
           'rows': base.height, 'events': base['event_id'].n_unique(), 'families': base['family'].n_unique(),
           'markets': base['cid'].n_unique(), 'first_instant': int(base['t'].min()), 'last_instant': int(base['t'].max())}
    out['primary'] = {m: compare(base, m) for m in models}
    out['holm'] = E2.holm({m: out['primary'][m]['log_loss']['event']['p'] for m in M.CANDIDATES})
    out['against_S0'] = {m: compare(base, m, 'S0') for m in M.CANDIDATES + ('CT-E',)}
    out['calibration'] = {m: E2.calibration_line(base, m) for m in ('B0',) + models}
    out['by_period'] = {p: {m: compare(base.filter(pl.col('period') == p), m) for m in models} for p in ('P1', 'P2', 'P3')}
    out['by_bin'] = {b: {m: compare(base.filter(pl.col('horizon') == b), m) for m in models} for b in H.BINS}
    cats = sorted(base['category'].unique().to_list())
    out['by_category'] = {c: {m: compare(base.filter(pl.col('category') == c), m) for m in models} for c in cats}
    ps = {f'{c}|{m}': out['by_category'][c][m]['log_loss']['event']['p'] for c in cats for m in M.CANDIDATES}
    out['by_category_bh'] = E2.bh(ps)
    price_in = base.filter(pl.col('p').is_between(0.02, 0.98))
    out['restrictions'] = {
        'price_0.02_to_0.98': {m: compare(price_in, m) for m in models},
        'supported_cells_only': {m: compare(base.filter(pl.Series(M.supported(base, cells))), m) for m in models},
        'equal_weight_per_event': {m: compare(base, m, equal_event=True) for m in models},
        'one_instant_per_market': {m: compare(one_per_market(base), m) for m in models}}
    out['sensitivity'] = {'base': {m: out['primary'][m] for m in M.CANDIDATES}}
    for v in VARIANTS:
        if v != 'base':
            d = pl.read_parquet(STATE / f'predictions_{v}.parquet')
            out['sensitivity'][v] = {m: compare(d, m) for m in M.CANDIDATES + ('S0',)}
    mono = {m: 0.0 for m in M.CANDIDATES}
    info = json.loads((STATE / 'walkforward_base.json').read_text())
    for block in info['blocks']:
        for m, share in block['monotone_violations'].items():
            mono[m] = max(mono[m], share)
    out['monotone_violation_share_max'] = mono
    every = models + EXISTING + ('EM1-FROZEN', 'C1-FROZEN')
    out['exact_horizons'] = {
        'rows': exact.height, 'events': exact['event_id'].n_unique(),
        'against_market': {m: compare(exact, m) for m in every},
        'paired': {f'{m} minus {o}': compare(exact, m, o) for m in M.CANDIDATES + ('CT-E', 'S0') for o in EXISTING},
        'calibration': {m: E2.calibration_line(exact, m) for m in ('B0',) + every},
        'leaky_reference': ['EM1-FROZEN', 'C1-FROZEN']}
    out['gates'] = gates(out)
    out['post_hoc'] = post_hoc(base)
    jdump(OUT / 'predictive_results.json', clean(out))
    return {'primary': {m: (out['primary'][m]['log_loss']['difference'], out['primary'][m]['log_loss']['event']['lo'],
                            out['primary'][m]['log_loss']['event']['hi']) for m in models},
            'holm': out['holm'], 'gates': out['gates'], 'mono': mono}
