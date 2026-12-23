"""One instant: predictions of every model, and the acquisitions each would make. No outcome is read anywhere here.

The acquisition rule is the campaign's, unchanged (vike_research.economics.signals, actual books for both sides). B0 goes through
the same rule with p_hat = market price and no model error. FAV-90-99 is a registered benchmark, not a model.
"""
from __future__ import annotations

import hashlib
import math

import numpy as np
import polars as pl

from ..em1_paper.engine import RATES
from ..em2 import features as F
from ..vike_research import economics, models, replay
from . import ACCOUNTS, BAND, PREDICTIVE

NAN = float('nan')
CAMPAIGN_MODELS = ('EM1', 'EM2-MF-0', 'W1', 'C1')     # taken from the campaign journal: exactly what it computed
REFITTABLE = ('EM1', 'EM2-MF-0', 'C1')                # pure functions of the price: recomputed to check, and for the mismatch test
HISTORY_MODELS = ('CT-D', 'CT-E')
AGE_S, U_RANGE = 86_400, (1.0, 720.0)


class Inconsistent(RuntimeError):
    """A recomputed campaign prediction differs from the campaign journal."""


def _floats(values) -> np.ndarray:
    return np.array([NAN if v is None else float(v) for v in values], float)


def frame_for(quotes: pl.DataFrame, journal_rows: list, features: pl.DataFrame | None, listed_before: set, titles: dict) -> pl.DataFrame:
    """The rebuilt quotes, the campaign's predictions, the time to the scheduled end, the age evidence, the family and the
    history features of one instant, one row per market."""
    theirs = {r['cid']: r for r in journal_rows}
    frame = quotes
    for m in CAMPAIGN_MODELS:
        for kind in ('p', 'se'):
            name = f'{kind}:{m}'
            frame = frame.with_columns(pl.Series(name, _floats(theirs[c].get(name) for c in frame['cid'])))
    if features is not None:
        frame = frame.join(features, on='cid', how='left', maintain_order='left')
    else:
        frame = frame.with_columns([pl.lit(None, pl.Float64).alias('p_trade'), pl.lit(None, pl.Float64).alias('trade_age_s'),
                                    pl.lit(None, pl.Float64).alias('first_trade_age_s')]
                                   + [pl.lit(NAN).alias(n) for n in F.PRICE_ANTI + F.PRICE_SYM + F.CROSS_ANTI])
    u = [(e - t) / 3600 for e, t in zip(frame['end_ts'], frame['t'])]
    age = [c in listed_before or (a is not None and a >= AGE_S) for c, a in zip(frame['cid'], frame['first_trade_age_s'])]
    family = []
    for r in frame.iter_rows(named=True):
        if r['study'] == 'weather':
            family.append(f"wx:{r['city']}")
        else:
            title = titles.get(r['cid'])
            family.append(_family(title) if title else r['event_id'])
    return frame.with_columns(pl.Series('u', u, dtype=pl.Float64), pl.Series('age_verified', age, dtype=pl.Boolean),
                              pl.Series('family', family, dtype=pl.Utf8))


def _family(title: str) -> str:
    from ..horizon.data import family_of
    return family_of(title)


def check_campaign_predictions(frame: pl.DataFrame) -> None:
    again = models.add_fixed(frame.drop([c for c in frame.columns if c.split(':')[-1] in REFITTABLE and ':' in c]))
    for m in REFITTABLE:
        for kind in ('p', 'se'):
            a, b = frame[f'{kind}:{m}'].to_numpy(), again[f'{kind}:{m}'].cast(pl.Float64).fill_null(NAN).to_numpy()
            if (np.isfinite(a) != np.isfinite(b)).any() or (np.abs(np.nan_to_num(a - b)) > 1e-9).any():
                raise Inconsistent(f'{kind}:{m} recomputed here differs from the campaign journal')


