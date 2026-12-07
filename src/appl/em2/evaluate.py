"""Predictive evaluation of the walk-forward predictions, exactly as registered. Every comparison is paired on the rows where
both models have a prediction; the inference unit is the event."""
from __future__ import annotations

import json

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..calibration.stats import ratio_summary
from ..config import Config
from ..multi_strategy import holdout_identity as H
from . import features as F
from . import model as EM
from . import registration
from .common import OUT, ROOT, STATE, clean, jdump, registry, utc
from .data import DOMAINS, HOLDOUT_FLOOR_TS

SEED, B = 20261207, 2000
ALPHA = 0.05
REGIONS = (0.0, 0.10, 0.25, 0.45, 0.55, 0.75, 0.90, 0.95, 0.98, 1.0)
MODELS = ('EM2-MF-0', 'EM2-MF-A', 'EM2-MF-AX', 'EM2-MF-NL', 'EM2-MF-AF', 'EM1-WF', 'EM1-FROZEN', 'C5-LOGISTIC', 'C5-HIER',
          'CAL60-30D', 'CAL70-24H', 'CAL70-6H')
DETAILED = ('EM2-MF-0', 'EM2-MF-A', 'EM2-MF-AX', 'EM2-MF-NL', 'EM1-WF')
LABELS = {'EM1-FROZEN': 'LEAKY on this data: trained on outcomes later than the decisions. Reference only.',
          'EM2-MF-AF': 'exploratory: trade-tape rows only'}


def losses(p, y):
    p = np.clip(p, 0.001, 0.999)
    return {'log_loss': -(y * np.log(p) + (1 - y) * np.log(1 - p)), 'brier': (p - y) ** 2}


def block_ids(d: pl.DataFrame) -> np.ndarray:
    """domain x calendar week of the scheduled end: a coarser unit for outcomes shared across events."""
    return np.array([f'{dom}|{int(e) // 604800}' for dom, e in zip(d['domain'].to_list(), d['E'].to_list())])


def paired(d: pl.DataFrame, model: str, base: str = 'B0', *, blocks: bool = False, equal_event: bool = False) -> dict:
    """Loss of `model` minus loss of `base` (negative favours the model) on rows where both exist."""
    pm = d[f'p:{model}'].to_numpy()
    pb = d['p'].to_numpy() if base == 'B0' else d[f'p:{base}'].to_numpy()
    ok = np.isfinite(pm) & np.isfinite(pb)
    if not ok.any():
        return {'n_rows': 0}
    s = d.filter(pl.Series(ok))
    y = s['y'].to_numpy()
    w = (s.select((1.0 / pl.len().over('event_id')).alias('w'))['w'].to_numpy() if equal_event else T.event_weights(s))
    cl = s['event_id'].to_numpy()
    out = {'n_rows': int(ok.sum()), 'n_events': int(len(np.unique(cl)))}
    lm, lb = losses(pm[ok], y), losses(pb[ok], y)
    for metric in ('log_loss', 'brier'):
        r = ratio_summary(lm[metric] - lb[metric], w, cl, B, SEED)
        out[metric] = {'model': float(np.sum(w * lm[metric]) / w.sum()), 'base': float(np.sum(w * lb[metric]) / w.sum()),
                       'difference': r['est'], 'lo': r['lo'], 'hi': r['hi'], 'p': r['p']}
        if blocks:
            rb = ratio_summary(lm[metric] - lb[metric], w, block_ids(s), B, SEED)
            out[metric]['block_bootstrap'] = {'blocks': rb['n_clusters'], 'lo': rb['lo'], 'hi': rb['hi'], 'p': rb['p']}
    return out


def calibration_line(d: pl.DataFrame, model: str) -> dict:
    """Weighted logistic regression of the outcome on logit(prediction). Perfect: intercept 0, slope 1."""
    p = d['p'].to_numpy() if model == 'B0' else d[f'p:{model}'].to_numpy()
    ok = np.isfinite(p)
    if ok.sum() < 50:
        return {'n_rows': int(ok.sum())}
    s = d.filter(pl.Series(ok))
    x = F.lg(p[ok])
    Z = np.column_stack([np.ones_like(x), x])
    y, w, zero = s['y'].to_numpy(), T.event_weights(s), np.zeros(len(x))
    lam = np.array([1e-9, 1e-9])
    beta = EM.newton(Z, zero, y, w, lam)
    cov = EM.sandwich(Z, zero, y, w, lam, beta, s['event_id'].to_numpy())
    se = np.sqrt(np.diag(cov))
    return {'n_rows': int(ok.sum()), 'intercept': beta[0], 'intercept_se': se[0], 'slope': beta[1], 'slope_se': se[1]}


