"""How much of a market's life each candidate can evaluate, on the same markets and denominator as CONTINUOUS-2, and how fast."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import resource
import time

import numpy as np
import polars as pl

from ..config import Config
from ..em2.common import clean, jdump
from . import OUT, ROOT, STATE
from . import data as H
from . import model as M
from .walkforward import support_cells

DAY = 86_400
MODELLED = tuple(c for c in M.CATEGORIES if c != 'other')


def previous():
    spec = importlib.util.spec_from_file_location('continuous2_analysis', ROOT / 'scripts/continuous2_analysis.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.CAMPAIGN = ROOT                      # the research folder's own copy of the same development files
    return module


def time_shares(rows: list, cells: dict) -> dict:
    """Share of live time (from listing to close or scheduled end) at which a candidate may evaluate: at least one day old,
    1 to 720 hours before the scheduled end, in a supported cell."""
    alive = 0.0
    any_cell = dict.fromkeys(H.BINS, 0.0)
    supported = dict.fromkeys(H.BINS, 0.0)
    for m in rows:
        start, end = m['start_ts'], m['end_ts']
        stop = end if m['closed_ts'] is None else min(end, m['closed_ts'])
        alive += max(0, stop - start)
        for i, name in enumerate(H.BINS):
            a = max(start + DAY, end - H.BIN_EDGES_H[i + 1] * 3600)
            b = min(stop, end - H.BIN_EDGES_H[i] * 3600)
            got = max(0.0, b - a)
            any_cell[name] += got
            if name in cells.get(m['category'], ()):
                supported[name] += got
    return {'markets': len(rows), 'live_market_days': alive / DAY,
            'share_1h_to_30d': sum(any_cell.values()) / alive if alive else None,
            'share_supported': sum(supported.values()) / alive if alive else None,
            'supported_share_by_bin': {b: supported[b] / alive if alive else None for b in H.BINS}}


def benchmark(seed: int = 0, batch: int = 20_000, singles: int = 300) -> dict:
    """Throughput of one prediction on synthetic observations, with arbitrary coefficients (the cost does not depend on them)."""
    rng = np.random.default_rng(seed)
    frame = pl.DataFrame({'p': rng.uniform(0.02, 0.98, batch), 'u': np.exp(rng.uniform(0, np.log(720), batch)),
                          'category': rng.choice(MODELLED, batch).tolist()})
    frame = frame.with_columns([pl.Series(n, rng.normal(size=batch) * 0.01) for n in H.FEATURE_NAMES])
    cells, out = support_cells(), {}
    for name in M.CANDIDATES:
        m = M.Horizon(name)
        m._scaler(frame)
        k = m.design(frame.head(5))[0].shape[1]
        m.beta, m.sigma = rng.normal(size=k) * 0.01, np.eye(k) * 1e-4
        started = time.perf_counter()
        first = m.predict(frame, cells)
        seconds = time.perf_counter() - started
        again = m.predict(frame, cells)
        same = hashlib.sha256(first[0].tobytes()).hexdigest() == hashlib.sha256(again[0].tobytes()).hexdigest()
        started = time.perf_counter()
        for i in range(singles):
            m.predict(frame[i:i + 1], cells)
        out[name] = {'terms': k, 'batch_rows_per_second': batch / seconds, 'single_prediction_ms':
                     (time.perf_counter() - started) / singles * 1000, 'deterministic': same}
    out['peak_memory_mb'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6
    out['note'] = 'feature computation from price history is not included for CT-D'
    return out


def run(cfg: Config) -> dict:
    c2 = previous()
    markets = c2.markets()
    cells = support_cells()
    rows = markets.to_dicts()
    modelled = [r for r in rows if r['category'] in MODELLED]
    before = c2.model_coverage(modelled, 'EM1', tuple(c2.HORIZONS))
    obs = pl.read_parquet(STATE / 'observations.parquet')
    in_range = {b: float(obs.filter(pl.col('horizon') == b)['p'].is_between(0.02, 0.98).mean()) for b in H.BINS}
    history = float(obs['mom_7d'].is_finite().mean())
    fresh = json.loads((ROOT / 'reports/continuous_2/freshness_results.json').read_text())['overall']['tokens_within_60s']
    new = time_shares(modelled, cells)
    eco = json.loads((ROOT / 'reports/continuous_2/applicability.json').read_text())
    out = {'id': 'CONTINUOUS-3 applicability', 'denominator': 'live market time of the same development markets as CONTINUOUS-2',
           'markets_all_non_sport': len(rows), 'frozen_models_share': before['share_of_live_time_in_a_window'],
           'continuous_2_reported': eco['coverage']['EM1 or EM2-MF-0']['all non-sport modelled']['share_of_live_time_in_a_window'],
           'continuous': new, 'continuous_all_non_sport': time_shares(rows, cells),
           'by_category': {c: time_shares([r for r in modelled if r['category'] == c], cells) for c in MODELLED},
           'supported_cells': cells,
           'share_of_drawn_instants_with_price_0.02_to_0.98': in_range,
           'share_of_drawn_instants_with_seven_day_history': history,
           'candidates': {'CT-A': 'price, scheduled end, listing age', 'CT-B': 'the same',
                          'CT-C': 'the same plus category', 'CT-D': 'the same plus seven days of hourly trade prices, which the '
                          'scanner does not receive'},
           'with_provider_quotes': {'books_with_quote_within_60s': fresh, 'before': before['share_of_live_time_in_a_window'] * fresh,
                                    'after': new['share_supported'] * fresh,
                                    'assumption': 'the two shares are independent; they come from different samples'},
           'benchmark': benchmark()}
    jdump(OUT / 'applicability.json', clean(out))
    return {k: out[k] for k in ('markets_all_non_sport', 'frozen_models_share', 'continuous_2_reported', 'with_provider_quotes')} | {
        'continuous': new['share_supported'], 'any': new['share_1h_to_30d'], 'benchmark': out['benchmark']}