def add_models(frame: pl.DataFrame, loaded, history: bool, price_column: str = 'p', prefix: str = '') -> pl.DataFrame:
    """S0 and CT-A..E on rows with a price, inside 1 to 720 hours, with the market's age of 24 h verified. CT-D and CT-E only
    when the trade history was obtained. `price_column` is 'p' (midpoint, primary) or 'p_trade' (mismatch test)."""
    price = frame[price_column].cast(pl.Float64).fill_null(NAN).to_numpy()
    u = frame['u'].to_numpy()
    ok = np.isfinite(price) & (u >= U_RANGE[0]) & (u <= U_RANGE[1]) & frame['age_verified'].to_numpy()
    part = frame.filter(pl.Series(ok)).with_columns(pl.col(price_column).alias('p'))
    predicted = loaded.predict(part)
    columns = []
    for name in ('S0', 'CT-A', 'CT-B', 'CT-C', 'CT-D', 'CT-E'):
        p, se = np.full(frame.height, NAN), np.full(frame.height, NAN)
        if name in predicted and (history or name not in HISTORY_MODELS):
            p[ok], se[ok] = predicted[name]
        columns += [pl.Series(f'{prefix}p:{name}', p), pl.Series(f'{prefix}se:{name}', se)]
    return frame.with_columns(columns)


def add_baseline(frame: pl.DataFrame) -> pl.DataFrame:
    p = frame['p'].cast(pl.Float64).fill_null(NAN).to_numpy()
    return frame.with_columns(pl.Series('p:B0', p), pl.Series('se:B0', np.where(np.isfinite(p), 0.0, NAN)))


def add_trade_inputs(frame: pl.DataFrame, loaded, history: bool) -> pl.DataFrame:
    """Shadow predictions with the last trade price in place of the midpoint. They make no signal."""
    frame = add_models(frame, loaded, history, price_column='p_trade', prefix='trade:')
    price = frame['p_trade'].cast(pl.Float64).fill_null(NAN).to_numpy()
    shadow = frame.drop([c for c in frame.columns if ':' in c]).with_columns(pl.Series('p', price).fill_nan(None))
    again = models.add_fixed(shadow)
    return frame.with_columns([again[f'{k}:{m}'].alias(f'trade:{k}:{m}') for m in REFITTABLE for k in ('p', 'se')])


def matched(frame: pl.DataFrame) -> set:
    """Markets where every model that has an account of that study predicts with an error estimate."""
    out = set()
    for study, names in ACCOUNTS.items():
        need = [n for n in names if n not in ('B0', 'FAV-90-99', 'EM1-SPREAD1')]
        for r in frame.filter((pl.col('study') == study) & models.scored(frame)).iter_rows(named=True):
            if all(r.get(f'p:{n}') is not None and r.get(f'se:{n}') is not None
                   and math.isfinite(r[f'p:{n}']) and math.isfinite(r[f'se:{n}']) for n in need):
                out.add(r['cid'])
    return out


def favourite_signals(rows: list) -> list[dict]:
    """Buy the favoured side of every market whose decision consensus is inside the band, at no more than the decision ask."""
    out = []
    for r in rows:
        p = r['p']
        consensus = max(p, 1 - p)
        if not BAND[0] - 1e-12 <= consensus <= BAND[1] + 1e-12:
            continue
        side = 'A' if p >= 0.5 else 'B'
        ask = r['ask'] if side == 'A' else r.get('b_ask')
        if ask is None or not 0 < ask < 1:
            continue
        price, size = (r.get('x_ask'), r.get('x_ask_size')) if side == 'A' else (r.get('x_b_ask'), r.get('x_b_ask_size'))
        status = ('no_execution_quote' if price is None else 'price_above_ceiling' if price > ask + 1e-12 else
                  'size_below_minimum' if size < economics.MIN_SHARES else 'fillable')
        bid = r['bid'] if side == 'A' else r.get('b_bid')
        out.append({'side': side, 'ceiling': ask, 'edge': 0.0, 'decision_ask': ask, 'decision_spread': None if bid is None else ask - bid,
                    'cid': r['cid'], 'event_id': r['event_id'], 't': r['t'], 'category': r['category'], 'rate': RATES[r['category']],
                    'price': price, 'size': size, 'status': status})
    return sorted(out, key=lambda s: hashlib.sha256(s['cid'].encode()).hexdigest())


