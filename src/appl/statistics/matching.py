"""Matched controls: ordinary-sized taker orders in comparable conditions, from OTHER events."""
from __future__ import annotations

import numpy as np


def strata_keys(category, token_mid, secs_to_close, spread) -> np.ndarray:
    price_bin = np.clip((np.nan_to_num(token_mid, nan=-1) * 10).astype(int), -1, 9)
    ttc = np.digitize(np.nan_to_num(secs_to_close, nan=-1.0), [0, 900, 3600, 21600])
    sp = np.digitize(np.nan_to_num(spread, nan=9.0), [0.015, 0.035, 0.065])
    return np.array([f"{c}|{p}|{t}|{s}" for c, p, t, s in zip(category, price_bin, ttc, sp)], dtype=object)


class ControlPool:
    """Control edge per stratum = mean over clusters of each cluster's mean control edge."""

    def __init__(self, keys: np.ndarray, clusters: np.ndarray, edge: np.ndarray, min_clusters: int = 3):
        self.min_clusters = min_clusters
        acc: dict[tuple, list] = {}
        for k, c, e in zip(keys.tolist(), clusters.tolist(), edge.tolist()):
            if e != e:
                continue
            cur = acc.get((k, c))
            if cur is None:
                acc[(k, c)] = [e, 1]
            else:
                cur[0] += e
                cur[1] += 1
        self.total: dict[str, list] = {}
        self.own: dict[tuple, float] = {}
        for (k, c), (s, n) in acc.items():
            m = s / n
            self.own[(k, c)] = m
            t = self.total.setdefault(k, [0.0, 0])
            t[0] += m
            t[1] += 1

    def expected(self, keys: np.ndarray, clusters: np.ndarray) -> np.ndarray:
        """Leave-own-cluster-out control mean, NaN when the stratum is too thin."""
        out = np.full(len(keys), np.nan)
        for i, (k, c) in enumerate(zip(keys.tolist(), clusters.tolist())):
            t = self.total.get(k)
            if not t:
                continue
            s, n = t
            own = self.own.get((k, c))
            if own is not None:
                s, n = s - own, n - 1
            if n >= self.min_clusters:
                out[i] = s / n
        return out
