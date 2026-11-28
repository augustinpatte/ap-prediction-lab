"""Order-book normalization, validation and a descriptive quality sample (V3.1).

PURPOSE: establish what live public books look like and whether the V3 spread numbers (about 22 to 25 cents median
half-spread in intermediate probability bands) are genuine, a selection artefact or a processing error.

normalize_book() never trusts list order and never silently repairs anything: it sorts a COPY, and reports every defect it
sees as a flag (duplicate price levels, off-tick prices, non-positive sizes, prices outside (0,1), crossed, locked, one-sided,
empty, timestamp unit). The raw payload is kept by the caller so that disagreement is preserved rather than resolved.

SAMPLING (the sample is DESCRIPTIVE; selection never sees outcomes, profit or later prices):
  pool    open events per Gamma tag slice (most active, middle, least active by volume24hr), markets that have an order book
          and accept orders;
  strata  activity band (volume24hr: 0, up to 1k, up to 50k, above) x price band (outcome 0 price: 5 bands), up to K markets per cell,
          chosen by sha256(seed:conditionId) rank;
  both outcome tokens of every sampled market are fetched.
LIMITS (also written into the output): one collection time window per run (time-of-day coverage requires several runs); the pool
is capped per tag slice so rare cells may be small; activity bands use Gamma's own 24 h volume, whose definition is not verified.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

import numpy as np

from ..config import Config
from ..ingestion.http import ReadOnlyClient

GAMMA, CLOB = "https://gamma-api.polymarket.com", "https://clob.polymarket.com"
ACTIVITY_BANDS = [(0.0, 0.0), (0.0, 1_000.0), (1_000.0, 50_000.0), (50_000.0, float("inf"))]
PRICE_BANDS = [(0.0, 0.15), (0.15, 0.35), (0.35, 0.65), (0.65, 0.85), (0.85, 1.0000001)]
TAGS = ["sports", "crypto", "weather", "politics", "geopolitics", "economy", "finance", "tech", "pop-culture"]


def rank(seed: int, key: str) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def normalize_book(raw: dict, recv_ms: int | None = None) -> dict:
    """Normalized view plus defect flags of one /book payload. Pure function."""
    def levels(side):
        out = []
        for x in raw.get(side) or []:
            p, s = _f(x.get("price")), _f(x.get("size"))
            out.append((p, s))
        return out
    bids, asks = levels("bids"), levels("asks")
    flags = Counter()
    tick = _f(raw.get("tick_size"))
    for side, ls in (("bid", bids), ("ask", asks)):
        prices = [p for p, _ in ls if p is not None]
        if len(prices) != len(set(prices)):
            flags[f"duplicate_{side}_price_levels"] += 1
        if any(p is None or s is None for p, s in ls):
            flags[f"unparseable_{side}_level"] += 1
        if any(p is not None and not (0.0 < p < 1.0) for p, _ in ls):
            flags[f"{side}_price_outside_open_unit_interval"] += 1
        if any(s is not None and s <= 0 for _, s in ls):
            flags[f"{side}_nonpositive_size"] += 1
        if tick and tick > 0 and any(p is not None and abs(p / tick - round(p / tick)) > 1e-6 for p in prices):
            flags[f"{side}_price_off_tick"] += 1
    bids = sorted([(p, s) for p, s in bids if p is not None and s is not None], key=lambda t: -t[0])
    asks = sorted([(p, s) for p, s in asks if p is not None and s is not None], key=lambda t: t[0])
    raw_bid_order = [_f(x.get("price")) for x in raw.get("bids") or []]
    raw_ask_order = [_f(x.get("price")) for x in raw.get("asks") or []]
    order = {"bids_ascending": raw_bid_order == sorted(raw_bid_order) and len(raw_bid_order) > 1,
             "asks_descending": raw_ask_order == sorted(raw_ask_order, reverse=True) and len(raw_ask_order) > 1}
    bb, ba = (bids[0][0] if bids else None), (asks[0][0] if asks else None)
    two = bb is not None and ba is not None
    crossed, locked = bool(two and bb > ba + 1e-12), bool(two and abs(bb - ba) <= 1e-12)
    ts = raw.get("timestamp")
    ts_ms = int(ts) if ts not in (None, "") else None
    unit = None
    if ts_ms is not None:
        unit = "ms" if ts_ms > 10 ** 11 else "s" if ts_ms > 10 ** 8 else "unknown"
    return {"best_bid": bb, "best_ask": ba, "bids": bids, "asks": asks, "two_sided": bool(two and not crossed),
            "crossed": crossed, "locked": locked, "empty": not bids and not asks, "one_sided": bool((bids == []) != (asks == [])),
            "spread": (ba - bb) if two else None, "mid": ((ba + bb) / 2) if two else None, "tick": tick,
            "min_order_size": _f(raw.get("min_order_size")), "last_trade_price": _f(raw.get("last_trade_price")),
            "srv_ts_raw": ts_ms, "srv_ts_unit": unit, "age_ms": (recv_ms - ts_ms) if (recv_ms and ts_ms and unit == "ms") else None,
            "hash": raw.get("hash"), "neg_risk": raw.get("neg_risk"), "flags": dict(flags), "raw_order": order,
            "n_bid_levels": len(bids), "n_ask_levels": len(asks)}


def content_hash(nb: dict) -> str:
    """Hash of the NORMALIZED levels (our own, independent of the exchange's `hash` field)."""
    return hashlib.sha256(json.dumps([nb["bids"], nb["asks"]], sort_keys=True).encode()).hexdigest()[:20]


def complement_check(a: dict, b: dict, tick: float) -> dict:
    """Books of outcome 0 (a) and outcome 1 (b) of ONE market. Mirror law: ask_a ~ 1 - bid_b and bid_a ~ 1 - ask_b.
    Differences are reported in ticks; nothing is assumed to hold."""
    out = {"comparable": False}
    if not (a["best_ask"] is not None and b["best_bid"] is not None and a["best_bid"] is not None and b["best_ask"] is not None):
        return out
    tick = tick or 0.01
    d_ask = (a["best_ask"] - (1.0 - b["best_bid"])) / tick
    d_bid = (a["best_bid"] - (1.0 - b["best_ask"])) / tick
    return {"comparable": True, "ask_a_minus_mirror_ticks": d_ask, "bid_a_minus_mirror_ticks": d_bid,
            "within_one_tick": abs(d_ask) <= 1 + 1e-9 and abs(d_bid) <= 1 + 1e-9,
            "exact": abs(d_ask) < 1e-6 and abs(d_bid) < 1e-6}


def depth_within(levels: list, touch: float | None, side: str, c: float) -> float:
    if touch is None:
        return 0.0
    return float(sum(s for p, s in levels if (touch - p <= c + 1e-9 if side == "bid" else p - touch <= c + 1e-9)))


# ---- pool and sampling -------------------------------------------------------------------------------------------------

def category_of(tag_slugs: list[str], rule: list) -> str:
    tags = set(tag_slugs)
    for key, cat in rule:
        if key == "*" or key in tags:
            return cat
    return "other"


def activity_band(v: float) -> int:
    if not v or v <= 0:
        return 0
    return 1 if v <= 1_000 else 2 if v <= 50_000 else 3


def price_band(p: float) -> int | None:
    for i, (lo, hi) in enumerate(PRICE_BANDS):
        if lo <= p < hi:
            return i
    return None


def build_pool(client: ReadOnlyClient, cat_rule: list, per_slice: int = 15, tags: list[str] = TAGS, progress=print) -> dict:
    pool: dict[str, dict] = {}
    n_events = 0
    for tag in tags:
        for label, offset, asc in (("top", 0, "false"), ("middle", 45, "false"), ("bottom", 0, "true")):
            try:
                evs = client.get_json(f"{GAMMA}/events", {"closed": "false", "active": "true", "limit": per_slice, "offset": offset,
                                                          "tag_slug": tag, "order": "volume24hr", "ascending": asc})
            except Exception as e:                                           # noqa: BLE001 - recorded, sample continues
                progress(f"pool {tag}/{label}: {str(e)[:80]}")
                continue
            for e in evs:
                n_events += 1
                tags_e = [t.get("slug") for t in (e.get("tags") or []) if t.get("slug")]
                for m in e.get("markets") or []:
                    try:
                        toks = json.loads(m["clobTokenIds"]) if isinstance(m.get("clobTokenIds"), str) else m.get("clobTokenIds")
                        prices = [float(x) for x in (json.loads(m["outcomePrices"]) if isinstance(m.get("outcomePrices"), str) else m["outcomePrices"])]
                    except (KeyError, ValueError, TypeError):
                        continue
                    if not (m.get("enableOrderBook") and m.get("acceptingOrders") and m.get("conditionId") and toks and len(toks) == 2 and len(prices) == 2):
                        continue
                    created = m.get("createdAt") or m.get("startDate")
                    age_days = None
                    if created:
                        age_days = (datetime.now(timezone.utc) - datetime.fromisoformat(str(created).replace("Z", "+00:00"))).total_seconds() / 86400
                    pool.setdefault(m["conditionId"], {
                        "condition_id": m["conditionId"], "event_id": str(e.get("id")), "category": category_of(tags_e, cat_rule), "slice": f"{tag}/{label}",
                        "tokens": [str(toks[0]), str(toks[1])], "gamma_price0": prices[0], "volume24hr": float(m.get("volume24hr") or 0.0),
                        "liquidity": float(m.get("liquidityNum") or 0.0), "age_days": age_days, "tick": m.get("orderPriceMinTickSize"),
                        "min_size": m.get("orderMinSize"), "neg_risk": bool(m.get("negRisk")), "fee_type": m.get("feeType"),
                        "gamma_best_bid": m.get("bestBid"), "gamma_best_ask": m.get("bestAsk"), "gamma_spread": m.get("spread"),
                        "gamma_last_trade": m.get("lastTradePrice"), "accepting_ts": m.get("acceptingOrdersTimestamp"), "version": m.get("version")})
    return {"markets": pool, "events_read": n_events}


def stratified_sample(pool: dict, seed: int, per_cell: int = 10) -> list[dict]:
    cells = defaultdict(list)
    for m in pool.values():
        pb = price_band(m["gamma_price0"])
        if pb is None:
            continue
        cells[(activity_band(m["volume24hr"]), pb)].append(m)
    out = []
    for key in sorted(cells):
        c = sorted(cells[key], key=lambda m: rank(seed, m["condition_id"]))
        out += [{**m, "stratum": {"activity": key[0], "price_band": key[1], "cell_pool": len(c)}} for m in c[:per_cell]]
    return out


def collect(client: ReadOnlyClient, sample: list[dict], quote_subset: int = 60, seed: int = 0, progress=print) -> list[dict]:
    recs = []
    sub = {m["condition_id"] for m in sorted(sample, key=lambda m: rank(seed + 1, m["condition_id"]))[:quote_subset]}
    for i, m in enumerate(sample):
        r = {"market": m, "books": {}, "collected_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        for k, tok in enumerate(m["tokens"]):
            t0 = time.time_ns() // 1_000_000
            try:
                raw = client.get_json(f"{CLOB}/book", {"token_id": tok})
            except Exception as e:                                           # noqa: BLE001
                r["books"][k] = {"error": str(e)[:100]}
                continue
            t1 = time.time_ns() // 1_000_000
            nb = normalize_book(raw, t1)
            nb["content_hash"] = content_hash(nb)
            nb["send_ms"], nb["recv_ms"] = t0, t1
            r["books"][k] = nb
        if m["condition_id"] in sub:
            tok = m["tokens"][0]
            q = {}
            for name, path, params in (("midpoint", "/midpoint", {"token_id": tok}), ("spread", "/spread", {"token_id": tok}),
                                       ("price_BUY", "/price", {"token_id": tok, "side": "BUY"}), ("price_SELL", "/price", {"token_id": tok, "side": "SELL"}),
                                       ("last_trade", "/last-trade-price", {"token_id": tok}), ("tick_size", "/tick-size", {"token_id": tok})):
                try:
                    q[name] = client.get_json(f"{CLOB}{path}", params)
                except Exception as e:                                       # noqa: BLE001
                    q[name] = {"error": str(e)[:80]}
            try:
                h = client.get_json(f"{CLOB}/prices-history", {"market": tok, "interval": "1d", "fidelity": 1})
                pts = h.get("history", []) if isinstance(h, dict) else []
                q["history_tail"] = [[int(p["t"]), float(p["p"])] for p in pts[-3:]]
                q["history_n"] = len(pts)
            except Exception as e:                                           # noqa: BLE001
                q["history_tail"], q["history_error"] = [], str(e)[:80]
            q["fetched_ms"] = time.time_ns() // 1_000_000
            r["quotes"] = q
        recs.append(r)
        if (i + 1) % 40 == 0:
            progress(f"books {i + 1}/{len(sample)} MB={client.bytes_downloaded / 1e6:.1f}")
    return recs


# ---- analysis ----------------------------------------------------------------------------------------------------------

def _q(x, qs=(0.1, 0.25, 0.5, 0.75, 0.9)):
    return {str(q): float(np.quantile(x, q)) for q in qs} if len(x) else None


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def analyze(recs: list[dict]) -> dict:
    out = {"n_markets_sampled": len(recs)}
    flags, units, orders = Counter(), Counter(), Counter()
    mk = []                            # market-level rows for token 0
    comp, depth_cmp, ages = [], [], []
    stale = []
    for r in recs:
        m, b = r["market"], r["books"]
        b0, b1 = b.get(0), b.get(1)
        for nb in (b0, b1):
            if not nb or "error" in nb:
                flags["book_error_or_missing"] += 1
                continue
            for k, v in nb["flags"].items():
                flags[k] += v
            flags["crossed"] += nb["crossed"]
            flags["locked"] += nb["locked"]
            flags["empty"] += nb["empty"]
            flags["one_sided"] += nb["one_sided"]
            units[nb["srv_ts_unit"]] += 1
            orders["bids_ascending" if nb["raw_order"]["bids_ascending"] else "bids_other"] += 1
            orders["asks_descending" if nb["raw_order"]["asks_descending"] else "asks_other"] += 1
            if nb["age_ms"] is not None:
                ages.append(nb["age_ms"])
        if b0 and "error" not in b0:
            row = {"cid": m["condition_id"], "event": m["event_id"], "cat": m["category"], "act": m["stratum"]["activity"],
                   "pb": m["stratum"]["price_band"], "age_days": m["age_days"], "two": b0["two_sided"], "spread": b0["spread"], "mid": b0["mid"],
                   "bb": b0["best_bid"], "ba": b0["best_ask"], "tick": b0["tick"], "hour": int(r["collected_utc"][11:13]),
                   "gamma_bb": _num(m["gamma_best_bid"]), "gamma_ba": _num(m["gamma_best_ask"]), "gamma_spread": _num(m["gamma_spread"]),
                   "d1": min(depth_within(b0["asks"], b0["best_ask"], "ask", 0.01), depth_within(b0["bids"], b0["best_bid"], "bid", 0.01)) if b0["two_sided"] else None,
                   "vol24": m["volume24hr"]}
            mk.append(row)
        if b0 and b1 and "error" not in b0 and "error" not in b1:
            c = complement_check(b0, b1, b0["tick"])
            comp.append(c)
            if c["comparable"]:
                a_ask_c = depth_within(b0["asks"], b0["best_ask"], "ask", 0.05)
                b_bid_c = depth_within(b1["bids"], b1["best_bid"], "bid", 0.05)
                depth_cmp.append({"ask0_5c": a_ask_c, "mirror_bid1_5c": b_bid_c})
    two = [x for x in mk if x["two"]]
    sp = np.array([x["spread"] for x in two])
    out["flags_over_all_books"] = dict(flags)
    out["timestamp_units"] = dict(units)
    out["raw_list_order_observed"] = dict(orders)
    out["book_age_ms_vs_local_receipt"] = _q(ages, (0.5, 0.9, 0.99)) if ages else None
    out["market_level"] = {"n_markets": len(mk), "n_events": len({x["event"] for x in mk}), "n_tokens": 2 * len(mk),
                           "n_two_sided": len(two), "share_two_sided": len(two) / max(len(mk), 1),
                           "share_spread_above_0.10_of_two_sided": float((sp > 0.10).mean()) if len(sp) else None,
                           "half_spread_quantiles": _q(sp / 2) if len(sp) else None,
                           "collection_utc_hours": sorted({x["hour"] for x in mk}), "categories": dict(Counter(x["cat"] for x in mk)),
                           "market_age_days_quantiles": _q([x["age_days"] for x in mk if x["age_days"] is not None])}
    # stratified descriptions (market is the unit; each row is one market)
    def group(keyf, names):
        res = {}
        for k in sorted({keyf(x) for x in two}):
            g = np.array([x["spread"] for x in two if keyf(x) == k]) / 2
            res[names(k)] = {"n_markets": int(len(g)), "half_spread_median": float(np.median(g)), "half_spread_p25": float(np.percentile(g, 25)),
                             "half_spread_p75": float(np.percentile(g, 75)), "share_half_spread_above_0.05": float((g > 0.05).mean())}
        return res
    out["by_activity_band"] = group(lambda x: x["act"], lambda k: ["vol24=0", "vol24<=1k", "vol24<=50k", "vol24>50k"][k])
    out["by_price_band_of_outcome0"] = group(lambda x: x["pb"], lambda k: f"{PRICE_BANDS[k][0]:.2f}-{min(PRICE_BANDS[k][1], 1.0):.2f}")
    out["by_category"] = group(lambda x: x["cat"], lambda k: k)
    # folded mid bands (as in the V3 execution-quality statistics)
    fold = lambda p: min(p, 1 - p)
    bands = [(0.0, 0.10), (0.10, 0.25), (0.25, 0.40), (0.40, 0.5000001)]
    out["by_folded_mid_band"] = {}
    for lo, hi in bands:
        g = np.array([x["spread"] for x in two if lo <= fold(x["mid"]) < hi]) / 2
        if len(g):
            out["by_folded_mid_band"][f"{lo:.2f}-{min(hi, .5):.2f}"] = {"n_markets": int(len(g)), "half_spread_median": float(np.median(g)),
                                                                          "half_spread_p25": float(np.percentile(g, 25)), "half_spread_p75": float(np.percentile(g, 75))}
    # versus Gamma metadata
    g_cmp = [x for x in mk if x["bb"] is not None and x["gamma_bb"] is not None and x["ba"] is not None and x["gamma_ba"] is not None]
    d_bb = np.array([x["gamma_bb"] - x["bb"] for x in g_cmp])
    d_ba = np.array([x["gamma_ba"] - x["ba"] for x in g_cmp])
    out["clob_vs_gamma_metadata"] = {"n_comparable": len(g_cmp), "share_bid_equal": float((np.abs(d_bb) < 1e-9).mean()) if len(g_cmp) else None,
                                     "share_ask_equal": float((np.abs(d_ba) < 1e-9).mean()) if len(g_cmp) else None,
                                     "abs_diff_bid_quantiles": _q(np.abs(d_bb)) if len(g_cmp) else None, "abs_diff_ask_quantiles": _q(np.abs(d_ba)) if len(g_cmp) else None,
                                     "share_either_differs_by_more_than_one_tick": float(np.mean([(abs(a) > x["tick"] + 1e-9) or (abs(b) > x["tick"] + 1e-9) for a, b, x in zip(d_bb, d_ba, g_cmp)])) if len(g_cmp) else None,
                                     "note": "Gamma fields are a separately computed snapshot at a different instant; disagreement is preserved, never resolved in favour of either source"}
    cc = [c for c in comp if c["comparable"]]
    out["complement_consistency"] = {"n_pairs": len(comp), "n_comparable_two_sided_both": len(cc),
                                     "share_exact": float(np.mean([c["exact"] for c in cc])) if cc else None,
                                     "share_within_one_tick": float(np.mean([c["within_one_tick"] for c in cc])) if cc else None,
                                     "abs_diff_ticks_quantiles": _q([max(abs(c["ask_a_minus_mirror_ticks"]), abs(c["bid_a_minus_mirror_ticks"])) for c in cc]) if cc else None}
    ratio = [d["ask0_5c"] / d["mirror_bid1_5c"] for d in depth_cmp if d["mirror_bid1_5c"] > 0]
    out["depth_complement_reconstruction"] = {"n": len(ratio), "ratio_ask0_over_mirror_bid1_within_5c_quantiles": _q(ratio) if ratio else None,
                                              "note": "ratio 1 means the ask ladder of token 0 equals the mirrored bid ladder of token 1 within 5 cents of the touch"}
    # other public quote endpoints (subset)
    qs = [r for r in recs if r.get("quotes") and r["books"].get(0) and "error" not in r["books"][0]]
    def eq(a, b, tol=1e-9):
        return a is not None and b is not None and abs(a - b) <= tol
    mid_c, spr_c, buy_c, sell_c, lt_c, hist_c = [], [], [], [], [], []
    for r in qs:
        b0, q = r["books"][0], r["quotes"]
        mid_e = _num((q.get("midpoint") or {}).get("mid", (q.get("midpoint") or {}).get("mid_price")))
        spr_e = _num((q.get("spread") or {}).get("spread"))
        buy_e = _num((q.get("price_BUY") or {}).get("price"))
        sell_e = _num((q.get("price_SELL") or {}).get("price"))
        lt_e = _num((q.get("last_trade") or {}).get("price"))
        if b0["two_sided"]:
            mid_c.append(eq(mid_e, b0["mid"], 5e-4))
            spr_c.append(eq(spr_e, b0["spread"], 5e-4))
            buy_c.append(("bid", eq(buy_e, b0["best_bid"], 1e-9), "ask", eq(buy_e, b0["best_ask"], 1e-9)))
            sell_c.append(("bid", eq(sell_e, b0["best_bid"], 1e-9), "ask", eq(sell_e, b0["best_ask"], 1e-9)))
        lt_c.append(eq(lt_e, b0["last_trade_price"], 5e-4))
        tail = q.get("history_tail") or []
        if tail and b0["two_sided"]:
            p_last = tail[-1][1]
            disp = b0["mid"] if b0["spread"] <= 0.10 + 1e-9 else b0["last_trade_price"]
            hist_c.append({"p": p_last, "mid": b0["mid"], "last_trade": b0["last_trade_price"], "displayed_rule": disp, "spread": b0["spread"],
                           "age_s": (q["fetched_ms"] / 1000.0 - tail[-1][0])})
    tol = 0.006
    def hit(key):
        return float(np.mean([abs(h["p"] - h[key]) <= tol for h in hist_c if h[key] is not None])) if hist_c else None
    wide = [h for h in hist_c if h["spread"] > 0.10 + 1e-9]
    out["other_quote_endpoints"] = {"n_markets_probed": len(qs),
                                    "midpoint_endpoint_equals_book_mid": float(np.mean(mid_c)) if mid_c else None,
                                    "spread_endpoint_equals_book_spread": float(np.mean(spr_c)) if spr_c else None,
                                    "price_BUY_equals_best_bid_share": float(np.mean([x[1] for x in buy_c])) if buy_c else None,
                                    "price_BUY_equals_best_ask_share": float(np.mean([x[3] for x in buy_c])) if buy_c else None,
                                    "price_SELL_equals_best_bid_share": float(np.mean([x[1] for x in sell_c])) if sell_c else None,
                                    "price_SELL_equals_best_ask_share": float(np.mean([x[3] for x in sell_c])) if sell_c else None,
                                    "last_trade_endpoint_equals_book_last_trade": float(np.mean(lt_c)) if lt_c else None}
    out["price_history_semantics_probe"] = {"n": len(hist_c), "tolerance_abs": tol, "last_point_equals_book_mid_share": hit("mid"),
                                            "last_point_equals_last_trade_share": hit("last_trade"), "last_point_equals_displayed_rule_share": hit("displayed_rule"),
                                            "n_with_spread_above_0.10": len(wide),
                                            "on_wide_spread_markets": {"equals_mid": float(np.mean([abs(h["p"] - h["mid"]) <= tol for h in wide])) if wide else None,
                                                                       "equals_last_trade": float(np.mean([abs(h["p"] - h["last_trade"]) <= tol for h in wide if h["last_trade"] is not None])) if wide else None},
                                            "last_point_age_s_quantiles": _q([h["age_s"] for h in hist_c]) if hist_c else None,
                                            "caveat": "last history point and book are different instants; a match is evidence for a rule, a mismatch may be timing"}
    out["limitations"] = ["single collection window per run: time-of-day coverage requires several runs",
                          "markets per stratum capped; rare cells small", "activity bands use Gamma volume24hr (definition unverified)",
                          "descriptive: no inference about profitability or execution of any strategy"]
    out["rows"] = [{k: x[k] for k in ("cat", "act", "pb", "two", "spread", "mid", "hour")} for x in mk]
    return out


def run_sample(cfg: Config, label: str, per_cell: int = 10, per_slice: int = 15, max_mb: float = 45.0, progress=print) -> dict:
    """Build the pool, draw the stratified sample, fetch both outcome books of every sampled market, analyse, store.
    Raw records go to data/derived/v31/orderbook_sample_<label>.json.gz (git-ignored), the analysis to ...analysis_<label>.json."""
    import gzip

    from ..ingestion.storage import DownloadLedger, write_json_atomic
    ledger = DownloadLedger(cfg.path("data", "download_ledger.json"))
    client = ReadOnlyClient(4)
    client.max_download_bytes = int(min(max_mb * 1e6, max(ledger.remaining(cfg.budgets.max_download_gb), 0)))
    rule = [list(x) for x in cfg.prereg_v2["sampling_A"]["category_rule"]]
    try:
        pool = build_pool(client, rule, per_slice=per_slice, progress=progress)
        sample = stratified_sample(pool["markets"], cfg.seed, per_cell)
        progress(f"pool {len(pool['markets'])} markets from {pool['events_read']} events; sample {len(sample)}; MB={client.bytes_downloaded / 1e6:.1f}")
        recs = collect(client, sample, seed=cfg.seed, progress=progress)
    finally:
        ledger.add(f"V3.1 orderbook sample {label}", client.bytes_downloaded, f"requests={client.requests_made}")
    d = cfg.path("data", "derived", "v31")
    d.mkdir(parents=True, exist_ok=True)
    with gzip.open(d / f"orderbook_sample_{label}.json.gz", "wt") as f:
        json.dump({"pool_size": len(pool["markets"]), "events_read": pool["events_read"], "records": recs}, f)
    an = analyze(recs)
    an.update({"label": label, "pool_size": len(pool["markets"]), "events_read": pool["events_read"], "bytes": client.bytes_downloaded,
               "requests": client.requests_made, "sampling": {"per_cell": per_cell, "per_slice": per_slice, "tags": TAGS, "seed": cfg.seed}})
    write_json_atomic(d / f"orderbook_analysis_{label}.json", an)
    return an


def rerun_saved(cfg: Config, source_label: str, label: str, max_mb: float = 8.0, progress=print) -> dict:
    """Collect the books of the SAME sampled markets again (a later time of day) without re-fetching the heavy event pool.
    The markets come from a previous run's saved sample; only /book, the quote endpoints and /prices-history are requested."""
    import gzip

    from ..ingestion.storage import DownloadLedger, write_json_atomic
    d = cfg.path("data", "derived", "v31")
    saved = json.load(gzip.open(d / f"orderbook_sample_{source_label}.json.gz", "rt"))
    sample = [r["market"] for r in saved["records"]]
    ledger = DownloadLedger(cfg.path("data", "download_ledger.json"))
    client = ReadOnlyClient(4)
    client.max_download_bytes = int(min(max_mb * 1e6, max(ledger.remaining(cfg.budgets.max_download_gb), 0)))
    try:
        recs = collect(client, sample, seed=cfg.seed, progress=progress)
    finally:
        ledger.add(f"V3.1 orderbook sample {label}", client.bytes_downloaded, f"requests={client.requests_made}; markets reused from {source_label}")
    with gzip.open(d / f"orderbook_sample_{label}.json.gz", "wt") as f:
        json.dump({"pool_size": saved["pool_size"], "events_read": saved["events_read"], "reused_from": source_label, "records": recs}, f)
    an = analyze(recs)
    an.update({"label": label, "pool_size": saved["pool_size"], "events_read": saved["events_read"], "bytes": client.bytes_downloaded,
               "requests": client.requests_made, "reused_markets_from": source_label})
    write_json_atomic(d / f"orderbook_analysis_{label}.json", an)
    return an
