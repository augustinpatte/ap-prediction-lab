"""Wallet accounting: executions, wallet fills, native token positions, cash flows, point-in-time performance and
history completeness. Pure functions over normalized rows; no network.

CONVENTION (explicit, used everywhere):
  * Average-cost method per (wallet, native token). A BUY adds shares at price p (cost basis += size * p).
    A SELL removes shares at the current average cost; realized P&L = size * (p - avg_cost).
  * Settlement: a token worth 1 (winner) or 0 (loser) closes the remaining position at that value.
  * SPLIT / MERGE (from /v2/activity): a split of s dollars adds s shares to BOTH tokens at $0.50 basis each; a merge
    removes s shares of both at average cost and returns s dollars. They are flagged: a wallet that splits or merges
    is probably providing liquidity, which weakens any reading of its P&L as forecasting skill.
  * Fees: Polymarket charges taker fees only (docs). Fee = size * rate * p * (1 - p) is recomputed, never read from the
    feed. Makers pay 0 (docs). ASSUMPTION: rates by category as in config; effective dates unknown.
  * STARTING INVENTORY IS UNKNOWN. A SELL for more than the observed inventory is recorded as `short_beyond_observed`
    (shares the wallet must have held before the window): that realized P&L is NOT computable and is excluded, and
    the wallet is flagged incomplete.
  * Never reported: exact total wallet ROI. The capital base, external transfers and starting inventory are unknown.
    Reported instead: observed partial-sample P&L, observed deployed cost, and the return ON OBSERVED COST, each
    labelled as a partial-sample quantity, next to a completeness score.
Four quantities are kept apart: (1) reconstructed accounting P&L, (2) observed partial-sample P&L (flagged
incomplete), (3) probability-adjusted forecasting skill (computed in skill.py), (4) history-completeness confidence.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

import polars as pl

TAKER, MAKER = "taker", "maker"


def assign_roles(all_rows: list[dict], taker_rows: list[dict]) -> list[dict]:
    """Label every row of the all-rows feed as taker or maker. The taker-only feed is an exact sub-multiset of it
    (verified live). The API exposes NO role field and NO per-fill id, so the role is recovered by multiset matching
    on (tx, wallet, side, token, size, price, timestamp). Identical rows in one transaction are interchangeable and are
    counted, never merged. Rows that cannot be matched stay `maker`; `unmatched_taker_rows` reports the failures."""
    key = lambda r: (r["transaction_hash"], r["proxy_wallet"], r["side"], r["token_id"], r["size"], r["price"], r["timestamp"])
    pending = Counter(key(r) for r in taker_rows)
    total = Counter(key(r) for r in all_rows)
    taker_n = Counter(key(r) for r in taker_rows)
    out = []
    for r in all_rows:
        k = key(r)
        # `role_source` states that the role is INFERRED, never observed (the API has no role field). `role_ambiguous` marks rows
        # whose identical twins exist in both roles: which twin is the taker cannot be known, only how many there are.
        amb = bool(taker_n.get(k, 0) > 0 and total[k] > taker_n[k])
        if pending.get(k, 0) > 0:
            pending[k] -= 1
            out.append({**r, "role": TAKER, "role_source": "inferred_taker_only_feed_multiset", "role_ambiguous": amb})
        else:
            out.append({**r, "role": MAKER, "role_source": "inferred_not_in_taker_only_feed", "role_ambiguous": amb})
    leftover = sum(v for v in pending.values() if v > 0)
    if out:
        out[0]["_unmatched_taker_rows"] = leftover
    return out


def reconcile_transactions(rows: list[dict]) -> dict:
    """Per-transaction balance check on role-labelled rows. For each tx, the taker's shares per token must equal the
    maker shares that complete it, either directly (same token, opposite side) or through complementary matching
    (minting or merging: the other token, same side). Returns counts, never raises."""
    by_tx = defaultdict(list)
    for r in rows:
        by_tx[r["transaction_hash"]].append(r)
    n_ok = n_bad = n_multi = 0
    worst = 0.0
    for tx, rs in by_tx.items():
        takers = [r for r in rs if r["role"] == TAKER]
        if len(takers) != 1:
            n_multi += 1
            continue
        t = takers[0]
        direct = sum(r["size"] for r in rs if r["role"] == MAKER and r["token_id"] == t["token_id"] and r["side"] != t["side"])
        comp = sum(r["size"] for r in rs if r["role"] == MAKER and r["token_id"] != t["token_id"] and r["side"] == t["side"])
        err = abs(direct + comp - t["size"]) / max(t["size"], 1e-9)
        worst = max(worst, err)
        if err < 1e-3:
            n_ok += 1
        else:
            n_bad += 1
    return {"transactions": len(by_tx), "balanced": n_ok, "unbalanced": n_bad, "not_exactly_one_taker": n_multi,
            "worst_relative_error": worst}


def unique_executions(rows: list[dict]) -> pl.DataFrame:
    """One row per execution = the taker row. Volume is counted ONCE (maker rows are the other side of the same trade)."""
    t = [r for r in rows if r["role"] == TAKER]
    return pl.DataFrame({"tx": [r["transaction_hash"] for r in t], "token_id": [r["token_id"] for r in t],
                         "condition_id": [r["condition_id"] for r in t], "taker": [r["proxy_wallet"] for r in t],
                         "side": [r["side"] for r in t], "size": [float(r["size"]) for r in t],
                         "price": [float(r["price"]) for r in t], "ts": [int(r["timestamp"]) for r in t]},
                        schema={"tx": pl.Utf8, "token_id": pl.Utf8, "condition_id": pl.Utf8, "taker": pl.Utf8,
                                "side": pl.Utf8, "size": pl.Float64, "price": pl.Float64, "ts": pl.Int64})


def wallet_fills(rows: list[dict]) -> pl.DataFrame:
    return pl.DataFrame({"wallet": [r["proxy_wallet"] for r in rows], "role": [r["role"] for r in rows],
                         "tx": [r["transaction_hash"] for r in rows], "token_id": [r["token_id"] for r in rows],
                         "condition_id": [r["condition_id"] for r in rows], "side": [r["side"] for r in rows],
                         "size": [float(r["size"]) for r in rows], "price": [float(r["price"]) for r in rows],
                         "ts": [int(r["timestamp"]) for r in rows]},
                        schema={"wallet": pl.Utf8, "role": pl.Utf8, "tx": pl.Utf8, "token_id": pl.Utf8, "condition_id": pl.Utf8,
                                "side": pl.Utf8, "size": pl.Float64, "price": pl.Float64, "ts": pl.Int64})


@dataclass
class TokenPosition:
    shares: float = 0.0
    cost: float = 0.0                      # cost basis of the shares currently held
    realized: float = 0.0
    bought_cost: float = 0.0               # cumulative cost of all observed buys (deployed cost)
    short_beyond_observed: float = 0.0     # shares sold that were not in observed inventory
    events: list = field(default_factory=list)


def _order_key(tie_order: str):
    """Fills carry a one-second timestamp: several fills of one token can share it and the true order is unknowable. `tx` (V3
    behaviour) orders ties by transaction hash, which is arbitrary. `buys_first` and `sells_first` are the two extreme readings;
    replay_bounds() runs both so that an order-dependent result is reported as an interval, not as a number."""
    side_rank = {"buys_first": {"BUY": 0, "SELL": 1}, "sells_first": {"SELL": 0, "BUY": 1}}.get(tie_order)
    if side_rank is None:
        return lambda r: (r["ts"], r.get("tx", ""))
    return lambda r: (r["ts"], side_rank.get(r["side"], 2), r.get("tx", ""))


def replay_bounds(fills: list[dict], **kw) -> dict:
    """Realized P&L under the two extreme tie orders. `width` > 0 means the result depends on an order the source cannot establish."""
    a = replay(fills, tie_order="buys_first", **kw)
    b = replay(fills, tie_order="sells_first", **kw)
    groups = Counter((f["token_id"], f["ts"]) for f in fills)
    sides = defaultdict(set)
    for f in fills:
        sides[(f["token_id"], f["ts"])].add(f["side"])
    amb = sum(1 for g, n in groups.items() if n > 1 and len(sides[g]) > 1)
    lo, hi = sorted((a["realized_pnl_observed"], b["realized_pnl_observed"]))
    return {"realized_low": lo, "realized_high": hi, "width": hi - lo, "ambiguous_token_second_groups": amb,
            "short_beyond_observed_buys_first": a["short_beyond_observed_shares"], "short_beyond_observed_sells_first": b["short_beyond_observed_shares"]}


def replay(fills: list[dict], settlements: dict[str, float] | None = None, fee_rate: float = 0.05,
           until_ts: int | None = None, resolved_ts: dict[str, int] | None = None, tie_order: str = "tx") -> dict:
    """Replay ONE wallet's fills in time order. `fills` need token_id, side, size, price, ts, role, condition_id.
    settlements: token_id -> payout (1.0 or 0.0). Only settlements with resolved_ts < until_ts are applied when
    until_ts is given (point-in-time). Fills at or after until_ts are ignored. Returns per-token positions and totals."""
    pos: dict[str, TokenPosition] = defaultdict(TokenPosition)
    fees = 0.0
    for f in sorted(fills, key=_order_key(tie_order)):
        if until_ts is not None and f["ts"] >= until_ts:
            continue
        p = pos[f["token_id"]]
        s, px = float(f["size"]), float(f["price"])
        if f.get("role") == TAKER:
            fees += s * fee_rate * px * (1 - px)
        if f["side"] == "BUY":
            p.shares += s
            p.cost += s * px
            p.bought_cost += s * px
        else:
            held = min(s, p.shares)
            if s > p.shares + 1e-9:
                p.short_beyond_observed += s - p.shares
            if held > 0:
                avg = p.cost / p.shares
                p.realized += held * (px - avg)
                p.cost -= held * avg
                p.shares -= held
    total_realized = settled_pnl = 0.0
    for tok, p in pos.items():
        if settlements and tok in settlements and p.shares > 1e-9:
            rts = (resolved_ts or {}).get(tok)
            if until_ts is None or (rts is not None and rts < until_ts):
                p.realized += p.shares * settlements[tok] - p.cost
                settled_pnl += p.shares * settlements[tok] - p.cost
                p.shares, p.cost = 0.0, 0.0
        total_realized += p.realized
    short = sum(p.short_beyond_observed for p in pos.values())
    deployed = sum(p.bought_cost for p in pos.values())
    return {"positions": dict(pos), "realized_pnl_observed": total_realized, "fees_taker": fees, "deployed_cost_observed": deployed,
            "short_beyond_observed_shares": short, "open_cost": sum(p.cost for p in pos.values()),
            "n_tokens": len(pos)}


def completeness(fills: list[dict], truncated: bool, replay_result: dict, uses_split_merge: bool) -> dict:
    """Confidence that the observed history is the whole story, 0 to 1. A heuristic score with the parts shown:
    it is a label for the reader, not a probability."""
    n = len(fills)
    makers = sum(1 for f in fills if f.get("role") == MAKER)
    parts = {"not_truncated": 0.0 if truncated else 1.0,
             "inventory_consistent": 0.0 if replay_result["short_beyond_observed_shares"] > 1e-6 else 1.0,
             "no_split_merge": 0.0 if uses_split_merge else 1.0,
             "maker_rows_present": 1.0 if (n and makers > 0) else 0.0}
    return {"score": sum(parts.values()) / len(parts), "parts": parts, "n_fills": n}
