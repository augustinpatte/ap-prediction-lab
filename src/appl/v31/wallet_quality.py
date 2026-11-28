"""Offline wallet accounting quality over the stored B2 sample (no network). Produces the numbers behind
wallet_accounting_quality.json and wallet_history_coverage.json. Wallet addresses are replaced by short hashes in every output."""
from __future__ import annotations

import glob
import gzip
import hashlib
import json
from collections import Counter, defaultdict

import numpy as np
import polars as pl

from ..config import Config
from ..wallet_accounting import ledger as L
from . import wallet_metrics as W


def tag(w: str) -> str:
    return "w" + hashlib.sha256(w.encode()).hexdigest()[:8]


def _load(f):
    return json.load(gzip.open(f, "rt"))


def wallet_rows(cfg: Config) -> list[dict]:
    d = cfg.path("data", "processed", "walletset")
    mk = pl.read_parquet(d / "markets.parquet", columns=["condition_id", "cluster_id"]) if "condition_id" in pl.read_parquet_schema(d / "markets.parquet") else None
    cond2ev = dict(zip(mk["condition_id"].to_list(), mk["cluster_id"].to_list())) if mk is not None else None
    out = []
    for f in sorted(glob.glob(str(cfg.path("data", "raw", "walletset_b2", "wallets", "*.json.gz")))):
        doc = _load(f)
        lab = L.assign_roles(doc["trades_all"], doc["trades_taker"]) if doc["trades_all"] else []
        fills = [{"token_id": r["token_id"], "side": r["side"], "size": r["size"], "price": r["price"], "ts": r["timestamp"], "role": r["role"],
                  "tx": r["transaction_hash"], "condition_id": r["condition_id"]} for r in lab]
        ts = [x["ts"] for x in fills]
        t0 = min(ts) if ts else None
        redeem = {a["token_id"]: 1.0 for a in doc["activity"] if a["type"] == "REDEEM" and a.get("token_id")}
        redeem_ts = {a["token_id"]: a["timestamp"] for a in doc["activity"] if a["type"] == "REDEEM" and a.get("token_id")}
        rp = L.replay(fills, settlements=redeem, resolved_ts=redeem_ts)
        bounds = L.replay_bounds(fills, settlements=redeem, resolved_ts=redeem_ts)
        # Variant B (INFERRED, a diagnostic of the dominant cause, not a better accounting): every token the API lists as a CLOSED
        # position that still holds replay shares and has no REDEEM row is assumed to have been settled worthless.
        closed_tokens = {p["token_id"] for p in doc["positions_closed"]}
        loser0 = {t: 0.0 for t in closed_tokens if t not in redeem}
        rp_b = L.replay(fills, settlements={**loser0, **redeem})
        cov = W.history_coverage(doc, cond2ev)
        win = {x["token_id"] for x in fills}
        inwin = [p for p in doc["positions_closed"] if t0 and p["first_entry_at"] and p["first_entry_at"] >= t0 and p["token_id"] in win]
        tok = W.token_position_reconciliation(rp["positions"], doc["positions_closed"], min_window_start=t0)
        rep_tok = {p["token_id"]: rp["positions"][p["token_id"]].realized for p in inwin if p["token_id"] in rp["positions"]}
        rep_tok_b = {p["token_id"]: rp_b["positions"][p["token_id"]].realized for p in inwin if p["token_id"] in rp_b["positions"]}
        # market level: sum tokens of one condition
        by_cond_api, by_cond_rep = defaultdict(float), defaultdict(float)
        for p in inwin:
            by_cond_api[p["condition_id"]] += float(p["realized_pnl"] or 0.0)
            by_cond_rep[p["condition_id"]] += rep_tok.get(p["token_id"], 0.0)
        out.append({"tag": tag(doc["wallet"]), "cov": cov, "tok": tok, "bounds": bounds, "n_fills": len(fills),
                    "maker_rows": sum(1 for r in lab if r["role"] == "maker"), "ambiguous_role_rows": sum(1 for r in lab if r.get("role_ambiguous")),
                    "short_beyond": rp["short_beyond_observed_shares"], "api_wallet": float(sum(p["realized_pnl"] or 0.0 for p in inwin)),
                    "rep_wallet": float(sum(rep_tok.values())), "rep_wallet_b": float(sum(rep_tok_b.values())),
                    "tok_rep_b": [rep_tok_b.get(p["token_id"], 0.0) for p in inwin], "n_inwin": len(inwin), "market_api": list(by_cond_api.values()),
                    "market_rep": [by_cond_rep[c] for c in by_cond_api], "tok_api": [float(p["realized_pnl"] or 0.0) for p in inwin],
                    "tok_rep": [rep_tok.get(p["token_id"], 0.0) for p in inwin], "complete": cov["history_complete"],
                    "split_merge": cov["split_merge_conversion_present"]})
    return out