def holm(ps: dict) -> dict:
    items = sorted(ps.items(), key=lambda kv: kv[1])
    out, running = {}, 0.0
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (len(items) - i) * p))
        out[k] = running
    return out


def bh(ps: dict) -> dict:
    items = sorted((kv for kv in ps.items() if kv[1] is not None and np.isfinite(kv[1])), key=lambda kv: kv[1])
    m, out, running = len(items), {}, 1.0
    for rank in range(m, 0, -1):
        k, p = items[rank - 1]
        running = min(running, p * m / rank)
        out[k] = running
    return out


def region_table(d: pl.DataFrame) -> list:
    q = d['p'].to_numpy()
    out = []
    for lo, hi in zip(REGIONS[:-1], REGIONS[1:]):
        inside = T.region_mask(q, lo, hi)
        if not inside.any():
            out.append({'region': [lo, hi], 'n_rows': 0})
            continue
        s = d.filter(pl.Series(inside))
        w, y = T.event_weights(s), s['y'].to_numpy()
        row = {'region': [lo, hi], 'n_rows': s.height, 'n_events': s['event_id'].n_unique(),
               'outcome_frequency': float(np.sum(w * y) / w.sum()), 'mean_market': float(np.sum(w * s['p'].to_numpy()) / w.sum()), 'models': {}}
        for m in DETAILED:
            r = paired(s, m)
            if r['n_rows']:
                ph = s[f'p:{m}'].to_numpy()
                ok = np.isfinite(ph)
                row['models'][m] = {'mean_prediction': float(np.sum(w[ok] * ph[ok]) / w[ok].sum()), 'log_loss_difference_vs_market': r['log_loss']['difference'],
                                    'lo': r['log_loss']['lo'], 'hi': r['log_loss']['hi']}
        out.append(row)
    return out


def uncertainty_check(pool_pred: pl.DataFrame, n_boot: int = 200) -> dict:
    """Compare the sandwich standard error with an event bootstrap of the EM2-MF-AX fit on the last block's training set."""
    from .data import labelled
    from .walkforward import training_rows
    cfg = Config()
    pool = labelled(cfg, pl.read_parquet(STATE / 'features.parquet')).filter(~pl.col('is_sport'))
    start = int(pool_pred['block_start'].max())
    test = pool_pred.filter(pl.col('block_start') == start)
    train = training_rows(pool, start, test['event_id'].unique().to_list(), 2)
    w = T.event_weights(train)
    m = EM.EM2.variant('EM2-MF-AX').fit(train, w)
    probe = pool_pred.sample(n=min(500, pool_pred.height), seed=SEED)
    _, se = m.predict(probe)
    rng = np.random.default_rng(SEED)
    events = train['event_id'].to_numpy()
    uniq, idx = np.unique(events, return_inverse=True)
    rows_of = [np.flatnonzero(idx == i) for i in range(len(uniq))]
    Z, off = m.design(train)
    Zp, offp = m.design(probe)
    y, lam = train['y'].to_numpy(), m.penalty(m.lam_s, m.lam_f)
    preds = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(uniq), len(uniq))
        rows = np.concatenate([rows_of[i] for i in pick])
        beta = EM.newton(Z[rows], off[rows], y[rows], w[rows], lam, m.beta)
        preds.append(EM.sigmoid(offp + Zp @ beta))
    boot = np.std(np.array(preds), axis=0, ddof=1)
    p, _ = m.predict(probe)
    return {'probe_rows': probe.height, 'bootstrap_resamples': n_boot, 'median_sandwich_se': float(np.median(se)),
            'median_bootstrap_se': float(np.median(boot)), 'median_ratio_sandwich_to_bootstrap': float(np.median(se / np.maximum(boot, 1e-9))),
            'median_outcome_sd_sqrt_p_1_p': float(np.median(np.sqrt(p * (1 - p)))),
            'median_absolute_correction': float(np.median(np.abs(p - probe['p'].to_numpy())))}


