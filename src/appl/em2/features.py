"""EM2-MF feature definitions, version em2f-1. Pure functions of observations at or before the decision instant.

A "series" is {kind: (t, p)} with kind in m (five-minute), h (hourly), d (daily): sorted unix seconds and probabilities of the
FIRST outcome. The same functions are used on the training price history and on grids built from recorded quotes, so a feature
means the same thing in both places.

Two kinds of feature, because which outcome is listed first is arbitrary:
  ANTI  changes sign when the two outcomes are swapped (momentum, distance from a mean...). Enters the model linearly.
  SYM   is unchanged by the swap (volatility, activity...). Enters only multiplied by logit(p), so it can say "trust the
        price more or less" but can never favour one side.
A missing feature is NaN. It contributes nothing: the market price stays the answer. Nothing is ever interpolated.
"""
from __future__ import annotations

import numpy as np

VERSION = 'em2f-1'
STEP = {'m': 300, 'h': 3600, 'd': 86400}
MAX_AGE = {'m': 900, 'h': 7200, 'd': 129600}          # same limits as the V2 observation builder
KINDS = ('m', 'h', 'd')
LOOKBACKS = {'5m': 300, '15m': 900, '1h': 3600, '6h': 21600, '24h': 86400, '72h': 259200, '7d': 604800}
MIN_WINDOW_COVERAGE = 0.8
GAP_FACTOR = 1.5               # two points further apart than this many steps are not differenced
JUMP_LOGIT = 0.25
MATERIAL_MOVE = 0.02
QUIET_CAP_H = 168.0
CLIP = 0.001

PRICE_ANTI = tuple(f'mom_{k}' for k in LOOKBACKS) + ('accel_1h', 'accel_6h', 'dev_mean_24h', 'dev_mean_7d', 'vamom_24h', 'range_pos_7d', 'persist_24h')
PRICE_SYM = ('vol_24h', 'jumps_24h', 'quiet_hours', 'activity_24h', 'no_24h_window')
CROSS_ANTI = ('group_logadj', 'sibling_move_1d')
FLOW_ANTI = ('ofi_1h', 'ofi_24h')
FLOW_SYM = ('log_trades_24h', 'volume_accel', 'large_share_24h', 'size_hhi_24h', 'log_hours_since_trade', 'unusual_activity')


def lg(p):
    q = np.clip(p, CLIP, 1 - CLIP)
    return np.log(q / (1 - q))


def value_at(series: dict, kind: str, t: float):
    """(p, ts) of the last point of this grid at or before t, no older than the grid's age limit; else None."""
    s = series.get(kind)
    if s is None or len(s[0]) == 0:
        return None
    i = int(np.searchsorted(s[0], t, side='right')) - 1
    if i < 0 or t - s[0][i] > MAX_AGE[kind]:
        return None
    return float(s[1][i]), float(s[0][i])


def momentum(series: dict, t: float, delta: int) -> float:
    """Change of logit(p) over `delta` seconds ending at t, from ONE grid whose step is no coarser than delta."""
    for kind in KINDS:
        if STEP[kind] > delta:
            continue
        a, b = value_at(series, kind, t), value_at(series, kind, t - delta)
        if a is None or b is None or a[1] - b[1] < delta / 2:      # same or nearly same point: the window was not observed
            continue
        return float(lg(a[0]) - lg(b[0]))
    return np.nan


def window(series: dict, t: float, width: int):
    """(kind, ts, p) of the finest grid that covers at least 80% of (t - width, t]; else None."""
    for kind in KINDS:
        s = series.get(kind)
        if s is None or 2 * STEP[kind] > width:
            continue
        hi = int(np.searchsorted(s[0], t, side='right'))
        lo = int(np.searchsorted(s[0], t - width, side='right'))
        if hi - lo < MIN_WINDOW_COVERAGE * width / STEP[kind] or hi - lo < 2:
            continue
        return kind, s[0][lo:hi], s[1][lo:hi]
    return None


def price_features(series: dict, t: float) -> dict:
    out = {f'mom_{k}': momentum(series, t, d) for k, d in LOOKBACKS.items()}
    for name, delta in (('accel_1h', 3600), ('accel_6h', 21600)):
        out[name] = momentum(series, t, delta) - momentum(series, t - delta, delta)
    day = window(series, t, 86400)
    for name in ('dev_mean_24h', 'vamom_24h', 'persist_24h', 'vol_24h', 'jumps_24h', 'activity_24h'):
        out[name] = np.nan
    out['no_24h_window'] = 1.0
    if day is not None:
        kind, ts, p = day
        out['no_24h_window'] = 0.0
        out['dev_mean_24h'] = float(lg(p[-1]) - lg(p.mean()))
        ok = np.diff(ts) <= GAP_FACTOR * STEP[kind]
        dp = np.diff(p)[ok]
        dx = np.diff(lg(p))[ok]
        if dx.size >= 2:
            vol = float(np.std(dx, ddof=1) / np.sqrt(STEP[kind] / 3600))
            out['vol_24h'] = float(np.log1p(vol))
            out['jumps_24h'] = float(np.log1p(np.sum(np.abs(dx) >= JUMP_LOGIT)))
            out['activity_24h'] = float(np.mean(np.abs(dp) > 1e-9))
            moved = dp[np.abs(dp) > 1e-9]
            out['persist_24h'] = float(np.sign(moved).mean()) if moved.size else 0.0
            if np.isfinite(out['mom_24h']):
                out['vamom_24h'] = float(np.clip(out['mom_24h'] / max(vol * np.sqrt(24), 0.05), -5, 5))
    week = window(series, t, 604800)
    out['dev_mean_7d'] = out['range_pos_7d'] = out['quiet_hours'] = np.nan
    if week is not None:
        kind, ts, p = week
        x = lg(p[-1])
        out['dev_mean_7d'] = float(x - lg(p.mean()))
        out['range_pos_7d'] = float((x - lg(p.max())) + (x - lg(p.min())))
        big = np.flatnonzero((np.abs(np.diff(p)) >= MATERIAL_MOVE - 1e-9) & (np.diff(ts) <= GAP_FACTOR * STEP[kind])) + 1
        hours = QUIET_CAP_H if big.size == 0 else min((t - ts[big[-1]]) / 3600.0, QUIET_CAP_H)
        out['quiet_hours'] = float(np.log1p(hours))
    return out