def signals(frame: pl.DataFrame) -> dict:
    """'study|model' -> signals with what is needed to size, audit and segment them."""
    frame = frame.fill_nan(None)
    scored = frame.filter(models.scored(frame))
    info = {r['cid']: r for r in scored.iter_rows(named=True)}
    out = {}
    for study, names in ACCOUNTS.items():
        part = scored.filter(pl.col('study') == study)
        for model in names:
            if not part.height:
                found = []
            elif model == 'FAV-90-99':
                found = favourite_signals(part.to_dicts())
            else:
                base = 'EM1' if model == 'EM1-SPREAD1' else model
                found = economics.signals(part, base, actual_books=True)
                if model == 'EM1-SPREAD1':
                    found = [s for s in found if s['decision_spread'] is not None and s['decision_spread'] <= replay.SPREAD1_MAX + 1e-9]
            rows = []
            for s in found:
                r = info[s['cid']]
                a = s['side'] == 'A'
                base = None if model == 'FAV-90-99' else ('EM1' if model == 'EM1-SPREAD1' else model)
                p_model = None if base is None else (r[f'p:{base}'] if a else 1 - r[f'p:{base}'])
                rows.append(s | {'token': r['token_a' if a else 'token_b'], 'p_model_side': p_model,
                                 'se': None if base is None else r[f'se:{base}'], 'p_mid_side': r['p'] if a else 1 - r['p'],
                                 'consensus': max(r['p'], 1 - r['p']), 'u': r['u'], 'family': r['family'], 'city': r.get('city')})
            out[f'{study}|{model}'] = rows
    return out


def funnel(frame: pl.DataFrame, found: dict) -> dict:
    """Per study and model: markets listed with a quote, scored, predicted, accepted, and why an acceptance could not be filled."""
    frame = frame.fill_nan(None)
    out = {}
    for study, names in ACCOUNTS.items():
        part = frame.filter(pl.col('study') == study)
        scored = part.filter(models.scored(part)) if part.height else part
        for model in names:
            base = {'EM1-SPREAD1': 'EM1', 'FAV-90-99': None}.get(model, model)
            sigs = found.get(f'{study}|{model}', [])
            out[f'{study}|{model}'] = {
                'markets': part.height, 'scored': scored.height,
                'predicted': None if base is None or not scored.height else int(scored[f'p:{base}'].count()),
                'accepted': len(sigs), 'status': {k: sum(s['status'] == k for s in sigs) for k in sorted({s['status'] for s in sigs})}}
    return out


ROW_FIELDS = ('cid', 'study', 'event_id', 'family', 'category', 'horizon', 't', 'end_ts', 'u', 'token_a', 'token_b', 'city', 'p',
              'bid', 'ask', 'b_bid', 'b_ask', 'x_ts', 'x_bid', 'x_ask', 'x_bid_size', 'x_ask_size', 'x_b_ask', 'x_b_ask_size',
              'depth5_shares', 'p_trade', 'trade_age_s', 'age_verified')


def decision_rows(frame: pl.DataFrame, in_matched: set) -> list:
    names = [c for c in frame.columns if ':' in c and c != 'p:B0n' and not c.endswith(':B0')]
    out = []
    for r, ok in zip(frame.iter_rows(named=True), models.scored(frame).to_list()):
        row = {k: r.get(k) for k in ROW_FIELDS + tuple(names)}
        out.append({k: (None if isinstance(v, float) and not math.isfinite(v) else v) for k, v in row.items()}
                   | {'scored': bool(ok), 'matched': r['cid'] in in_matched})
    return out


__all__ = ['frame_for', 'add_models', 'add_baseline', 'add_trade_inputs', 'check_campaign_predictions', 'signals', 'funnel',
           'matched', 'decision_rows', 'PREDICTIVE']