def split_audit(pred: pl.DataFrame, info: dict) -> dict:
    full = pl.read_parquet(STATE / 'features.parquet')
    reg = H.ProtectedRegistry.from_json(json.loads((ROOT / 'data/protected/identity_registry.json').read_text()))
    blocks = info['primary']['blocks']
    late = [b for b in blocks if b['latest_training_close_plus_embargo'] >= b['start']]
    cids = {c.lower() for c in full['cid'].to_list()}
    events = {str(e) for e in full['event_id'].to_list()}
    by_ds = {d: set(full.filter(pl.col('dataset') == d)['event_id'].to_list()) for d in full['dataset'].unique().to_list()}
    ds = list(by_ds.values())
    return {'rule': 'training: closed_ts + embargo < block start; events of the block removed from training',
            'blocks': [{**{k: b[k] for k in ('test_rows', 'train_rows', 'train_events')}, 'block_start': utc(b['start']),
                        'latest_training_close_plus_embargo': utc(b['latest_training_close_plus_embargo'])} for b in blocks],
            'blocks_violating_the_outcome_cutoff': len(late), 'blocks_skipped_for_too_little_history': info['primary']['skipped_blocks_too_little_history'],
            'latest_decision_utc': utc(full['t'].max()), 'latest_scheduled_end_utc': utc(full['end_ts'].max()), 'holdout_floor_utc': utc(HOLDOUT_FLOOR_TS),
            'protected_identity_overlap': {'condition_ids': len(cids & reg.conditions), 'event_ids': len(events & reg.events),
                                           'note': 'identifiers only; recurring-series relation cannot be tested without slugs in this dataset'},
            'events_shared_between_datasets': len(ds[0] & ds[1]) if len(ds) == 2 else 0,
            'predictions_per_period': {r['period']: r['len'] for r in pred.group_by('period').len().to_dicts()},
            'known_limits': ['closed_ts and the scheduled end are the latest metadata values, not historical snapshots',
                             'close time stands in for outcome availability (ASSUMPTION); 7-day embargo reported as sensitivity',
                             'events can share a real-world cause (same city weather, same coin price); a domain x week block bootstrap is reported'],
            'independence': 'NO INDEPENDENT VALIDATION AVAILABLE: every dataset used had been read by an earlier study'}


