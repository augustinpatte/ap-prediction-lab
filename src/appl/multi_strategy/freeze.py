"""Recover the historical leads, estimate their frozen parameters and verify/rebuild the C5 models.

Everything here uses only V2 development+validation observations whose outcome was known strictly before the
training cutoff (2026-10-01, embargo 2 days), the same pool the frozen EM1 model used. The sealed V2 final period,
dataset A2 outcomes and the November 2026 Vike archive are never read. Outputs are written once and then hashed into
config/preregistration_multi_strategy.yaml; nothing is refitted after the archive outcomes are seen.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import polars as pl

from appl.calibration import models as M
from appl.calibration import tables as T
from appl.config import Config
from appl.multi_strategy.interface import canonical_hash
from appl.priceset.build import processed_dir
from appl.statistics.core import logit, sigmoid
from appl.v3 import walkforward as W
from appl.v3.leads import LEADS

CUTOFF_UTC = '2026-10-01'
CUTOFF_TS = int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp())
EMBARGO_DAYS = 2
CAL_K = 2.0       # margin multiplier for lead-derived rules: the leads were the extremes of a >= 210-cell family
CELL_MAP = {'CAL60-30D': 'L1_sideB_60_30d', 'CAL70-24H': 'L2_sideB_70_24h', 'CAL70-6H': 'L3_sideB_70_6h',
            'FAV90': 'L4_sideA_90_72h', 'FAV98': 'L5_sideA_98_72h'}
MIN_CLUSTERS_FOR_RULE = 30     # below this a cell estimate is not frozen into an economic rule


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 22), b''):
            h.update(chunk)
    return h.hexdigest()


def line_of(path: Path, needle: str) -> int | None:
    for i, line in enumerate(path.read_text().splitlines(), 1):
        if needle in line:
            return i
    return None


def training_pool(cfg) -> pl.DataFrame:
    # Same chronology as the frozen EM1 model (n_rows 1h = 5072): market closure stands in for outcome availability
    # (legacy_v3 labelled replay), because recorded outcome-availability timestamps cover too few markets.
    pool = W.load(cfg, legacy_v3=True)
    return W.known_before(pool, CUTOFF_TS, EMBARGO_DAYS, legacy_v3=True)


def cell_estimate(pool, horizon, side, lo, hi, costs, B=1500, seed=0) -> dict:
    r = T.region_table(pool, horizon, side, lo, hi, costs, B, seed)
    keep = ('n_obs', 'diff_n_clusters', 'diff_est', 'diff_lo', 'diff_hi', 'diff_se', 'diff_p', 'n_eff_events', 'mean_q', 'freq')
    return {k: r.get(k) for k in keep}


def reconstruct_leads(cfg, pool) -> dict:
    root = cfg.root
    leads_src = root / 'src/appl/v3/leads.py'
    tables_src = root / 'src/appl/calibration/tables.py'
    prior = json.loads((root / 'data/derived/leads.json').read_text())['leads']
    a2 = json.loads((root / 'reports/v3/hypothesis_results.json').read_text())['leads_reanalysis']['a2_fresh_events']
    costs = cfg.prereg_v2['costs_for_sensitivity']
    rows = {}
    for name, (h, side, lo, hi) in LEADS.items():
        cell = cell_estimate(pool, h, side, lo, hi, costs)
        mir_side = 'A' if side == 'B' else 'B'
        mirror = cell_estimate(pool, h, mir_side, round(1 - hi, 4), round(1 - lo, 4), costs)
        gap = None if cell['freq'] is None else cell['freq'] - cell['mean_q']
        old = prior[name]
        rows[name] = {
            'lead_id': name, 'cal_strategy': next((s for s, n in CELL_MAP.items() if n == name), None),
            'original_hypothesis_family': 'V2 C1_cells: calibration difference per horizon x level x side (config/preregistration_v2.yaml experiment_families.C1_cells)',
            'source': {'definition': f'src/appl/v3/leads.py:{line_of(leads_src, name)}', 'contract_orientation': f"src/appl/calibration/tables.py:{line_of(tables_src, 'def contract_view')}",
                       'region_rule': f"src/appl/calibration/tables.py:{line_of(tables_src, 'def region_mask')}",
                       'net_buy_economics': f"src/appl/calibration/tables.py:{line_of(tables_src, 'net_buy')}",
                       'sign_annotation': 'reports/v3_1_quality/v3_report_annotations.md section 1 (the V3 prose had both directions reversed)'},
            'horizon': h, 'named_side': side,
            'named_side_meaning': 'A = first-listed outcome at its price p, outcome y; B = its complement at price 1-p, outcome 1-y',
            'probability_bin': {'lo': lo, 'hi': hi, 'rule': 'lo <= q < hi where q is the price of the NAMED contract (hi inclusive only when hi == 1)'},
            'signed_gap_definition': 'observed outcome frequency of the NAMED contract minus its mean market price (positive: the named contract won more often than priced)',
            'training_pool_estimate': cell, 'training_pool_gap': gap,
            'sign_check': {'diff_est_equals_freq_minus_mean_q': bool(gap is not None and abs(gap - cell['diff_est']) < 1e-9),
                           'sign': 'positive' if gap and gap > 0 else 'negative'},
            'original_results_dev_val_pooled': old['pooled_dev_val'], 'original_development': old['development'],
            'original_validation': old['validation'],
            'a2_fresh_events_aggregate_previously_authorised': a2.get(name),
            'mirror_cell_same_observations': {'side': mir_side, 'band': [round(1 - hi, 4), round(1 - lo, 4)], 'estimate': mirror,
                                              'gap': None if mirror['freq'] is None else mirror['freq'] - mirror['mean_q']},
            'economic_direction': ('BUY the named contract' if gap and gap > 0 else 'BUY the mirror contract'),
            'direction_established': bool(gap is not None and abs(gap - cell['diff_est']) < 1e-9),
            'original_economic_rule_frozen': False,
            'original_costs_and_execution': {'half_spread_base': costs['base_half_spread'], 'fee': costs['fee'],
                                             'fee_rate_by_category': costs['fee_rate_by_category'],
                                             'multipliers': costs['fee_multiplier_grid'],
                                             'execution': 'none: trade-derived price grid (L2 sensitivity); no quote, depth or latency existed'},
            'classification': ('predictive calibration lead; the only previously frozen economic rule is EM1. The acquisition rule in this '
                               'campaign is NEW and EXPLORATORY: ceiling = frozen cell frequency - k*se - fee.')}
    return {'kind': 'historical_lead_reconstruction', 'training_cutoff': CUTOFF_UTC, 'embargo_days': EMBARGO_DAYS,
            'a2_note': 'A2 numbers are the previously authorised aggregates from reports/v3/hypothesis_results.json; no A2 outcome file was opened.',
            'leads': rows}


def wilson_lower(freq: float, n_eff: float, z: float) -> float:
    """Wilson score lower bound with the Kish effective number of events. Nonzero width even at 64 wins out of 64."""
    if n_eff <= 0:
        return 0.0
    den = 1 + z * z / n_eff
    centre = freq + z * z / (2 * n_eff)
    half = z * np.sqrt(freq * (1 - freq) / n_eff + z * z / (4 * n_eff * n_eff))
    return float((centre - half) / den)


def cal_parameters(recon: dict) -> dict:
    out = {}
    for sid, name in CELL_MAP.items():
        r = recon['leads'][name]
        e = r['training_pool_estimate']
        usable = e['diff_n_clusters'] >= MIN_CLUSTERS_FOR_RULE and e['freq'] is not None and e['diff_se'] is not None
        n_eff = e.get('n_eff_events') or e['diff_n_clusters']
        wl = wilson_lower(e['freq'], n_eff, CAL_K)
        # The margin must not be narrower than the Wilson interval: 64 wins out of 64 does not make the true rate 100 percent.
        se_frozen = max(float(e['diff_se']), (e['freq'] - wl) / CAL_K)
        out[sid] = {'lead_id': name, 'horizon': r['horizon'], 'side': r['named_side'], 'lo': r['probability_bin']['lo'],
                    'hi': r['probability_bin']['hi'], 'frequency': e['freq'], 'se': se_frozen, 'se_cluster_bootstrap': e['diff_se'], 'wilson_lower_z': wl,
                    'n_eff_events': n_eff, 'k': CAL_K,
                    'n_clusters': e['diff_n_clusters'], 'mean_price': e['mean_q'], 'usable': bool(usable),
                    'frozen_from': f'training pool known before {CUTOFF_UTC}'}
    return out


def _hessian_inverse(X, w, p, lam):
    Hn = (X.T * (w * p * (1 - p))) @ X + np.diag(lam)
    return np.linalg.inv(Hn)


def c5_state(cfg) -> dict:
    """Verify the preserved V2 betas against a refit on development, then freeze them with a delta-method sigma."""
    pre = json.loads((cfg.root / 'experiments/results/v2_calibration.json').read_text())['model_parameters']
    obs = W.load(cfg)
    dev = obs.filter((pl.col('split') == 'development') & (pl.col('horizon') == '1h'))
    w = T.event_weights(dev)
    res = {}
    for kind, cls in (('logistic', M.Logistic), ('hierarchical', M.Hierarchical)):
        model = cls().fit(dev, w)
        kept = np.array(pre[f'1h|{kind}'], float)
        refit = np.array(model.beta, float)
        match = bool(kept.shape == refit.shape and np.max(np.abs(kept - refit)) < 1e-6)
        beta = kept if match else refit
        if kind == 'logistic':
            x = logit(dev['p'].to_numpy())
            X = np.column_stack([np.ones_like(x), x])
            lam = np.array([model.lam, model.lam])
            cats = []
        else:
            X = model._design(dev)
            K = len(model.cats)
            lam = np.array([1.0, 1.0] + [model.lam_c] * (2 * K))
            cats = list(model.cats)
        p = sigmoid(X @ beta)
        sigma = _hessian_inverse(X, w, p, lam)
        res[kind] = {'beta': beta.tolist(), 'cats': cats, 'sigma': sigma.tolist(), 'sigma_sha256': canonical_hash(sigma.tolist()),
                     'preserved_beta_matches_refit': match, 'max_abs_beta_difference': float(np.max(np.abs(kept - refit))) if kept.shape == refit.shape else None,
                     'verified_reuse': match,
                     'training': {'split': 'development', 'window': '2026-01-01 to 2026-06-30 (scheduled end)', 'horizon': '1h',
                                  'n_rows': int(dev.height), 'weights': 'event weights 1/(markets of the event at the horizon)',
                                  'original_source': 'experiments/results/v2_calibration.json model_parameters'},
                     'lam_c': getattr(model, 'lam_c', None),
                     'description': ('ORIGINAL V2 parameters reused after a bit-level refit check' if match else
                                     'REPRODUCED architecture; NOT the original object (preserved parameters did not match a refit)')}
    return res


def git_head(root) -> str:
    try:
        return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return 'unknown'


def build(cfg=None) -> dict:
    cfg = cfg or Config()
    pool = training_pool(cfg)
    recon = reconstruct_leads(cfg, pool)
    pdir = processed_dir(cfg)
    frozen = {
        'schema': 'multi-strategy-frozen-v1',
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'created_from_revision': git_head(cfg.root),
        'training': {'pool': 'V2 development+validation observations, closed_ts + 2 days before 2026-10-01 (closure as the availability proxy, as in the frozen EM1 model)',
                     'cutoff_utc': CUTOFF_UTC, 'embargo_days': EMBARGO_DAYS,
                     'rows_by_horizon': {h: int(n) for h, n in pool.group_by('horizon').len().iter_rows()},
                     'source_sha256': {n: sha256_file(pdir / n) for n in ('observations.parquet', 'outcomes_research.parquet',
                                                                          'markets.parquet', 'outcome_availability.parquet')},
                     'untouched': ['V2 sealed final period (2026-10-01 to 2026-11-15)', 'dataset A2 outcome files',
                                   'the Vike 2026-11-16 archive outcomes']},
        'cells': cal_parameters(recon), 'c5': c5_state(cfg),
        'em1': {'manifest': 'experiments/manifests/frozen_v3_candidates.json', 'manifest_sha256_registered':
                'bfc51fbdc1ff072735aa168b8d4ab63e39c17d02ff9e2217dc2dd7382be9f8fc', 'k': 1.0, 'unchanged': True},
        'controls': {'B1-FAV-BENCH': {'regions': [[0.85, 0.95], [0.95, 1.0]], 'horizon': '72h', 'max_price': 0.99},
                     'B0': 'market-implied probability, predictive control only (never trades)',
                     'B2': 'no-trade cash benchmark, return exactly 0 on initial capital'}}
    return {'frozen': frozen, 'reconstruction': recon}