def recon_sample(cfg: Config) -> dict:
    d = cfg.path("data", "raw", "walletset_b2", "recon")
    cids = sorted({p.name.split(".")[0] for p in d.glob("*.all.jsonl.gz")})
    tot = Counter()
    worst, amb_rows, dup_rows, twins = [], 0, 0, 0
    for c in cids:
        rd = lambda f: [json.loads(x) for x in gzip.open(f, "rt").read().splitlines() if x.strip()]
        allr, tk = rd(d / f"{c}.all.jsonl.gz"), rd(d / f"{c}.taker.jsonl.gz")
        lab = L.assign_roles(allr, tk)
        rec = L.reconcile_transactions(lab)
        tot.update(rows=len(allr), taker_rows=len(tk), tx=rec["transactions"], balanced=rec["balanced"], unbalanced=rec["unbalanced"], multi=rec["not_exactly_one_taker"])
        worst.append(rec["worst_relative_error"])
        amb_rows += sum(1 for r in lab if r.get("role_ambiguous"))
        key = Counter((r["transaction_hash"], r["proxy_wallet"], r["side"], r["token_id"], r["size"], r["price"], r["timestamp"]) for r in allr)
        twins += sum(n - 1 for n in key.values() if n > 1)
        unmatched = lab[0].get("_unmatched_taker_rows", 0) if lab else 0
        tot.update(unmatched_taker_rows=unmatched)
    return {"markets": len(cids), **dict(tot), "rows_with_ambiguous_role": amb_rows, "identical_twin_rows_beyond_first": twins,
            "transactions_balanced_share": tot["balanced"] / max(tot["tx"], 1), "transactions_with_not_exactly_one_taker_row_share": tot["multi"] / max(tot["tx"], 1),
            "worst_relative_error_any_transaction": max(worst) if worst else None,
            "role_status": "INFERRED, not observed: the API exposes no role field and no per-fill id"}


def quality(cfg: Config) -> dict:
    W_ = wallet_rows(cfg)
    comparable = [w for w in W_ if w["n_inwin"] >= 1]
    legacy = [w for w in W_ if w["n_inwin"] >= 20 and abs(w["api_wallet"]) > 1]
    complete = [w for w in comparable if w["complete"]]
    sel = lambda ws: ([w["rep_wallet"] for w in ws], [w["api_wallet"] for w in ws])
    levels = {
        "token_position": (sum((w["tok_rep"] for w in comparable), []), sum((w["tok_api"] for w in comparable), [])),
        "market": (sum((w["market_rep"] for w in comparable), []), sum((w["market_api"] for w in comparable), [])),
        "wallet": sel(comparable)}
    old_rel = [(w["rep_wallet"] - w["api_wallet"]) / abs(w["api_wallet"]) for w in legacy]
    return {"n_wallets_in_B2": len(W_), "n_wallets_with_any_comparable_position": len(comparable), "n_wallets_complete_history": len([w for w in W_ if w["complete"]]),
            "wallet_level_V3_selection_rule": {"rule": ">=20 API positions started inside the window and |API realized| > 1 USD", "n": len(legacy),
                                               "v3_metric_median_signed_relative": float(np.median(old_rel)) if old_rel else None,
                                               "metrics": W.error_metrics(*sel(legacy)) if legacy else None},
            "levels_all_comparable_wallets": W.level_summary(levels) if comparable else None,
            "variant_B_losers_settled_at_zero_INFERRED": {
                "purpose": "isolates the dominant cause: V3 replay settled only tokens with a REDEEM row, so worthless tokens stayed open and their losses never entered realized P&L",
                "wallet": W.error_metrics([w["rep_wallet_b"] for w in comparable], [w["api_wallet"] for w in comparable]) if comparable else None,
                "token_position": W.error_metrics(sum((w["tok_rep_b"] for w in comparable), []), sum((w["tok_api"] for w in comparable), [])) if comparable else None},
            "wallet_level_no_split_merge_and_no_unobserved_inventory": (lambda ws: {"n_wallets": len(ws), "metrics": W.error_metrics(*sel(ws)) if ws else None,
                                                                                      "token_position": W.error_metrics(sum((w["tok_rep"] for w in ws), []), sum((w["tok_api"] for w in ws), [])) if ws else None})(
                [w for w in comparable if not w["split_merge"] and w["short_beyond"] <= 1e-6]),
            "wallet_level_complete_histories_only": W.error_metrics(*sel(complete)) if complete else {"n_accounts": 0, "note": "no wallet has a complete history: the PASS criterion cannot be evaluated"},
            "fill_level_and_transaction_level": recon_sample(cfg),
            "tie_ordering_ambiguity": {"wallets_with_ambiguous_token_second_groups": sum(w["bounds"]["ambiguous_token_second_groups"] > 0 for w in W_),
                                       "median_interval_width_usd": float(np.median([w["bounds"]["width"] for w in W_])) if W_ else None,
                                       "max_interval_width_usd": float(max(w["bounds"]["width"] for w in W_)) if W_ else None},
            "role_ambiguity": {"wallets_with_ambiguous_role_rows": sum(w["ambiguous_role_rows"] > 0 for w in W_), "ambiguous_role_rows": sum(w["ambiguous_role_rows"] for w in W_),
                               "total_fill_rows": sum(w["n_fills"] for w in W_)},
            "starting_inventory": {"wallets_with_short_beyond_observed_shares": sum(w["short_beyond"] > 1e-6 for w in W_)},
            "wallet_uses_split_merge_or_conversion": sum(w["split_merge"] for w in W_),
            "token_position_alignment": {"positions_compared": sum(w["tok"]["positions_compared"] for w in W_),
                                         "positions_started_before_window": sum(w["tok"]["positions_started_before_window_not_comparable"] for w in W_)}}, \
        [{"wallet": w["tag"], **w["cov"], "n_fills": w["n_fills"], "reconciliation": {"positions_in_window": w["n_inwin"], "wallet_api_realized_usd": w["api_wallet"],
                                                                                    "wallet_replay_realized_usd": w["rep_wallet"], "tie_order_interval_width_usd": w["bounds"]["width"],
                                                                                    "short_beyond_observed_shares": w["short_beyond"]}} for w in W_]