def cross_features(own_cid: str, siblings: dict, t: float) -> dict:
    """Mutually exclusive (neg-risk) group features on ONE synchronous daily sample.

    siblings: {cid: {'daily': (t, p), 'start_ts': s, 'closed_ts': c or None}} for every listed market of the event,
    including own_cid. The caller passes only complete (not sampled-down) neg-risk events. Exclusivity is a property of the
    contract; exhaustiveness is NOT verified, so the sum is a statistical feature and never an arbitrage claim."""
    out = {'group_logadj': np.nan, 'sibling_move_1d': np.nan, '_group_sum': np.nan, '_group_size': 0}
    own = value_at({'d': siblings[own_cid]['daily']}, 'd', t)
    if own is None:
        return out
    day = int(own[1] // 86400)

    def on_day(m, d):
        s = m['daily']
        lo = int(np.searchsorted(s[0], d * 86400, side='left'))
        if lo < len(s[0]) and int(s[0][lo] // 86400) == d and s[0][lo] <= t:
            return float(s[1][lo])
        return None

    now_sum, others_now, others_prev, n, prev_ok = 0.0, 0.0, 0.0, 0, True
    for cid, m in siblings.items():
        if m['start_ts'] is not None and m['start_ts'] > day * 86400:
            continue                                  # did not exist at the sample: not part of the group yet
        v = on_day(m, day)
        if v is None:
            # a sibling already closed (visible: it stopped trading) at a near-zero last price counts as that price
            c = m.get('closed_ts')
            s = m['daily']
            i = int(np.searchsorted(s[0], t, side='right')) - 1
            if c is not None and c <= t and i >= 0 and s[1][i] <= 0.02:
                v = float(s[1][i])
            else:
                return out                            # an unobserved sibling makes the sum meaningless
        now_sum += v
        n += 1
        if cid != own_cid:
            others_now += v
            w = on_day(m, day - 1)
            if w is None:
                prev_ok = False
            else:
                others_prev += w
    if n < 2 or now_sum <= 0:
        return out
    p_own = on_day(siblings[own_cid], day)
    out['group_logadj'] = float(lg(p_own / now_sum) - lg(p_own))
    out['_group_sum'], out['_group_size'] = float(now_sum), n
    if prev_ok:
        out['sibling_move_1d'] = float(others_now - others_prev)
    return out


def flow_features(trades: dict, t: float, *, delay_s: int = 60) -> dict:
    """Taker-side trade tape of one market: {'t': seconds (sorted), 'side': +1 buy first outcome / -1, 'notional': USD}.
    A trade counts only if stamped at least `delay_s` before the decision (publication delay, ASSUMPTION)."""
    ts, side, usd = trades['t'], trades['side'], trades['notional']
    hi = int(np.searchsorted(ts, t - delay_s, side='right'))
    out = {k: np.nan for k in FLOW_ANTI + FLOW_SYM}
    if hi == 0:
        return out
    out['log_hours_since_trade'] = float(np.log1p((t - ts[hi - 1]) / 3600.0))
    d0 = int(np.searchsorted(ts, t - 86400, side='right'))
    h0 = int(np.searchsorted(ts, t - 3600, side='right'))
    n24, v24 = hi - d0, float(usd[d0:hi].sum())
    out['log_trades_24h'] = float(np.log1p(n24))
    age_days = max((t - ts[0]) / 86400.0, 1.0)
    out['unusual_activity'] = float(np.log((n24 + 1) / (hi / age_days + 1)))
    v1 = float(usd[h0:hi].sum()) if h0 < hi else 0.0
    out['volume_accel'] = float(np.log((24 * v1 + 1) / (v24 + 1)))
    out['ofi_1h'] = float((side[h0:hi] * usd[h0:hi]).sum() / v1) if v1 > 0 else 0.0
    out['ofi_24h'] = float((side[d0:hi] * usd[d0:hi]).sum() / v24) if v24 > 0 else 0.0
    if v24 > 0:
        share = usd[d0:hi] / v24
        out['size_hhi_24h'] = float(np.sum(share ** 2))
        if d0 >= 20:                                  # "large" is judged against trades BEFORE the window only
            q = np.quantile(usd[:d0], 0.95)
            out['large_share_24h'] = float(usd[d0:hi][usd[d0:hi] >= q].sum() / v24)
    return out
