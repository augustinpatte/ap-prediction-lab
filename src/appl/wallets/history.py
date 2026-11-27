"""Point-in-time wallet history. Requires wallet identifiers (not present in every source).

A market contributes to a wallet's skill only once it has RESOLVED strictly before the decision
time. Skill is the probability-adjusted edge d * (y - price paid), averaged inside each event
cluster, then averaged over clusters with shrinkage toward zero.

Limits: one address is not one person; with taker-only data, maker activity is invisible;
exits are treated as new opposite-direction forecasts. A good record is NOT evidence of inside
information. The terminology used is "potentially informed trading".
"""
from __future__ import annotations

from bisect import bisect_left, insort
from collections import defaultdict, deque

import numpy as np
import polars as pl

SHRINK_K = 10.0
SIZE_HISTORY = 200


class WalletUnavailable(RuntimeError):
    """The dataset carries no wallet identifiers."""


class _Score:
    __slots__ = ("cluster", "sum_means", "n")

    def __init__(self):
        self.cluster: dict[str, list[float]] = {}
        self.sum_means = 0.0
        self.n = 0

    def add(self, cluster: str, edge_sum: float, count: int) -> None:
        cur = self.cluster.get(cluster)
        if cur is None:
            cur = self.cluster[cluster] = [0.0, 0.0]
            self.n += 1
        else:
            self.sum_means -= cur[0] / cur[1]
        cur[0] += edge_sum
        cur[1] += count
        self.sum_means += cur[0] / cur[1]

    def skill(self) -> float:
        return self.sum_means / (self.n + SHRINK_K)


def has_wallets(df: pl.DataFrame) -> bool:
    return "wallet" in df.columns and df["wallet"].null_count() < df.height


def add_wallet_features(features: pl.DataFrame, outcomes: pl.DataFrame, min_prior_trades: int = 10) -> pl.DataFrame:
    """`features` must be sorted by (t_ms, market_id, seq). `outcomes` may cover only some markets."""
    if not has_wallets(features):
        raise WalletUnavailable("no wallet identifiers in this dataset")
    t = features["t_ms"].to_list()
    if any(b < a for a, b in zip(t, t[1:])):
        raise ValueError("features must be sorted by time")
    wallets = features["wallet"].to_list()
    markets = features["market_id"].to_list()
    clusters = features["cluster_id"].to_list()
    cats = features["category"].to_list()
    sides = features["side"].to_list()
    prices = features["vwap"].to_list()
    notional = features["notional"].to_list()

    resolved = (outcomes.filter(pl.col("y").is_not_null())
                .sort(["resolved_ms", "market_id"]).select("resolved_ms", "market_id", "y").rows())
    pending: dict[str, list[int]] = defaultdict(list)  # market -> row indices already seen
    done: dict[str, int] = {}
    overall: dict[str, _Score] = defaultdict(_Score)
    by_cat: dict[tuple, _Score] = defaultdict(_Score)
    sizes: dict[str, tuple[deque, list]] = {}

    n = len(t)
    rel = np.full(n, np.nan)
    n_prior = np.zeros(n)
    skill = np.full(n, np.nan)
    n_events = np.zeros(n)
    cat_skill = np.full(n, np.nan)
    cat_events = np.zeros(n)

    r = 0
    i = 0
    while i < n:
        now = t[i]
        # 1. fold in every market resolved STRICTLY before now
        while r < len(resolved) and resolved[r][0] < now:
            _, market, y = resolved[r]
            done[market] = y
            agg: dict[str, list] = defaultdict(lambda: [0.0, 0])
            meta = {}
            for k in pending.pop(market, []):
                w = wallets[k]
                agg[w][0] += sides[k] * (y - prices[k])
                agg[w][1] += 1
                meta[w] = (clusters[k], cats[k])
            for w, (s, c) in agg.items():
                cl, cat = meta[w]
                overall[w].add(cl, s, c)
                by_cat[(w, cat)].add(cl, s, c)
            r += 1
        # 2. score all orders sharing this timestamp before any of them enters history
        j = i
        while j < n and t[j] == now:
            w = wallets[j]
            if w is not None:
                hist = sizes.get(w)
                if hist:
                    q, ordered = hist
                    n_prior[j] = len(q)
                    if len(q) >= min_prior_trades:
                        m = len(ordered)
                        med = ordered[m // 2] if m % 2 else 0.5 * (ordered[m // 2 - 1] + ordered[m // 2])
                        rel[j] = notional[j] / med if med > 0 else np.nan
                s = overall.get(w)
                if s:
                    skill[j], n_events[j] = s.skill(), s.n
                s = by_cat.get((w, cats[j]))
                if s:
                    cat_skill[j], cat_events[j] = s.skill(), s.n
            j += 1
        for k in range(i, j):
            w = wallets[k]
            if w is None:
                continue
            if markets[k] not in done:  # trades after resolution never count
                pending[markets[k]].append(k)
            q, ordered = sizes.setdefault(w, (deque(), []))
            q.append(notional[k])
            insort(ordered, notional[k])
            if len(q) > SIZE_HISTORY:
                del ordered[bisect_left(ordered, q.popleft())]
        i = j
    cols = {"w_rel_size": rel, "w_prior_trades": n_prior, "w_skill": skill, "w_events": n_events,
            "w_cat_skill": cat_skill, "w_cat_events": cat_events}
    return features.hstack([pl.Series(k, v).fill_nan(None) for k, v in cols.items()])
