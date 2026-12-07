"""Tier B (order book) cannot be trained: only one recorded day exists and a model may not learn from markets that resolve
after its decisions. Two registered probes stand in for it, on the consumed 2026-11-16 quotes.

P_micro  parameter-free: is the microprice a better forecast of the outcome than the midpoint?
P_move   outcome-free: does the top-of-book imbalance predict the midpoint ten minutes later, and is the predicted move big
         enough to pay for crossing the spread?
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..multi_strategy import expansion, settlement as S
from . import evaluate as E
from . import registration
from . import replay as R
from .common import EXP2, STATE, clean, jdump, registry

HORIZON_S = 600


def microprice(bid, ask, bid_size, ask_size):
    return (ask * bid_size + bid * ask_size) / (bid_size + ask_size)


def p_micro() -> dict:
    manifest, markets = R.universe()
    table = expansion.load_table(manifest)
    tokens = {m['id']: m['tokens'] for m in markets}
    _, frame = R.predictive_on_day(markets, S.ProofCache(EXP2 / 'proof_cache.jsonl'), tokens)
    from ..em1_paper.engine import HORIZONS
    end = {m['id']: m['end'] for m in markets}
    micro = []
    for cid, horizon in zip(frame['cid'], frame['horizon']):
        due = end[cid] - HORIZONS[horizon]
        token = tokens[cid][0]
        i = table.state_index(token, int(due * 1000))
        r = table.rows[token]
        micro.append(float('nan') if i is None or not table._valid(r, i) else microprice(r['bid'][i], r['ask'][i], r['bid_size'][i], r['ask_size'][i]))
    frame = frame.with_columns(pl.Series('p:MICROPRICE', micro, dtype=pl.Float64))
    return {'all_books': E.paired(frame, 'MICROPRICE'), 'tight_books_spread_at_most_2c': E.paired(frame.filter(pl.col('spread') <= 0.02 + 1e-9), 'MICROPRICE'),
            'warning': 'verified-outcome subset only, not a random sample'}


def p_move() -> dict:
    _, markets = R.universe()
    grids = R.build_grids(markets)
    family = pl.DataFrame({'token_id': [m['tokens'][0] for m in markets], 'family': [m['event_id'] for m in markets]})
    g = grids.filter(pl.col('ask') - pl.col('bid') <= R.MAX_SPREAD + 1e-9).with_columns(
        ((pl.col('bid') + pl.col('ask')) / 2).alias('mid'), ((pl.col('ask') - pl.col('bid')) / 2).alias('half'),
        ((pl.col('bid_size') - pl.col('ask_size')) / (pl.col('bid_size') + pl.col('ask_size'))).alias('imbalance'),
        (microprice(pl.col('bid'), pl.col('ask'), pl.col('bid_size'), pl.col('ask_size'))).alias('micro'))
    later = g.select('token_id', (pl.col('tau') - HORIZON_S).alias('tau'), pl.col('mid').alias('mid_later'))
    d = g.filter(pl.col('tau') % HORIZON_S == 0).join(later, on=['token_id', 'tau'], how='inner').join(family, on='token_id', how='inner')
    d = d.sort(['family', 'token_id', 'tau']).with_columns((pl.col('mid_later') - pl.col('mid')).alias('move'), (pl.col('micro') - pl.col('mid')).alias('micro_gap'))
    y, half, fam = d['move'].to_numpy(), d['half'].to_numpy(), d['family'].to_numpy()
    _, idx = np.unique(fam, return_inverse=True)
    n = idx.max() + 1
    rng = np.random.default_rng(E.SEED)
    draws = rng.integers(0, n, size=(E.B, n))
    out = {'samples': d.height, 'markets': d['token_id'].n_unique(), 'families': int(n), 'horizon_seconds': HORIZON_S,
           'median_half_spread': float(np.median(half)), 'share_of_samples_with_no_move': float(np.mean(np.abs(y) < 1e-12)),
           'mean_absolute_move': float(np.mean(np.abs(y)))}
    for name in ('imbalance', 'micro_gap'):
        x = d[name].to_numpy()
        sxy, sxx = np.bincount(idx, x * y, n), np.bincount(idx, x * x, n)
        slope = sxy.sum() / sxx.sum()
        boot = sxy[draws].sum(axis=1) / sxx[draws].sum(axis=1)
        pred = slope * x
        out[name] = {'slope': float(slope), 'lo': float(np.quantile(boot, 0.025)), 'hi': float(np.quantile(boot, 0.975)),
                     'r_squared_in_sample': float(1 - np.sum((y - pred) ** 2) / np.sum(y ** 2)),
                     'mean_absolute_predicted_move': float(np.mean(np.abs(pred))),
                     'share_where_predicted_move_exceeds_half_spread': float(np.mean(np.abs(pred) > half))}
    strong = np.abs(d['imbalance'].to_numpy()) >= 0.8
    sign = np.sign(d['imbalance'].to_numpy())
    out['strong_imbalance_0.8'] = {'samples': int(strong.sum()), 'mean_move_in_imbalance_direction': float(np.mean((sign * y)[strong])) if strong.any() else None,
                                   'mean_half_spread': float(half[strong].mean()) if strong.any() else None}
    return out


def run() -> dict:
    doc = registration.verify()
    out = {'registration_sha256': registration.body_hash(doc), 'label': 'Exploratory probes on one consumed day. No model was trained.',
           'P_micro': p_micro(), 'P_move': p_move()}
    jdump(STATE / 'probes.json', clean(out))
    registry({'stage': 'probes', 'P_micro': out['P_micro']['all_books'].get('log_loss'), 'P_move_imbalance': out['P_move']['imbalance']})
    return out
