"""L2 development economics and robustness. Trade-derived prices plus an ASSUMED half-spread: no order book, so nothing here
can support an execution claim. The acquisition rule is EM1's, unchanged. One position per accepted market and horizon."""
from __future__ import annotations

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..calibration.stats import ratio_summary
from ..config import Config
from ..em1_paper.engine import RATES
from . import evaluate as E
from . import registration
from .common import OUT, STATE, clean, jdump, registry
from .data import DOMAINS, SeriesStore

LATENCY, MAX_WAIT = 600, 300
VALID = (0.02, 0.98)                     # amendment EM2-MF-1-A1
K = 1.0
# V3-A2 measured live half-spreads by price band (config/preregistration_v3.yaml). Added to the stress tests AFTER the base
# L2 results were seen; it only makes costs worse.
MEASURED_BANDS = ((0.0, 0.1, 0.0115), (0.1, 0.25, 0.045), (0.25, 0.4, 0.225), (0.4, 0.5, 0.25), (0.5, 0.6, 0.25),
                  (0.6, 0.75, 0.225), (0.75, 0.9, 0.045), (0.9, 1.0, 0.0115))
SCENARIOS = {'base': (0.01, 1.0), 'half_spread_0.005': (0.005, 1.0), 'half_spread_0.02': (0.02, 1.0), 'double_fees': (0.01, 2.0),
             'measured_v3_spread_bands': (MEASURED_BANDS, 1.0)}


def spread_for(price: np.ndarray, half_spread) -> np.ndarray:
    if not isinstance(half_spread, tuple):
        return np.full(len(price), float(half_spread))
    edges = np.array([lo for lo, _, _ in half_spread] + [1.0])
    values = np.array([h for _, _, h in half_spread])
    return values[np.clip(np.searchsorted(edges, np.nan_to_num(price, nan=0.5), side='right') - 1, 0, len(values) - 1)]
L2_MODELS = ('EM2-MF-0', 'EM2-MF-A', 'EM2-MF-AX', 'EM1-WF', 'FAVOURITE')


def ceiling(p_side, se, rate, fee_mult=1.0, k=K):
    """Largest a with p_side - k*se - a - fee(a) >= 0 (closed form of entry_models.pricing.price_ceiling). NaN: none."""
    v = np.asarray(p_side, float) - k * np.asarray(se, float)
    r = np.asarray(rate, float) * fee_mult
    with np.errstate(invalid='ignore', divide='ignore'):
        a = np.where(r > 0, ((1 + r) - np.sqrt(np.maximum((1 + r) ** 2 - 4 * r * v, 0))) / (2 * r), v)
    return np.where(v > 0, np.minimum(a, 1.0), np.nan)


def entry_prices(cfg: Config, pred: pl.DataFrame) -> np.ndarray:
    """First grid price at or after decision + latency, at most MAX_WAIT later and before the market closed."""
    out = np.full(pred.height, np.nan)
    stores = {d: SeriesStore(cfg, d) for d in pred['dataset'].unique().to_list()}
    for i, (cid, ds, t, closed) in enumerate(zip(pred['cid'], pred['dataset'], pred['t'], pred['closed_ts'])):
        series = stores[ds].get(cid)
        for kind in ('m', 'h', 'd'):
            s = series.get(kind)
            if s is None:
                continue
            j = int(np.searchsorted(s[0], t + LATENCY, side='left'))
            if j < len(s[0]) and s[0][j] - (t + LATENCY) <= MAX_WAIT and s[0][j] < closed:
                out[i] = s[1][j]
                break
    return out


