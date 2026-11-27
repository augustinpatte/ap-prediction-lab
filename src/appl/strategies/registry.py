"""Strategy families S01-S20 as outcome-blind signal rules.

A rule receives the point-in-time feature table and returns (mask, direction) arrays:
direction +1 = buy YES, -1 = buy NO. It never sees outcomes, resolution times or fills.
S18 (cross-market baskets) and S19/S20 (fitted models) live in their own modules.
The grid below was fixed before the first experiment ran.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

FAMILIES = {
    "S01": "Absolute whale transactions",
    "S02": "Relative whale transactions",
    "S03": "Whale transactions in low-volatility markets",
    "S04": "Whale transactions in high-volatility markets",
    "S05": "Wallet-specific abnormal activity",
    "S06": "Historically skilled wallets",
    "S07": "Category specialization",
    "S08": "Independent informed consensus",
    "S09": "Wallet disagreement",
    "S10": "Transaction clustering",
    "S11": "Probability momentum",
    "S12": "Probability mean reversion",
    "S13": "Favorite-longshot calibration",
    "S14": "Time-to-resolution effects",
    "S15": "Category-level market efficiency",
    "S16": "Order flow imbalance",
    "S17": "Order book microstructure",
    "S18": "Related-market consistency",
    "S19": "Interpretable statistical models",
    "S20": "Machine learning ensemble",
}


class Columns:
    """Lazy numpy view of the feature table."""

    def __init__(self, df):
        self.df = df
        self._c: dict[str, np.ndarray] = {}

    def __getitem__(self, name: str) -> np.ndarray:
        if name not in self._c:
            s = self.df[name]
            if s.dtype.is_numeric():
                self._c[name] = s.cast(float).to_numpy()
            else:
                self._c[name] = s.to_numpy()
        return self._c[name]

    def __len__(self) -> int:
        return self.df.height


@dataclass(frozen=True)
class Variant:
    family: str
    name: str
    hypothesis: str
    rule: Callable
    params: dict = field(default_factory=dict)
    cooldown_s: int | None = None
    requires: tuple = ()

    @property
    def experiment_id(self) -> str:
        return f"{self.family}-{self.name}"


def _follow(F, mask):
    return mask, F["side"].astype(np.int8)


def _large(F, kind: str, th: float):
    if kind == "pct":
        return F["size_pct"] >= th
    if kind == "abs":
        return F["notional"] >= th
    if kind == "relmed":
        return F["size_rel_median"] >= th
    raise ValueError(kind)


def _regime(F, window: int, regime: str, measure: str = "rv"):
    pct = F[f"{measure}pct_{window}"]
    return pct <= 1 / 3 if regime == "stable" else pct >= 2 / 3


def _activity(F, window: int, min_orders: int = 10, max_spread: float = 0.05):
    return (F[f"nord_{window}"] >= min_orders) & (F["spread_pre"] <= max_spread + 1e-9)


def build_variants() -> list[Variant]:
    V: list[Variant] = []
    add = V.append

    for th in (250, 500, 1000, 2500, 5000, 10000):
        add(Variant("S01", f"abs{th}", f"Taker orders of at least ${th} predict direction",
                    lambda F, th=th: _follow(F, F["notional"] >= th), {"min_notional": th}))

    for th in (10, 25, 50):
        add(Variant("S02", f"relmed{th}", f"Orders {th}x the market's trailing median predict direction",
                    lambda F, th=th: _follow(F, F["size_rel_median"] >= th), {"rel_median": th}))
    for th in (0.90, 0.95, 0.99):
        add(Variant("S02", f"pct{int(th * 100)}", f"Orders above the trailing {th:.0%} size percentile",
                    lambda F, th=th: _follow(F, F["size_pct"] >= th), {"size_pct": th}))
    for th in (0.10, 0.25):
        add(Variant("S02", f"vol1h{int(th * 100)}", f"Orders above {th:.0%} of the prior hour's volume",
                    lambda F, th=th: _follow(F, (F["rel_volume_1h"] >= th) & (F["nord_3600"] >= 10)),
                    {"rel_volume_1h": th}))
    for th in (0.5, 1.0):
        add(Variant("S02", f"depth{int(th * 100)}", f"Orders above {th:g}x displayed depth within 5c",
                    lambda F, th=th: _follow(F, F["rel_depth"] >= th), {"rel_depth": th}, requires=("book",)))
    add(Variant("S02", "pct95-min500", "95th percentile and at least $500",
                lambda F: _follow(F, (F["size_pct"] >= 0.95) & (F["notional"] >= 500)),
                {"size_pct": 0.95, "min_notional": 500}))
    add(Variant("S02", "relmed25-min500", "25x median and at least $500",
                lambda F: _follow(F, (F["size_rel_median"] >= 25) & (F["notional"] >= 500)),
                {"rel_median": 25, "min_notional": 500}))

    larges = (("pct", 0.95, "pct95"), ("pct", 0.99, "pct99"), ("abs", 1000, "abs1000"))
    for fam, regime in (("S03", "stable"), ("S04", "volatile")):
        for kind, th, label in larges:
            for w in (300, 1800, 3600, 21600):
                name = f"{label}-rv{w}"
                if (fam, label, w) == ("S03", "pct95", 1800):
                    name = "PRIMARY"
                add(Variant(fam, name, f"Large ({label}) orders in {regime} markets ({w}s window) carry information",
                            lambda F, kind=kind, th=th, w=w, regime=regime: _follow(
                                F, _large(F, kind, th) & _regime(F, w, regime) & _activity(F, w)),
                            {"large": label, "vol_window_s": w, "regime": regime}))
    add(Variant("S03", "pct95-range1800", "Primary rule with range-based stability",
                lambda F: _follow(F, _large(F, "pct", 0.95) & _regime(F, 1800, "stable", "range") & _activity(F, 1800)),
                {"large": "pct95", "vol_window_s": 1800, "measure": "range"}))
    add(Variant("S03", "pct95-rv60", "Primary rule with a 60s stability window",
                lambda F: _follow(F, _large(F, "pct", 0.95) & _regime(F, 60, "stable") & _activity(F, 60)),
                {"large": "pct95", "vol_window_s": 60}))

    for w in (10, 60):
        for k in (3, 5, 10):
            add(Variant("S10", f"n{k}-w{w}", f"At least {k} same-direction orders totalling $500 within {w}s",
                        lambda F, w=w, k=k: _follow(F, (F[f"cluster_n_{w}"] >= k) & (F[f"cluster_notional_{w}"] >= 500)),
                        {"window_s": w, "min_orders": k, "min_notional": 500}))
    add(Variant("S10", "isolated-large", "A large order with no same-direction neighbour in 60s",
                lambda F: _follow(F, (F["size_pct"] >= 0.95) & (F["cluster_n_60"] == 1)), {"size_pct": 0.95}))
    add(Variant("S10", "clustered-large", "A large order with 2+ same-direction neighbours in 60s",
                lambda F: _follow(F, (F["size_pct"] >= 0.95) & (F["cluster_n_60"] >= 3)), {"size_pct": 0.95}))

    def momentum(F, L, th):
        m = F[f"mom_{L}"]
        return np.abs(m) >= th, np.where(m > 0, 1, -1).astype(np.int8)

    for L in (60, 300, 1800, 3600):
        for th in (0.03, 0.07, 0.15):
            add(Variant("S11", f"L{L}-{int(th * 100)}c", f"A {th:.2f} move over {L}s continues",
                        lambda F, L=L, th=th: momentum(F, L, th), {"lookback_s": L, "min_move": th}))

    def reversion(F, L, th, cond):
        mask, d = momentum(F, L, th)
        if cond == "thin":
            mask = mask & (F[f"nord_{L}"] <= 20)
        else:
            mask = mask & (F["spread_pre"] >= 0.03)
        return mask, (-d).astype(np.int8)

    for L in (60, 300, 1800):
        for th in (0.07, 0.15):
            for cond in ("thin", "widespread"):
                add(Variant("S12", f"L{L}-{int(th * 100)}c-{cond}",
                            f"A {th:.2f} move over {L}s with {cond} liquidity reverses",
                            lambda F, L=L, th=th, cond=cond: reversion(F, L, th, cond),
                            {"lookback_s": L, "min_move": th, "condition": cond}))

    def band(F, lo, hi):
        mid = F["mid_pre"]
        yes = (mid >= lo) & (mid < hi)
        no = (1 - mid >= lo) & (1 - mid < hi)
        return (yes | no) & (F["is_grid"] > 0), np.where(yes, 1, -1).astype(np.int8)

    for lo, hi in ((0.05, 0.15), (0.15, 0.25), (0.25, 0.35), (0.35, 0.45),
                   (0.55, 0.65), (0.65, 0.75), (0.75, 0.85), (0.85, 0.95)):
        add(Variant("S13", f"band{int(lo * 100)}-{int(hi * 100)}",
                    f"Tokens priced in [{lo:.2f},{hi:.2f}) are mispriced",
                    lambda F, lo=lo, hi=hi: band(F, lo, hi), {"lo": lo, "hi": hi}, cooldown_s=3600))

    for a, b, label in ((0, 900, "lt15m"), (900, 3600, "15m-1h"), (3600, 21600, "1h-6h"), (21600, 1e12, "gt6h")):
        for side_name, lo, hi in (("favorite", 0.60, 0.95), ("longshot", 0.05, 0.40)):
            def rule(F, a=a, b=b, lo=lo, hi=hi):
                mask, d = band(F, lo, hi)
                s = F["secs_to_sched_close"]
                return mask & (s >= a) & (s < b), d
            add(Variant("S14", f"{label}-{side_name}",
                        f"{side_name} calibration differs when scheduled close is {label} away (proxy)",
                        rule, {"secs_from": a, "secs_to": b, "side": side_name}, cooldown_s=3600))

    for cat in ("crypto", "sports", "esports", "weather", "finance"):
        add(Variant("S15", f"yesbias-{cat}", f"YES tokens are systematically mispriced in {cat}",
                    lambda F, cat=cat: ((F["category"] == cat) & (F["is_grid"] > 0),
                                        np.ones(len(F), np.int8)),
                    {"category": cat}, cooldown_s=3600))

    for w in (60, 300, 1800):
        for th in (0.6, 0.8, 0.95):
            def rule(F, w=w, th=th):
                o = F[f"ofi_{w}"]
                return (np.abs(o) >= th) & (F[f"ofi_n_{w}"] >= 10), np.where(o > 0, 1, -1).astype(np.int8)
            add(Variant("S16", f"w{w}-{int(th * 100)}", f"Taker flow imbalance of {th} over {w}s persists",
                        rule, {"window_s": w, "min_abs_ofi": th, "min_orders": 10}))

    for th in (0.5, 0.7, 0.9):
        for sp in (0.02, 0.10):
            def rule(F, th=th, sp=sp):
                imb = F["book_imbalance"]
                return ((np.abs(imb) >= th) & (F["spread_pre"] <= sp + 1e-9) & (F["is_grid"] > 0),
                        np.where(imb > 0, 1, -1).astype(np.int8))
            add(Variant("S17", f"imb{int(th * 100)}-sp{int(sp * 100)}",
                        f"Displayed depth imbalance of {th} (spread <= {sp}) predicts direction",
                        rule, {"min_abs_imbalance": th, "max_spread": sp}, cooldown_s=600, requires=("book",)))

    # ---- wallet families (need wallet identifiers) ----
    W = ("wallet",)
    for k in (5, 10, 25):
        add(Variant("S05", f"wrel{k}", f"Orders {k}x the wallet's own trailing median are informative",
                    lambda F, k=k: _follow(F, (F["w_rel_size"] >= k) & (F["notional"] >= 100)),
                    {"wallet_rel_median": k, "min_notional": 100}, requires=W))
    for m, th in ((10, 0.02), (10, 0.05), (20, 0.02), (20, 0.05), (50, 0.02)):
        add(Variant("S06", f"skill{int(th * 100)}-ev{m}", f"Wallets with past edge >= {th} over {m}+ events persist",
                    lambda F, m=m, th=th: _follow(F, (F["w_events"] >= m) & (F["w_skill"] >= th) & (F["notional"] >= 50)),
                    {"min_events": m, "min_skill": th}, requires=W))
        add(Variant("S07", f"cat{int(th * 100)}-ev{m}", f"Category-specific edge >= {th} over {m}+ events persists",
                    lambda F, m=m, th=th: _follow(
                        F, (F["w_cat_events"] >= m) & (F["w_cat_skill"] >= th) & (F["notional"] >= 50)),
                    {"min_cat_events": m, "min_cat_skill": th}, requires=W))
    for k in (2, 3, 5):
        for w in (3600, 21600):
            add(Variant("S08", f"consensus{k}-w{w}", f"{k}+ distinct skilled wallets agree within {w}s",
                        lambda F, k=k, w=w: consensus_rule(F, k, w, disagreement=False),
                        {"min_wallets": k, "window_s": w}, requires=W))
    for w in (3600, 21600):
        for th in (0.0, 0.01, 0.02):
            add(Variant("S09", f"disagree-w{w}-m{int(th * 100)}",
                        "When skilled wallets disagree, the higher aggregate-skill side is right",
                        lambda F, w=w, th=th: consensus_rule(F, 1, w, disagreement=True, margin=th),
                        {"window_s": w, "min_skill_margin": th}, requires=W))
    return V


def consensus_rule(F, k: int, window_s: int, disagreement: bool, margin: float = 0.0,
                   min_events: int = 10, min_skill: float = 0.02):
    """Causal scan per market over recent orders from skilled wallets (distinct addresses only;
    distinct addresses are NOT proven to be distinct people)."""
    n = len(F)
    mask = np.zeros(n, bool)
    d = F["side"].astype(np.int8)
    skilled = (F["w_events"] >= min_events) & (F["w_skill"] >= min_skill)
    market, t, wallet, skill = F["market_id"], F["t_ms"], F["wallet"], F["w_skill"]
    recent: dict = {}
    for i in np.flatnonzero(skilled):
        q = recent.setdefault(market[i], [])
        cutoff = t[i] - window_s * 1000
        while q and q[0][0] < cutoff:
            q.pop(0)
        q.append((t[i], wallet[i], int(d[i]), skill[i]))
        latest = {}
        for _, w, side, s in q:
            latest[w] = (side, s)
        long_side = [s for side, s in latest.values() if side == 1]
        short_side = [s for side, s in latest.values() if side == -1]
        if disagreement:
            if long_side and short_side:
                gap = sum(long_side) - sum(short_side)
                if abs(gap) >= margin:
                    mask[i] = True
                    d[i] = 1 if gap > 0 else -1
        else:
            same = long_side if d[i] == 1 else short_side
            other = short_side if d[i] == 1 else long_side
            mask[i] = len(same) >= k and not other
    return mask, d


def apply_variant(v: Variant, F: Columns, mid_range=(0.05, 0.95), cooldown_s: int = 300):
    """Rule + common filters + per-market, per-direction cooldown. Returns (rows, directions)."""
    mask, d = v.rule(F)
    mid = F["mid_pre"]
    mask = np.asarray(mask, bool) & (mid >= mid_range[0]) & (mid <= mid_range[1])
    cd = (v.cooldown_s or cooldown_s) * 1000
    idx = np.flatnonzero(mask)
    t, market = F["t_ms"], F["market_id"]
    last: dict = {}
    keep = []
    for i in idx.tolist():  # features are sorted by time
        key = (market[i], int(d[i]))
        prev = last.get(key)
        if prev is None or t[i] - prev >= cd:
            keep.append(i)
            last[key] = t[i]
    keep = np.asarray(keep, dtype=np.int64)
    return keep, d[keep].astype(np.int8)
