"""Point-in-time abnormal wallet behaviour (dataset B, taker side only).

Every feature of a trade at time t uses only trades with timestamp STRICTLY before t, plus the trade
itself. All trades that share one timestamp are scored before any of them enters the history, so the order
of ties cannot matter. A test truncates the data after t and checks the features do not change.

What is NOT inferred: a wallet's wealth or capital at risk. "Relative size" is relative to the wallet's
OWN observed trades in this sample, and every feature ships with its coverage (how many earlier trades,
markets and days of this wallet the sample contains). Taker-only data hides every maker fill, so
"position" here means the net of this wallet's visible taker fills, not its true position.

Sign convention: side = +1 buys YES exposure, -1 buys NO exposure (sells YES). A position is in YES shares
(positive = net long YES). Notional is the amount risked, as in the canonical orders table.

Feature meanings
  size_z         (log notional - trailing mean log notional) / trailing std, last 200 trades, needs 5
  action         'open' (no visible position), 'add' (same direction as position), 'reduce' (opposite
                 direction, ends on the same side or flat), 'flip' (opposite direction that crosses zero)
  conc_event     share of the wallet's trailing notional that sits in this event (before this trade)
  conc_category  same, for the category
  dir_change     this trade opposes the wallet's previous trade in the same market
  freq_ratio     (trades in the last hour + 1) / (mean hourly trades over the 23 hours before that + 1)
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict, deque

import numpy as np
import polars as pl

SIZE_HISTORY = 200
MIN_SIZE_HISTORY = 5
HOUR_MS = 3_600_000


def add_abnormal_features(orders: pl.DataFrame, markets: pl.DataFrame | None = None) -> pl.DataFrame:
    """orders sorted by (t_ms, market_id, seq). Returns orders with wallet-behaviour columns."""
    o = orders.sort(["t_ms", "market_id", "seq"])
    if "cluster_id" not in o.columns:
        o = o.join(markets.select("market_id", "cluster_id", "category"), on="market_id", how="left",
                   maintain_order="left")
    t = o["t_ms"].to_list()
    wallets = o["wallet"].to_list()
    market = o["market_id"].to_list()
    cluster = o["cluster_id"].to_list()
    cat = o["category"].to_list()
    side = o["side"].to_list()
    shares = o["shares"].to_list()
    notional = o["notional"].to_list()
    n = len(t)

    size_z = np.full(n, np.nan)
    pos_before = np.zeros(n)
    action = np.array(["open"] * n, dtype=object)      # no visible position yet = opening exposure
    conc_event = np.full(n, np.nan)
    conc_cat = np.full(n, np.nan)
    dir_change = np.zeros(n, dtype=bool)
    freq_ratio = np.full(n, np.nan)
    n_prior, n_prior_markets, first_seen_days = np.zeros(n), np.zeros(n), np.full(n, np.nan)

    class W:
        __slots__ = ("logs", "times", "pos", "last_side", "tot", "by_event", "by_cat", "markets", "first_t")

        def __init__(self):
            self.logs = deque()
            self.times = []
            self.pos = defaultdict(float)
            self.last_side = {}
            self.tot = 0.0
            self.by_event = defaultdict(float)
            self.by_cat = defaultdict(float)
            self.markets = set()
            self.first_t = None

    state: dict[str, W] = {}
    i = 0
    while i < n:
        j = i
        while j < n and t[j] == t[i]:
            j += 1
        for k in range(i, j):                       # score first
            w = wallets[k]
            s = state.get(w)
            if s is None:
                continue
            n_prior[k] = len(s.times)
            n_prior_markets[k] = len(s.markets)
            first_seen_days[k] = (t[k] - s.first_t) / 86_400_000
            if len(s.logs) >= MIN_SIZE_HISTORY:
                arr = np.fromiter(s.logs, float)
                sd = arr.std(ddof=1)
                size_z[k] = (np.log(max(notional[k], 1e-9)) - arr.mean()) / sd if sd > 1e-9 else np.nan
            pos = s.pos[market[k]]
            pos_before[k] = pos
            if pos == 0:
                action[k] = "open"
            elif side[k] * pos > 0:
                action[k] = "add"
            else:
                action[k] = "flip" if shares[k] > abs(pos) else "reduce"
            ls = s.last_side.get(market[k])
            dir_change[k] = ls is not None and ls != side[k]
            if s.tot > 0:
                conc_event[k] = s.by_event[cluster[k]] / s.tot
                conc_cat[k] = s.by_cat[cat[k]] / s.tot
            hi = len(s.times)
            lo1 = bisect_left(s.times, t[k] - HOUR_MS)
            lo24 = bisect_left(s.times, t[k] - 24 * HOUR_MS)
            freq_ratio[k] = (hi - lo1 + 1) / (((lo1 - lo24) / 23.0) + 1)
        for k in range(i, j):                       # then update history
            w = wallets[k]
            if w is None:
                continue
            s = state.setdefault(w, W())
            if s.first_t is None:
                s.first_t = t[k]
            s.logs.append(float(np.log(max(notional[k], 1e-9))))
            if len(s.logs) > SIZE_HISTORY:
                s.logs.popleft()
            s.times.append(t[k])
            s.pos[market[k]] += side[k] * shares[k]
            s.last_side[market[k]] = side[k]
            s.tot += notional[k]
            s.by_event[cluster[k]] += notional[k]
            s.by_cat[cat[k]] += notional[k]
            s.markets.add(market[k])
        i = j
    cols = {"size_z": size_z, "pos_before": pos_before, "action": action.astype(str), "conc_event": conc_event,
            "conc_cat": conc_cat, "dir_change": dir_change, "freq_ratio": freq_ratio, "w_n_prior": n_prior,
            "w_n_prior_markets": n_prior_markets, "w_first_seen_days": first_seen_days}
    return o.hstack([pl.Series(k, v) for k, v in cols.items()]).with_columns(
        [pl.col(c).fill_nan(None) for c in ("size_z", "conc_event", "conc_cat", "freq_ratio", "w_first_seen_days")])


FEATURES = {
    "size_z": "log trade size deviation from the wallet's own trailing sizes",
    "accumulation": "adds to an existing visible position",
    "new_exposure": "opens a position when none was visible",
    "reduction": "reduces or closes a visible position",
    "conc_event": "share of the wallet's trailing notional in this event",
    "dir_change": "trade opposes the wallet's previous trade in the market",
    "freq_ratio": "trading frequency jump relative to the wallet's own trailing rate",
}


def feature_value(df: pl.DataFrame, name: str) -> np.ndarray:
    """Numeric version of each feature, NaN where the wallet history is too thin."""
    ok = df["w_n_prior"].to_numpy() >= MIN_SIZE_HISTORY
    if name == "size_z":
        v = df["size_z"].to_numpy().astype(float)
    elif name in ("accumulation", "new_exposure", "reduction"):
        a = df["action"].to_numpy()
        want = {"accumulation": ("add",), "new_exposure": ("open",), "reduction": ("reduce", "flip")}[name]
        v = np.isin(a, want).astype(float)
    elif name == "dir_change":
        v = df["dir_change"].to_numpy().astype(float)
    else:
        v = df[name].to_numpy().astype(float)
    return np.where(ok, v, np.nan)