def decide(pred: pl.DataFrame, model: str, entry: np.ndarray, half_spread, fee_mult: float) -> pl.DataFrame:
    """One row per opportunity the model could evaluate, with the reason it was accepted or rejected."""
    p = pred['p'].to_numpy()
    rate = np.array([RATES[c] for c in pred['category'].to_list()])
    n = pred.height
    if model == 'FAVOURITE':
        fav_a = p >= 0.5
        price = np.where(fav_a, p, 1 - p)
        usable = (pred['horizon'].to_numpy() == '72h') & (price >= 0.85) & (price < 1.0)
        side_a, ceil, p_side = fav_a, np.full(n, 0.99), price
        ph, se = p, np.zeros(n)
    else:
        ph, se = pred[f'p:{model}'].to_numpy(), pred[f'se:{model}'].to_numpy()
        usable = np.isfinite(ph) & (p >= VALID[0]) & (p <= VALID[1])
        ca, cb = ceiling(ph, se, rate, fee_mult), ceiling(1 - ph, se, rate, fee_mult)
        ask_a, ask_b = np.minimum(p + spread_for(p, half_spread), 0.999), np.minimum(1 - p + spread_for(1 - p, half_spread), 0.999)
        ev_a, ev_b = ph - ask_a - fee_mult * rate * ask_a * (1 - ask_a), (1 - ph) - ask_b - fee_mult * rate * ask_b * (1 - ask_b)
        ok_a, ok_b = ask_a <= ca + 1e-12, ask_b <= cb + 1e-12
        side_a = np.where(ok_a != ok_b, ok_a, ev_a >= ev_b)
        ceil = np.where(side_a, ca, cb)
        p_side = np.where(side_a, ph, 1 - ph)
    price_t = np.where(side_a, p, 1 - p)
    ask_t = np.minimum(price_t + spread_for(price_t, half_spread), 0.999)
    ref_x = np.where(side_a, entry, 1 - entry)
    ask_x = np.minimum(ref_x + spread_for(ref_x, half_spread), 0.999)
    accepted_t = ask_t <= ceil + 1e-12
    fee_t = fee_mult * rate * ask_t * (1 - ask_t)
    reason = np.full(n, 'accepted', dtype=object)
    reason[accepted_t & ~(ask_x <= ceil + 1e-12)] = 'ask_above_ceiling_after_latency'
    reason[accepted_t & ~np.isfinite(entry)] = 'no_price_after_latency'
    reason[~accepted_t & (p_side - ask_t - fee_t > 0)] = 'uncertainty_margin_absorbs_edge'
    reason[~accepted_t & (p_side - ask_t - fee_t <= 0)] = 'fee_absorbs_edge'
    reason[~accepted_t & (p_side - ask_t <= 0)] = 'correction_smaller_than_half_spread'
    y = pred['y'].to_numpy()
    z = np.where(side_a, y, 1 - y)
    fee_x = fee_mult * rate * ask_x * (1 - ask_x)
    cost = ask_x + fee_x
    keep = ['cid', 'event_id', 'horizon', 'domain', 'period', 't', 'closed_ts', 'E']
    return pred.select(keep).with_columns(
        pl.Series('reason', reason.tolist(), dtype=pl.Utf8), pl.Series('usable', usable), pl.Series('z', z), pl.Series('ask', ask_x),
        pl.Series('gross', z - ref_x), pl.Series('spread_cost', ask_x - ref_x), pl.Series('fee_cost', fee_x), pl.Series('cost', cost),
        pl.Series('net', z - cost)).filter(pl.col('usable'))


def summary(positions: pl.DataFrame, *, detail: bool = True) -> dict:
    if not positions.height:
        return {'acquisitions': 0}
    net, cost, ev = positions['net'].to_numpy(), positions['cost'].to_numpy(), positions['event_id'].to_numpy()
    w = positions.select((1.0 / pl.len().over(['horizon', 'event_id'])).alias('w'))['w'].to_numpy()
    r = ratio_summary(net / cost, w, ev, E.B, E.SEED)
    by_event = positions.group_by('event_id').agg(pl.col('net').sum()).sort(['net', 'event_id'], descending=[True, False])
    top = by_event['event_id'].head(5).to_list()
    rest = positions.filter(~pl.col('event_id').is_in(top))
    order = np.argsort(positions['closed_ts'].to_numpy(), kind='stable')
    path = np.cumsum(net[order])
    hold = (positions['closed_ts'].to_numpy() - positions['t'].to_numpy()) / 86400
    out = {'acquisitions': positions.height, 'independent_events': int(len(np.unique(ev))), 'win_rate': float(positions['z'].mean()),
           'breakeven_win_rate': float(cost.mean()), 'capital_deployed_per_unit_share': float(cost.sum()),
           'gross_pnl': float(positions['gross'].sum()), 'spread_cost': float(positions['spread_cost'].sum()),
           'fees': float(positions['fee_cost'].sum()), 'net_pnl': float(net.sum()), 'net_per_dollar': float(net.sum() / cost.sum()),
           'net_per_dollar_event_weighted': {'estimate': r['est'], 'lo': r['lo'], 'hi': r['hi'], 'p': r['p']}}
    if detail:
        total = float(net.sum())
        out.update(
            top5_event_pnl=float(by_event['net'].head(5).sum()), top5_share_of_profit=(float(by_event['net'].head(5).sum()) / total if total > 0 else None),
            without_top5_events={'net_pnl': float(rest['net'].sum()), 'net_per_dollar': float(rest['net'].sum() / rest['cost'].sum()) if rest.height else None},
            max_drawdown_unit_shares=float(np.max(np.maximum.accumulate(np.concatenate([[0.0], path])) - np.concatenate([[0.0], path]))),
            holding_days={q: float(np.quantile(hold, float(q))) for q in ('0.1', '0.5', '0.9')})
    return out