def run() -> dict:
    doc = registration.verify()
    pred = pl.read_parquet(STATE / 'predictions.parquet')
    info = json.loads((STATE / 'walkforward_info.json').read_text())
    head = {'registration_sha256': registration.body_hash(doc), 'evidence': 'DEVELOPMENTAL. NO INDEPENDENT VALIDATION AVAILABLE.',
            'weights': '1 / (markets of the same event at the same horizon); interval: event-cluster bootstrap'}

    comparison = {}
    for m in MODELS:
        comparison[m] = {'label': LABELS.get(m), 'vs_market': paired(pred, m, blocks=True), 'vs_market_equal_event_weight': paired(pred, m, equal_event=True),
                         'calibration': calibration_line(pred, m), 'market_calibration_same_rows': calibration_line(
                             pred.filter(pl.Series(np.isfinite(pred[f'p:{m}'].to_numpy()))), 'B0')}
        if m != 'EM1-WF':
            comparison[m]['vs_EM1-WF'] = paired(pred, m, 'EM1-WF')
    comparison['FAVOURITE'] = {'label': 'predicts the market price: identical to B0 as a forecast'}
    jdump(OUT / 'predictive_comparison.json', clean(head | {'rows': pred.height, 'events': pred['event_id'].n_unique(), 'models': comparison,
                                                           'calibration_by_region': region_table(pred),
                                                           'by_horizon': {h: {m: paired(pred.filter(pl.col('horizon') == h), m) for m in DETAILED}
                                                                          for h in pred['horizon'].unique().sort().to_list()},
                                                           'calibration_by_horizon': {h: {m: calibration_line(pred.filter(pl.col('horizon') == h), m)
                                                                                          for m in ('B0', 'EM2-MF-AX', 'EM1-WF')}
                                                                                      for h in pred['horizon'].unique().sort().to_list()}}))

    # primary family
    tests = {'H1': ('EM2-MF-AX', 'B0'), 'H2': ('EM2-MF-AX', 'EM1-WF'), 'H3': ('EM2-MF-A', 'B0'), 'H4': ('EM2-MF-AX', 'EM2-MF-0')}
    primary = {k: paired(pred, a, b, blocks=True) for k, (a, b) in tests.items()}
    adjusted = holm({k: v['log_loss']['p'] for k, v in primary.items()})
    for k, (a, b) in tests.items():
        primary[k].update(model=a, base=b, holm_p=adjusted[k],
                          periods={p: paired(pred.filter(pl.col('period') == p), a, b) for p in ('P1', 'P2', 'P3')})
    h1 = primary['H1']
    criterion = {'holm_p_below_alpha': h1['holm_p'] < ALPHA and h1['log_loss']['difference'] < 0,
                 'negative_in_every_period': all(h1['periods'][p]['log_loss']['difference'] < 0 for p in ('P1', 'P2', 'P3')),
                 'block_bootstrap_below_zero': h1['log_loss']['block_bootstrap']['hi'] < 0}
    sens = pl.read_parquet(STATE / 'predictions_embargo7.parquet')
    sensitivity = {m: paired(sens, m, blocks=True) for m in EM.VARIANTS}
    stats = head | {'primary_family': primary, 'multiple_testing': 'Holm across H1 to H4 on cluster-robust p values of the log-loss difference',
                    'improves_on_market': {**criterion, 'verdict': all(criterion.values())},
                    'embargo_7_days': sensitivity, 'uncertainty_check': uncertainty_check(pred), 'flow': info['primary'].get('flow')}
    af = paired(pred, 'EM2-MF-AF', 'EM2-MF-A')
    stats['flow_increment_AF_vs_A'] = {**af, 'verdict': 'UNDERPOWERED' if af.get('n_events', 0) < 100 else 'evaluated'}
    jdump(OUT / 'statistical_evaluation.json', clean(stats))

    # ablations: positive "cost_of_removal" means the family was helping
    variants = {'without_momentum': 'without_momentum', 'without_level_and_range': 'without_level_and_range',
                'without_volatility_and_activity': 'without_volatility_and_activity', 'without_cross_market': 'EM2-MF-A',
                'structure_only_0': 'EM2-MF-0'}
    ablation = {}
    for name, col in variants.items():
        r = paired(pred, col, 'EM2-MF-AX')
        ablation[name] = {**r, 'vs_market': paired(pred, col)}
    q = bh({k: v['log_loss']['p'] for k, v in ablation.items()})
    for k in ablation:
        ablation[k]['bh_q'] = q.get(k)
    cross_rows = pred.filter(pl.col('group_logadj').is_finite())
    jdump(OUT / 'feature_ablation.json', clean(head | {
        'reading': 'difference = log loss of the reduced model minus the full EM2-MF-AX; positive means the removed family helped',
        'full_AX_vs_market': paired(pred, 'EM2-MF-AX', blocks=True), 'ablations': ablation,
        'cross_market_on_its_own_support': {'AX_vs_A': paired(cross_rows, 'EM2-MF-AX', 'EM2-MF-A'), 'AX_vs_market': paired(cross_rows, 'EM2-MF-AX')},
        'order_flow': {'AF_vs_A_on_tape_rows': af, 'verdict': 'UNDERPOWERED' if af.get('n_events', 0) < 100 else 'evaluated'},
        'liquidity_order_book': 'UNAVAILABLE for training (see reports/em2/economic_results.json, microstructure probes)',
        'external_data': 'UNAVAILABLE'}))

    # domains
    domains = {}
    for dom in DOMAINS:
        s = pred.filter(pl.col('domain') == dom)
        if not s.height:
            continue
        domains[dom] = {m: paired(s, m, blocks=True) for m in DETAILED}
        domains[dom]['AX_periods'] = {p: paired(s.filter(pl.col('period') == p), 'EM2-MF-AX') for p in ('P1', 'P2', 'P3')}
        domains[dom]['calibration'] = {m: calibration_line(s, m) for m in ('B0', 'EM2-MF-AX')}
    qd = bh({d: v['EM2-MF-AX']['log_loss']['p'] for d, v in domains.items()})
    for dom, v in domains.items():
        r = v['EM2-MF-AX']
        negative = sum(1 for p in v['AX_periods'].values() if p['n_rows'] and p['log_loss']['difference'] < 0)
        v['bh_q'] = qd.get(dom)
        v['deserves_investigation'] = bool(r['n_events'] >= 50 and r['log_loss']['difference'] < 0 and qd.get(dom, 1) < 0.10 and negative >= 2)
    jdump(OUT / 'category_results.json', clean(head | {'predictive': domains}))
    jdump(OUT / 'chronological_split_audit.json', clean(head | split_audit(pred, info)))
    summary = {'H': {k: {'diff': v['log_loss']['difference'], 'lo': v['log_loss']['lo'], 'hi': v['log_loss']['hi'], 'holm_p': v['holm_p']} for k, v in primary.items()},
               'improves_on_market': criterion, 'domains_deserving_investigation': [d for d, v in domains.items() if v['deserves_investigation']]}
    registry({'stage': 'evaluate', 'registration_sha256': head['registration_sha256'], 'primary': summary['H'], 'criterion': criterion})
    return summary
