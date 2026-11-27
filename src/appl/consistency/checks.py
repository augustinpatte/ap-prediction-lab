"""Mathematical consistency screens (family K). THEORETICAL ONLY.

A price relationship visible in a price history is not evidence that every leg could have been executed
together. Dataset A has no quotes, quantities or synchronized books, so EVERY observation here is
classified THEORETICAL, never EXECUTABLE. Nothing here is "risk-free": settlement differences, partial
fills, timing gaps, capital lock-up and platform risk are listed in each result.

Settlement-rule representation: each contract gets a typed record (event, labels, scheduled end, neg-risk
flag, question stem and any date it names). Similar wording is NOT assumed to mean identical payouts: a
nested pair is only built from two contracts of the SAME event whose stems are identical after removing the
date, whose question says "by <date>", and whose scheduled ends are ordered like the named dates.

Outcome use: realised basket P&L joins outcomes through validation/cal_outcomes.py. The trade decision
(direction) is fixed by prices at decision time only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import polars as pl

from ..calibration.stats import ratio_summary
from ..priceset.build import processed_dir
from ..statistics.core import benjamini_hochberg
from ..validation.cal_outcomes import join_outcomes

SPLITS = ("development", "validation")
MONTHS = ("january february march april may june july august september october november december").split()
DATE_RE = re.compile(r"\b(" + "|".join(m[:3] + r"[a-z]*" for m in MONTHS) + r")\.?\s+(\d{1,2})(?:,?\s+(\d{4}))?", re.I)
HOURS = {"72h": 72 * 3600, "24h": 24 * 3600}
MAX_AGE = {"h": 2 * 3600, "d": 36 * 3600}


@dataclass(frozen=True)
class Contract:
    cid: str
    event_id: str
    labels_yes_no: bool
    scheduled_end: int
    neg_risk: bool
    stem: str | None
    named_date: tuple | None
    says_by: bool


def parse_contract(row: dict, neg_risk: bool) -> Contract:
    q = row["question"] or ""
    m = DATE_RE.search(q)
    named = None
    stem = None
    if m:
        mon = [i for i, x in enumerate(MONTHS) if x.startswith(m.group(1)[:3].lower())][0] + 1
        named = (int(m.group(3)) if m.group(3) else None, mon, int(m.group(2)))
        stem = re.sub(r"\s+", " ", DATE_RE.sub("<DATE>", q)).strip().lower()
    return Contract(row["cid"], row["event_id"], bool(row["yes_no_labels"]), int(row["end_ts"] or 0), neg_risk, stem,
                    named, bool(re.search(r"\bby\b\s+<date>", stem or "")))


def _price(parts: dict, cid: str, t: float, E: float):
    """(price, age_s, kind) from the finest series covering t (hourly from E-14d, else daily)."""
    h = parts["h"].get((cid,))
    if h is not None and t >= E - 14 * 86400:
        tt = h["t"].to_numpy()
        i = int(np.searchsorted(tt, t, side="right")) - 1
        if i >= 0 and t - tt[i] <= MAX_AGE["h"]:
            return float(h["p"][i]), float(t - tt[i]), "h"
    d = parts["d"].get((cid,))
    if d is not None:
        tt = d["t"].to_numpy()
        i = int(np.searchsorted(tt, t, side="right")) - 1
        if i >= 0 and t - tt[i] <= MAX_AGE["d"]:
            return float(d["p"][i]), float(t - tt[i]), "d"
    return None


def _fee(rate, q):
    return rate * q * (1 - q)


class Consistency:
    def __init__(self, cfg, B: int = 1000):
        self.cfg, self.B = cfg, B
        self.costs = cfg.prereg_v2["costs_for_sensitivity"]
        d = processed_dir(cfg)
        self.events = pl.read_parquet(d / "events.parquet")
        self.markets = pl.read_parquet(d / "markets.parquet")
        self.parts = {k: pl.read_parquet(d / f"series_{n}.parquet").partition_by("cid", as_dict=True)
                      for k, n in (("d", "daily"), ("h", "hourly"))}
        y = join_outcomes(cfg, self.markets.select("cid", "event_id", pl.lit(0).alias("_x")))[0]
        self.y = dict(zip(y["cid"].to_list(), y["y"].to_list()))
        self.records: list[dict] = []
        self.notes: dict = {}

    def _rate(self, cat):
        r = self.costs["fee_rate_by_category"]
        return r.get(cat, r["other"])

    # ---- exhaustive sets -------------------------------------------------------------------------
    def exhaustive_rows(self, horizon: str) -> list[dict]:
        rows = []
        ev = self.events.filter(pl.col("neg_risk") & ~pl.col("partial"))
        for e in ev.iter_rows(named=True):
            mk = self.markets.filter(pl.col("event_id") == e["event_id"])
            if mk.height < 3 or mk["yes_no_labels"].sum() != mk.height:
                continue
            t = float(mk["end_ts"].min()) - HOURS[horizon]
            E = float(mk["end_ts"].min())
            legs, ages = [], []
            for m in mk.iter_rows(named=True):
                if m["closed_ts"] is None or m["closed_ts"] <= t or m["cid"] not in self.y:
                    legs = None
                    break
                p = _price(self.parts, m["cid"], t, float(m["end_ts"]))
                if p is None:
                    legs = None
                    break
                legs.append((m["cid"], p[0])), ages.append(p[1])
            if not legs:
                continue
            S = sum(p for _, p in legs)
            wins = sum(self.y[c] for c, _ in legs)
            rows.append({"event": e["event_id"], "split": e["split"], "cat": e["category"], "n": len(legs), "S": S,
                         "wins": wins, "ages_max": max(ages), "prices": [p for _, p in legs],
                         "ys": [self.y[c] for c, _ in legs]})
        return rows

    def basket_pnl(self, r: dict, hs: float, fm: float):
        """Direction from S at decision time only. S<1: buy every YES. S>1: buy every NO."""
        rate = self._rate(r["cat"])
        p, y = np.array(r["prices"]), np.array(r["ys"])
        if r["S"] < 1:
            cost = p + hs + fm * rate * p * (1 - p)
            return float((y - cost).sum())
        q = 1 - p
        cost = q + hs + fm * rate * q * (1 - q)
        return float(((1 - y) - cost).sum())

    def run_exhaustive(self):
        base_hs = [0.0, 0.005, 0.01]
        for hz in ("72h", "24h"):
            rows = self.exhaustive_rows(hz)
            self.notes[f"exhaustive_{hz}"] = {
                "complete_neg_risk_events_with_prices": len(rows),
                "events_with_exactly_one_winner": int(sum(r["wins"] == 1 for r in rows)),
                "median_abs_S_minus_1": float(np.median([abs(r["S"] - 1) for r in rows])) if rows else None,
                "share_abs_S_minus_1_gt_0.05": float(np.mean([abs(r["S"] - 1) > 0.05 for r in rows])) if rows else None,
                "median_legs": float(np.median([r["n"] for r in rows])) if rows else None}
            for hs in base_hs:
                res = {}
                for s in SPLITS:
                    rr = [r for r in rows if r["split"] == s]
                    if len(rr) < 5:
                        res[s] = {"diff_n_clusters": 0}
                        continue
                    pnl = np.array([self.basket_pnl(r, hs, 1.0) for r in rr])
                    gross = np.array([self.basket_pnl(r, 0.0, 0.0) for r in rr])
                    cap = np.array([sum(r["prices"]) if r["S"] < 1 else sum(1 - np.array(r["prices"])) for r in rr])
                    sm = ratio_summary(pnl, np.ones(len(rr)), [r["event"] for r in rr], self.B, 1)
                    res[s] = {"diff_n_clusters": sm["n_clusters"], "diff_est": sm["est"], "diff_lo": sm["lo"],
                              "diff_hi": sm["hi"], "diff_p": sm["p"], "gross_mean": float(gross.mean()),
                              "mean_capital": float(cap.mean()), "n_events": len(rr),
                              "share_basket_not_exactly_one_winner": float(np.mean([r["wins"] != 1 for r in rr])),
                              "classification": "THEORETICAL: no synchronized quotes, quantities or depth"}
                n_dev = res["development"].get("diff_n_clusters", 0)
                self.records.append({"experiment_id": f"K|exhaustive|{hz}|hs{hs}", "family": "K_consistency",
                                     "hypothesis": f"Complete exhaustive sets at {hz}: trading the sum deviation earns a positive net basket P&L (half-spread {hs}, fees x1)",
                                     "params": {"horizon": hz, "half_spread": hs}, "results": res,
                                     "status": "executed" if n_dev >= 20 else "insufficient_clusters", "min_clusters": 20})

    # ---- nested contracts ------------------------------------------------------------------------
    def nested_pairs(self):
        pairs = []
        mk = self.markets.filter(pl.col("yes_no_labels"))
        neg = dict(zip(self.events["event_id"].to_list(), self.events["neg_risk"].to_list()))
        for eid, grp in mk.group_by("event_id"):
            cs = [parse_contract(r, neg.get(eid[0], False)) for r in grp.iter_rows(named=True)]
            by_stem: dict[str, list[Contract]] = {}
            for c in cs:
                if c.says_by and c.stem and c.named_date:
                    by_stem.setdefault(c.stem, []).append(c)
            for stem, group in by_stem.items():
                if len(group) < 2:
                    continue
                dated = sorted(group, key=lambda c: (c.named_date[0] or 0, c.named_date[1], c.named_date[2]))
                for a, b in zip(dated[:-1], dated[1:]):
                    if (a.named_date[1], a.named_date[2]) < (b.named_date[1], b.named_date[2]) or (a.named_date[0] or 0) < (b.named_date[0] or 0):
                        pairs.append((a, b))
        return pairs

    def run_nested(self):
        pairs = self.nested_pairs()
        cat = dict(zip(self.events["event_id"].to_list(), self.events["category"].to_list()))
        spl = dict(zip(self.events["event_id"].to_list(), self.events["split"].to_list()))
        self.notes["nested_pairs_built"] = len(pairs)
        for hz in ("72h", "24h"):
            rows = []
            for a, b in pairs:
                if a.cid not in self.y or b.cid not in self.y:
                    continue
                E = float(min(a.scheduled_end, b.scheduled_end))
                t = E - HOURS[hz]
                ma = self.markets.filter(pl.col("cid") == a.cid).row(0, named=True)
                mb = self.markets.filter(pl.col("cid") == b.cid).row(0, named=True)
                if any(m["closed_ts"] is None or m["closed_ts"] <= t for m in (ma, mb)):
                    continue
                pa, pb = _price(self.parts, a.cid, t, E), _price(self.parts, b.cid, t, E)
                if pa is None or pb is None:
                    continue
                rows.append({"event": a.event_id, "split": spl[a.event_id], "cat": cat[a.event_id], "pe": pa[0], "pl": pb[0],
                             "ye": self.y[a.cid], "yl": self.y[b.cid], "age": max(pa[1], pb[1])})
            self.notes[f"nested_{hz}"] = {"pairs_with_prices": len(rows),
                                          "share_inverted_p_early_gt_p_later": float(np.mean([r["pe"] > r["pl"] for r in rows])) if rows else None,
                                          "share_nesting_fails_ex_post_y_early_1_y_later_0": float(np.mean([(r["ye"] == 1 and r["yl"] == 0) for r in rows])) if rows else None}
            for thr in (0.02, 0.05):
                for hs in (0.0, 0.01):
                    res = {}
                    for s in SPLITS:
                        rr = [r for r in rows if r["split"] == s and r["pe"] - r["pl"] > thr]
                        if len(rr) < 5:
                            res[s] = {"diff_n_clusters": 0, "n_signals": len(rr)}
                            continue
                        rate = np.array([self._rate(r["cat"]) for r in rr])
                        pe, pl_, ye, yl = (np.array([r[k] for r in rr]) for k in ("pe", "pl", "ye", "yl"))
                        # buy YES of the LATER contract and NO of the EARLIER one: payoff >= 1 if nesting holds
                        cost = (pl_ + hs + rate * pl_ * (1 - pl_)) + ((1 - pe) + hs + rate * pe * (1 - pe))
                        pnl = yl + (1 - ye) - cost
                        sm = ratio_summary(pnl, np.ones(len(rr)), [r["event"] for r in rr], self.B, 2)
                        res[s] = {"diff_n_clusters": sm["n_clusters"], "diff_est": sm["est"], "diff_lo": sm["lo"],
                                  "diff_hi": sm["hi"], "diff_p": sm["p"], "n_signals": len(rr),
                                  "nesting_failed_ex_post": float(np.mean((ye == 1) & (yl == 0))),
                                  "classification": "THEORETICAL: no synchronized quotes; resolution rules of the two contracts may differ"}
                    n_dev = res["development"].get("diff_n_clusters", 0)
                    self.records.append({"experiment_id": f"K|nested|{hz}|gap{thr}|hs{hs}", "family": "K_consistency",
                                         "hypothesis": f"Nested 'by date' pairs at {hz} with inversion above {thr}: the long-later/short-earlier package earns a positive net P&L",
                                         "params": {"horizon": hz, "min_inversion": thr, "half_spread": hs}, "results": res,
                                         "status": "executed" if n_dev >= 20 else "insufficient_clusters", "min_clusters": 20})

    def run(self) -> dict:
        self.run_exhaustive()
        self.run_nested()
        for s in SPLITS:
            ids, ps = [], []
            for r in self.records:
                p = (r["results"].get(s) or {}).get("diff_p")
                if r["status"] == "executed" and p is not None and np.isfinite(p):
                    ids.append(r["experiment_id"]), ps.append(p)
            q = dict(zip(ids, benjamini_hochberg(np.array(ps)).tolist())) if ps else {}
            for r in self.records:
                r.setdefault("q", {})[s] = q.get(r["experiment_id"])
        return {"records": self.records, "notes": self.notes,
                "labels": "every observation is THEORETICAL; none is executable; none is risk-free",
                "not_testable": {"cross_venue_equivalents": "no second venue is on the read-only allowlist",
                                 "complement_identity": "NO price is defined as 1 - YES price in dataset A; verified by a separate live check"},
                "costs_not_modelled": ["available quantity", "partial execution", "timing gaps beyond price age", "capital lock-up",
                                       "counterparty and platform risk", "settlement-rule differences between look-alike contracts"]}