FAVOURITE_BANDS = ((0.55, 0.75), (0.75, 0.90), (0.90, 0.95), (0.95, 0.98), (0.98, 1.0))


def favourites(pred: pl.DataFrame, entry: np.ndarray, half_spread: float = 0.01) -> list:
    """No model: buy the favoured outcome of every market and horizon that has a price after the latency. Does a higher
    chance of winning mean a better return for the risk taken? Descriptive."""
    p = pred['p'].to_numpy()
    price = np.where(p >= 0.5, p, 1 - p)
    ref = np.where(p >= 0.5, entry, 1 - entry)
    ask = np.minimum(ref + half_spread, 0.999)
    rate = np.array([RATES[c] for c in pred['category'].to_list()])
    cost = ask + rate * ask * (1 - ask)
    y = pred['y'].to_numpy()
    z = np.where(p >= 0.5, y, 1 - y)
    out = []
    for lo, hi in FAVOURITE_BANDS:
        keep = T.region_mask(price, lo, hi) & np.isfinite(entry)
        s = pred.filter(pl.Series(keep)).select('event_id', 'horizon')
        if not s.height:
            out.append({'band': [lo, hi], 'positions': 0})
            continue
        ret = (z[keep] - cost[keep]) / cost[keep]
        w = T.event_weights(s)
        r = ratio_summary(ret, w, s['event_id'].to_numpy(), E.B, E.SEED)
        sd = float(np.sqrt(np.sum(w * (ret - r['est']) ** 2) / w.sum()))
        out.append({'band': [lo, hi], 'positions': int(keep.sum()), 'events': s['event_id'].n_unique(), 'win_rate': float(z[keep].mean()),
                    'breakeven_win_rate': float(cost[keep].mean()), 'net_per_dollar_event_weighted': r['est'], 'lo': r['lo'], 'hi': r['hi'],
                    'return_standard_deviation': sd, 'return_per_unit_of_risk': r['est'] / sd if sd > 0 else None})
    return out


def robustness(pred: pl.DataFrame) -> dict:
    """Predictive robustness of EM2-MF-AX against the market."""
    m = 'EM2-MF-AX'
    first = int(pred['block_start'].min())
    out = {'post_hoc_diagnostics': {
        'note': 'chosen after seeing the registered result; the registered number stays primary',
        'without_first_walk_forward_block': E.paired(pred.filter(pl.col('block_start') != first), m, blocks=True),
        'first_block_only': E.paired(pred.filter(pl.col('block_start') == first), m)}}
    out['leave_one_domain_out'] = {d: E.paired(pred.filter(pl.col('domain') != d), m)['log_loss'] for d in DOMAINS}
    out['feature_availability'] = {
        'full_24h_window': E.paired(pred.filter(pl.col('no_24h_window') == 0), m),
        'no_24h_window': E.paired(pred.filter(pl.col('no_24h_window') == 1), m)}
    out['freshness_and_activity'] = {
        'price_observed_within_5_min': E.paired(pred.filter(pl.col('age_s') <= 300), m),
        'price_older_than_5_min': E.paired(pred.filter(pl.col('age_s') > 300), m),
        'price_unchanged_for_24h': E.paired(pred.filter(pl.col('stale24')), m),
        'price_moved_in_24h': E.paired(pred.filter(~pl.col('stale24')), m),
        'note': 'no quote or depth exists in this data: activity is read from the price grid only'}
    # remove the events that contribute most to the improvement
    ok = np.isfinite(pred[f'p:{m}'].to_numpy())
    s = pred.filter(pl.Series(ok))
    y, w = s['y'].to_numpy(), T.event_weights(s)
    gain = w * (E.losses(s['p'].to_numpy(), y)['log_loss'] - E.losses(s[f'p:{m}'].to_numpy(), y)['log_loss'])
    contrib = s.select('event_id').with_columns(pl.Series('gain', gain)).group_by('event_id').agg(pl.col('gain').sum()).sort('gain', descending=True)
    out['without_top_events'] = {str(k): E.paired(s.filter(~pl.col('event_id').is_in(contrib['event_id'].head(k).to_list())), m)['log_loss']
                                 for k in (5, 20)}
    return out