def token_identity(cfg: Config) -> dict:
    """Token identity over the stored Dataset B trades (condition-filtered feed): is every row's token_id one of its own market's
    clobTokenIds, and does outcome_index agree with the position of the token in that list? Rows with the documented sentinel
    outcome_index 999 are counted separately. Offline; no network."""
    import json as _j
    mk = _j.load(open(cfg.path("data", "raw", "walletset", "markets.json")))
    toks = {m["conditionId"].lower(): _j.loads(m["clobTokenIds"]) if isinstance(m["clobTokenIds"], str) else m["clobTokenIds"] for m in mk if m.get("conditionId") and m.get("clobTokenIds")}
    n = n_in = n_idx = n_idx_ok = n_999 = n_unknown_market = 0
    bad = []
    markets = set()
    for f in sorted(glob.glob(str(cfg.path("data", "raw", "walletset", "trades", "*.jsonl.gz")))):
        for line in gzip.open(f, "rt"):
            r = _j.loads(line)
            c = str(r["condition_id"]).lower()
            n += 1
            if c not in toks:
                n_unknown_market += 1
                continue
            markets.add(c)
            ok = str(r["token_id"]) in [str(t) for t in toks[c]]
            n_in += ok
            if not ok and len(bad) < 10:
                bad.append({"condition": c[:10], "token_tail": str(r["token_id"])[-6:]})
            oi = r.get("outcome_index")
            if oi == 999:
                n_999 += 1
            elif oi is not None and ok:
                n_idx += 1
                n_idx_ok += [str(t) for t in toks[c]].index(str(r["token_id"])) == int(oi)
    return {"rows_checked": n, "markets_checked": len(markets), "rows_with_token_in_own_market": n_in, "rows_outside_market_tokens": n - n_in - n_unknown_market,
            "rows_market_not_in_listing": n_unknown_market, "token_mismatch_rate": (n - n_in - n_unknown_market) / max(n - n_unknown_market, 1),
            "outcome_index_sentinel_999_rows": n_999, "outcome_index_rows_compared": n_idx, "outcome_index_agrees_with_token_position": n_idx_ok,
            "outcome_index_disagreement_rate": 1 - n_idx_ok / max(n_idx, 1), "first_mismatches": bad,
            "rule": "token_id decides the outcome; outcome_index is never trusted (V2 rule, verified here)"}