def run() -> dict:
    doc = registration.verify()
    cfg = Config()
    pred = pl.read_parquet(STATE / 'predictions.parquet')
    entry = entry_prices(cfg, pred)
    head = {'registration_sha256': registration.body_hash(doc), 'evidence': 'DEVELOPMENTAL. NO INDEPENDENT VALIDATION AVAILABLE.'}
    results, profile, domains = {}, {}, {}
    for model in L2_MODELS:
        results[model] = {}
        for name, (hs, fm) in SCENARIOS.items():
            d = decide(pred, model, entry, hs, fm)
            pos = d.filter(pl.col('reason') == 'accepted')
            results[model][name] = {'model_evaluations': d.height,
                                    'reasons': {r['reason']: r['len'] for r in d.group_by('reason').len().sort('reason').to_dicts()},
                                    'portfolio': summary(pos)}
            if name == 'base':
                pos.write_parquet(STATE / f'l2_positions_{model}.parquet')
                results[model]['by_period'] = {p: summary(pos.filter(pl.col('period') == p), detail=False) for p in ('P1', 'P2', 'P3')}
                results[model]['by_horizon'] = {h: summary(pos.filter(pl.col('horizon') == h), detail=False)
                                                for h in pred['horizon'].unique().sort().to_list()}
                domains[model] = {dom: {'model_evaluations': d.filter(pl.col('domain') == dom).height,
                                        'reasons': {r['reason']: r['len'] for r in d.filter(pl.col('domain') == dom).group_by('reason').len().sort('reason').to_dicts()},
                                        'portfolio': summary(pos.filter(pl.col('domain') == dom))} for dom in DOMAINS}
                profile[model] = {k: v / d.height for k, v in results[model][name]['reasons'].items()} if d.height else {}
        wide = decide(pred, model, entry, *SCENARIOS['measured_v3_spread_bands']).filter(pl.col('reason') == 'accepted')
        for dom in DOMAINS:
            domains[model][dom]['portfolio_measured_spreads'] = summary(wide.filter(pl.col('domain') == dom), detail=False)
        results[model]['B2_cash'] = {'net_pnl': 0.0}
    # identical opportunities for EM1 and EM2: rows where both can be evaluated
    both = pred.filter(pl.Series(np.isfinite(pred['p:EM1-WF'].to_numpy())))
    keep = pred['p:EM1-WF'].to_numpy()
    entry_both = entry[np.isfinite(keep)]
    common = {}
    for model in ('EM2-MF-AX', 'EM1-WF'):
        d = decide(both, model, entry_both, *SCENARIOS['base'])
        common[model] = {'model_evaluations': d.height, 'reasons': {r['reason']: r['len'] for r in d.group_by('reason').len().sort('reason').to_dicts()},
                         'portfolio': summary(d.filter(pl.col('reason') == 'accepted'), detail=False)}
    l2 = {'label': 'L2 trade-price sensitivity: assumed spread and fees, no order book, no depth. Not an execution result.',
          'unit': 'one share per accepted market and horizon, held to settlement', 'rule': 'EM1 conservative ceiling, k = 1; price in [0.02, 0.98]',
          'latency_seconds': LATENCY, 'max_wait_seconds': MAX_WAIT, 'opportunities': pred.height,
          'opportunities_with_a_price_after_latency': int(np.isfinite(entry).sum()), 'models': results,
          'common_support_EM2_vs_EM1': common, 'rejection_profile_base': profile,
          'favourites_without_a_model': {'half_spread_0.01': favourites(pred, entry), 'half_spread_0.02': favourites(pred, entry, 0.02)},
          'not_simulated': {'C5-LOGISTIC, C5-HIER, CAL': 'no walk-forward uncertainty estimate, so no conservative ceiling; they appear in the L3 replay with their frozen parameters',
                            'EM2-MF-NL': 'registered as predictive only'}}
    jdump(STATE / 'l2.json', clean(head | l2))
    jdump(STATE / 'l2_domains.json', clean(domains))
    jdump(OUT / 'robustness_results.json', clean(head | {'predictive': robustness(pred),
                                                         'embargo_7_days': 'statistical_evaluation.json',
                                                         'economic_scenarios': {m: {s: results[m][s]['portfolio'] for s in SCENARIOS} for m in L2_MODELS}}))
    base = {m: results[m]['base']['portfolio'] for m in L2_MODELS}
    registry({'stage': 'l2', 'registration_sha256': head['registration_sha256'],
              'base': {m: {k: v.get(k) for k in ('acquisitions', 'net_per_dollar')} for m, v in base.items()}})
    return {m: {'acquisitions': v.get('acquisitions'), 'events': v.get('independent_events'), 'win': v.get('win_rate'), 'breakeven': v.get('breakeven_win_rate'),
                'net_per_dollar': v.get('net_per_dollar'), 'event_weighted': v.get('net_per_dollar_event_weighted')} for m, v in base.items()}
