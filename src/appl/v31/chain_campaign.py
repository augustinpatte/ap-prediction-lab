"""Bounded blockchain reconciliation campaign (V3.1): Data API rows versus Polygon receipts, read-only (ingestion/rpc.py only).

WHAT IT DOES
  1. sample   a deterministic stratified sample of transactions that exist in the stored B2 reconciliation markets (API rows with
              inferred roles): strata = calendar month x category x taker-size tercile, chosen by sha256(seed:tx) rank, then
              interleaved across months so that archive coverage is measured early;
  2. fetch    eth_getTransactionReceipt and eth_getBlockByNumber (two calls per transaction, blocks cached) with a hard cap on calls
              and bytes; the first refusal (403, 410, 429) ends the run, it is never worked around;
  3. classify every transaction into exactly one outcome, never discarding a failure:
        EXACT                 taker wallet, token, side equal; shares and price equal to 1e-6 absolute
        WITHIN_PRECISION      same but differences within the API's decimal precision (relative 1e-4)
        AMBIGUOUS             more than one OrdersMatched log, or not exactly one API taker row, or no unique taker to compare
        MISSING_ON_CHAIN      no receipt (pruned or unknown to the endpoint) or no log of a known exchange
        MISSING_IN_API        exchange logs exist but no API rows
        RECEIPT_FAILED        receipt status is not 1
        UNEXPLAINED           a comparable transaction whose fields differ beyond precision
  4. report   coverage by age bucket (archive depth of the endpoint), calls and bytes used, per-class counts, discrepancy rate.

HONESTY RULES: a mocked endpoint proves the logic only. The numbers in the report come from live receipts or are absent. The
earlier CTF Exchange v1 layout is documented by its official source; other historical deployments remain incompletely verified."""
from __future__ import annotations

import gzip
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone

import numpy as np

from ..config import Config
from ..ingestion import rpc
from ..wallet_accounting import ledger as L

CLASSES = ("EXACT", "WITHIN_PRECISION", "AMBIGUOUS", "MISSING_ON_CHAIN", "MISSING_IN_API", "RECEIPT_FAILED", "UNEXPLAINED",
           "RPC_ERROR", "UNSUPPORTED_LAYOUT", "NO_EXCHANGE_LOG", "RECEIPT_MISMATCH")


def reconcile_participants(api_rows: list[dict], decoded: dict) -> dict:
    """Match each observed order to an API row, preserving ambiguity and missing fee evidence.

    Amount comparisons use integer chain units before conversion. API rows do not normally
    identify log indices or fees, so successful multiset matching is not complete accounting.
    """
    matched = decoded['matched']
    taker_hashes = {x['taker_order_hash'].lower() for x in matched}
    fills = [x for x in decoded['filled'] if x['order_hash'].lower() not in taker_hashes]
    taker_fills = defaultdict(list)
    for fill in decoded['filled']:
        if fill['order_hash'].lower() in taker_hashes:
            taker_fills[fill['order_hash'].lower()].append(fill)
    remaining = list(api_rows)
    unique, duplicates, unmatched, unsupported, fee_checked, fee_mismatch = 0, 0, 0, 0, 0, 0
    for item, role in [(x, 'taker') for x in matched] + [(x, 'maker') for x in fills]:
        if item['layout'] == 'v1' and role == 'maker':
            ma, ta = item['maker_asset_id'], item['taker_asset_id']
            side = None if (ma == 0) == (ta == 0) else (0 if ma == 0 else 1)
            token = (ta if side == 0 else ma) if side is not None else None
        else:
            side, token = item.get('side'), item.get('token_id')
        if side not in (0, 1) or token is None:
            unsupported += 1
            continue
        shares = (item['taker_amount'] if side == 0 else item['maker_amount']) / 1_000_000
        collateral = (item['maker_amount'] if side == 0 else item['taker_amount']) / 1_000_000
        wallet = item['taker' if role == 'taker' else 'maker'].lower()
        hits = [r for r in remaining if r.get('role') == role and r.get('proxy_wallet', '').lower() == wallet
                and str(r.get('token_id')) == str(token) and r.get('side') == ('BUY' if side == 0 else 'SELL')
                and abs(float(r['size']) - shares) <= max(1e-6, shares * 1e-4)
                and abs(float(r['size']) * float(r['price']) - collateral) <= max(1e-6, collateral * 1e-4)]
        if not hits:
            unmatched += 1
            continue
        duplicates += len(hits) > 1
        unique += len(hits) == 1
        row = hits[0]
        remaining.remove(row)
        fee_fill = item if role == 'maker' else (taker_fills[item['taker_order_hash'].lower()][0]
                                                  if len(taker_fills[item['taker_order_hash'].lower()]) == 1 else None)
        if fee_fill is not None and row.get('fee_native_units') is not None:
            fee_checked += 1
            fee_mismatch += int(int(row['fee_native_units']) != fee_fill['fee'])
    return {'matched_unique': unique, 'matched_ambiguous': duplicates, 'unmatched_chain_orders': unmatched,
            'unmatched_api_rows': len(remaining), 'unsupported_orders': unsupported,
            'fees_compared': fee_checked, 'fee_mismatches': fee_mismatch,
            'fees_complete': bool(matched or fills) and fee_checked == len(matched) + len(fills) and fee_mismatch == 0,
            'status': 'UNVERIFIED' if unsupported or unmatched or remaining or duplicates else 'ORDERS_MATCHED_FEES_UNVERIFIED'}


def reconcile_makers(api_rows: list[dict], fills: list[dict], tx: str) -> dict:
    """Compare direct collateral/token maker fills as a multiset, without inventing row-to-log IDs.

    Complementary-token and unfamiliar layouts are left unverified, as are fees and the full transaction.
    A duplicate match is valid as a multiset but individual row-to-log mapping is inherently ambiguous.
    """
    makers = [r for r in api_rows if r.get("role") == "maker"]
    if not makers or not fills:
        return {"maker_class": "NOT_COMPARABLE", "execution_mapping": "NO_MAKER_EVIDENCE"}
    indexes = [f.get("log_index") for f in fills]
    if None in indexes or len(set(indexes)) != len(indexes):
        return {"maker_class": "NOT_COMPARABLE", "execution_mapping": "INVALID_LOG_INDEX"}
    remaining = list(makers)
    ambiguous = False
    for f in fills:
        if str(f.get("tx_hash", "")).lower() != str(tx).lower():
            return {"maker_class": "DISCREPANCY", "execution_mapping": "TX_HASH_MISMATCH"}
        if f.get("layout") == "v1":
            ma, ta = f.get("maker_asset_id"), f.get("taker_asset_id")
            if (ma == 0) == (ta == 0):
                return {"maker_class": "UNSUPPORTED", "execution_mapping": "COMPLEMENTARY_OR_UNKNOWN"}
            side, token = (0, ta) if ma == 0 else (1, ma)
        elif f.get("layout") == "v2" and f.get("side") in (0, 1):
            side, token = f["side"], f["token_id"]
        else:
            return {"maker_class": "UNSUPPORTED", "execution_mapping": "UNKNOWN_LAYOUT"}
        shares = (f["taker_amount"] if side == 0 else f["maker_amount"]) / 1e6
        collateral = (f["maker_amount"] if side == 0 else f["taker_amount"]) / 1e6
        hits = [r for r in remaining if r.get("proxy_wallet", "").lower() == f["maker"].lower()
                and str(r.get("token_id")) == str(token) and r.get("side") == ("BUY" if side == 0 else "SELL")
                and abs(float(r["size"]) - shares) <= max(1e-6, shares * 1e-4)
                and abs(float(r["price"]) * float(r["size"]) - collateral) <= max(1e-6, collateral * 1e-4)]
        if not hits:
            return {"maker_class": "DISCREPANCY", "execution_mapping": "UNMATCHED_FILL"}
        ambiguous |= len(hits) > 1
        remaining.remove(hits[0])
    if remaining:
        return {"maker_class": "DISCREPANCY", "execution_mapping": "UNMATCHED_API_ROW"}
    return {"maker_class": "MATCHED_MULTISET", "execution_mapping": "AMBIGUOUS_DUPLICATES" if ambiguous else "MATCHED"}


def _topic0s() -> dict:
    return {rpc.topic0(rpc.ORDERS_MATCHED_V2_SIG): ("matched", "v2"), rpc.topic0(rpc.ORDER_FILLED_V2_SIG): ("filled", "v2"),
            rpc.topic0(rpc.ORDER_FILLED_V1_SIG): ("filled", "v1"), rpc.topic0(rpc.ORDERS_MATCHED_V1_SIG): ("matched", "v1"),
            rpc.topic0(rpc.FEE_CHARGED_SIG): ("fee", "v2")}


def decode_logs(receipt: dict) -> dict:
    """Known-exchange logs of a receipt, decoded by topic0 (never by address alone). Unknown layouts are COUNTED, not skipped silently."""
    T = _topic0s()
    out = {"matched": [], "filled": [], "fee": [], "unknown_layout_from_known_exchange": 0, "other_contract_logs": 0, "addresses": Counter()}
    for lg in receipt.get("logs", []):
        addr = lg["address"].lower()
        if addr not in rpc.EXCHANGES:
            out["other_contract_logs"] += 1
            continue
        out["addresses"][addr] += 1
        kind = T.get(lg["topics"][0]) if lg.get("topics") else None
        if kind is None:
            out["unknown_layout_from_known_exchange"] += 1
            continue
        what, ver = kind
        try:
            if what == "matched":
                d = rpc.decode_orders_matched(lg) if ver == "v2" else rpc.decode_orders_matched_v1(lg)
            elif what == "filled":
                d = rpc.decode_order_filled(lg) if ver == "v2" else rpc.decode_order_filled_v1(lg)
            else:
                d = {"log_index": rpc.hex_to_int(lg["logIndex"]), "address": lg["address"].lower()}
        except ValueError:
            out["unknown_layout_from_known_exchange"] += 1
            continue
        d["layout"] = ver
        out[what].append(d)
    out["addresses"] = dict(out["addresses"])
    return out


def classify_tx(api_rows: list[dict], receipt: dict | None, block_ts: int | None) -> dict:
    """One transaction -> one class, plus the comparisons that led to it. Pure function."""
    base = {"tx": api_rows[0]["transaction_hash"] if api_rows else None, "n_api_rows": len(api_rows)}
    if receipt is None:
        return {**base, "class": "MISSING_ON_CHAIN", "why": "no_receipt_returned"}
    if api_rows and receipt.get("transactionHash", "").lower() != str(base["tx"]).lower():
        return {**base, "class": "RECEIPT_MISMATCH", "why": "receipt_transaction_hash_differs"}
    if receipt.get("status") != "0x1":
        return {**base, "class": "RECEIPT_FAILED", "why": f"status={receipt.get('status')}"}
    d = decode_logs(receipt)
    base.update(n_matched=len(d["matched"]), n_filled=len(d["filled"]), n_fee_logs=len(d["fee"]), exchange_addresses=d["addresses"],
                layouts=sorted({x["layout"] for x in d["matched"] + d["filled"]}), unknown_layout_logs=d["unknown_layout_from_known_exchange"],
                timestamp_equal=(block_ts is not None and all(int(r["timestamp"]) == block_ts for r in api_rows)) if api_rows else None,
                timestamp_diff_s=None if block_ts is None or not api_rows else int(max(abs(int(r["timestamp"]) - block_ts) for r in api_rows)))
    if not d["matched"] and not d["filled"]:
        return {**base, "class": "UNSUPPORTED_LAYOUT" if d["unknown_layout_from_known_exchange"] else "NO_EXCHANGE_LOG",
                "why": "no_decodable_exchange_log"}
    if not api_rows:
        return {**base, "class": "MISSING_IN_API", "why": "chain_has_fills_api_has_no_rows"}
    base['individual_orders'] = reconcile_participants(api_rows, d)
    takers = [r for r in api_rows if r.get("role") == "taker"]
    if len(d["matched"]) != 1 or len(takers) != 1:
        return {**base, "class": "AMBIGUOUS", "why": f"orders_matched={len(d['matched'])} api_taker_rows={len(takers)}",
                "maker_logs": len(d["filled"]), "api_maker_rows": len(api_rows) - len(takers)}
    m, a = d["matched"][0], takers[0]
    if m["side"] not in (0, 1):
        return {**base, "class": "UNSUPPORTED_LAYOUT", "why": "non_collateral_order_requires_complementary_token_mapping"}
    shares = (m["taker_amount"] if m["side"] == 0 else m["maker_amount"]) / 1e6
    usd = (m["maker_amount"] if m["side"] == 0 else m["taker_amount"]) / 1e6
    price = usd / shares if shares else float("nan")
    cmp_ = {"taker_wallet_equal": m["taker"].lower() == a["proxy_wallet"].lower(), "token_equal": str(m["token_id"]) == str(a["token_id"]),
            "side_equal": (m["side"] == 0) == (a["side"] == "BUY"), "shares_abs_err": abs(shares - float(a["size"])),
            "shares_rel_err": abs(shares - float(a["size"])) / max(float(a["size"]), 1e-9), "price_abs_err": abs(price - float(a["price"]))}
    mk_chain = [x for x in d["filled"] if x["maker"].lower() != m["taker"].lower()]
    cmp_["maker_logs_equal_api_maker_rows"] = len(mk_chain) == len(api_rows) - 1
    ident = cmp_["taker_wallet_equal"] and cmp_["token_equal"] and cmp_["side_equal"]
    if ident and cmp_["shares_abs_err"] < 1e-6 and cmp_["price_abs_err"] < 1e-6:
        cls = "EXACT"
    elif ident and cmp_["shares_rel_err"] <= 1e-4 and cmp_["price_abs_err"] <= 1e-4:
        cls = "WITHIN_PRECISION"
    else:
        cls = "UNEXPLAINED"
    participant = reconcile_makers(api_rows, mk_chain, base["tx"])
    return {**base, "class": cls, "taker_class": cls, "participant_reconciliation": "NOT_VERIFIED",
            **participant, "fees_class": "NOT_VERIFIED", "transaction_accounting": "NOT_VERIFIED",
            "fill_fees_by_log": [{"log_index": x["log_index"], "fee_native_units": x["fee"], "layout": x["layout"], "side": x.get("side")}
                                 for x in d["filled"]],
            "fee_note": "Fill fees are chain values; API trade rows have no comparable fee field and units can depend on side and layout.",
            **cmp_, "maker_logs": len(mk_chain), "api_maker_rows": len(api_rows) - 1}


# ---- sample ------------------------------------------------------------------------------------------------------------

def _rank(seed, key):
    return hashlib.sha256(f"{seed}:chain:{key}".encode()).hexdigest()


def build_sample(cfg: Config, n_target: int = 400) -> list[dict]:
    """Deterministic stratified sample of transactions with their API rows (roles inferred). Strata: month x category x size tercile."""
    import polars as pl
    d = cfg.path("data", "raw", "walletset_b2", "recon")
    mk = pl.read_parquet(cfg.path("data", "processed", "walletset", "markets.parquet"))
    cat = {}
    if "condition_id" in mk.columns and "category" in mk.columns:
        cat = dict(zip(mk["condition_id"].to_list(), mk["category"].to_list()))
    txs = []
    for f in sorted(d.glob("*.all.jsonl.gz")):
        cid = f.name.split(".")[0]
        rd = lambda p: [json.loads(x) for x in gzip.open(p, "rt").read().splitlines() if x.strip()]
        lab = L.assign_roles(rd(f), rd(d / f"{cid}.taker.jsonl.gz"))
        by = defaultdict(list)
        for r in lab:
            by[r["transaction_hash"]].append(r)
        for tx, rows in by.items():
            tk = [r for r in rows if r["role"] == "taker"]
            txs.append({"tx": tx, "rows": rows, "ts": int(rows[0]["timestamp"]), "category": cat.get(cid, "unknown"), "size": float(tk[0]["size"]) if tk else 0.0, "condition_id": cid})
    if not txs:
        return []
    cuts = np.quantile([t["size"] for t in txs], [1 / 3, 2 / 3])
    for t in txs:
        t["month"] = datetime.fromtimestamp(t["ts"], timezone.utc).strftime("%Y-%m")
        t["size_bin"] = int(np.searchsorted(cuts, t["size"]))
        t["stratum"] = f"{t['month']}|{t['category']}|size{t['size_bin']}"
    strata = defaultdict(list)
    for t in txs:
        strata[t["stratum"]].append(t)
    for v in strata.values():
        v.sort(key=lambda t: _rank(cfg.seed, t["tx"]))
    out, i = [], 0
    keys = sorted(strata, key=lambda k: _rank(cfg.seed, k))
    while len(out) < n_target and any(len(v) > i for v in strata.values()):        # round robin over strata: every cell gets drawn early
        for k in keys:
            if len(strata[k]) > i and len(out) < n_target:
                out.append(strata[k][i])
        i += 1
    # interleave by month so archive coverage by age is learned from the first calls
    by_month = defaultdict(list)
    for t in out:
        by_month[t["month"]].append(t)
    order, j = [], 0
    while any(len(v) > j for v in by_month.values()):
        for m in sorted(by_month):
            if len(by_month[m]) > j:
                order.append(by_month[m][j])
        j += 1
    return order


# ---- runner ------------------------------------------------------------------------------------------------------------

def run_campaign(cfg: Config, client, sample: list[dict], max_calls: int = 900, progress=print) -> dict:
    """client: ingestion.rpc.RpcClient (or a test double with .call, .requests_made, .bytes_downloaded, .label)."""
    results, blocks, stopped = [], {}, None
    t_start = client.requests_made
    now = datetime.now(timezone.utc).timestamp()
    for i, t in enumerate(sample):
        if client.requests_made - t_start >= max_calls:
            stopped = "call cap reached"
            break
        age_days = (now - t["ts"]) / 86400
        try:
            rc = client.call("eth_getTransactionReceipt", [t["tx"]])
            bts = None
            if rc is not None:
                bn = rc["blockNumber"]
                if bn not in blocks:
                    if client.requests_made - t_start >= max_calls:
                        stopped = "call cap reached"
                        break
                    blk = client.call("eth_getBlockByNumber", [bn, False])
                    blocks[bn] = int(blk["timestamp"], 16) if blk else None
                bts = blocks[bn]
        except rpc.RpcRefused:
            stopped = "refused: provider refused the request"
            break
        except Exception:                                                  # noqa: BLE001 - never log provider exception text
            results.append({"tx": t["tx"], "class": "RPC_ERROR", "why": "call_error", "age_days": age_days, "month": t["month"], "category": t["category"], "size_bin": t["size_bin"]})
            continue
        r = classify_tx(t["rows"], rc, bts)
        r.update(age_days=age_days, month=t["month"], category=t["category"], size_bin=t["size_bin"])
        results.append(r)
        if (i + 1) % 25 == 0:
            progress(f"chain {i + 1}/{len(sample)} calls={client.requests_made - t_start} MB={client.bytes_downloaded / 1e6:.2f}")
    return summarize(results, client, t_start, stopped, len(sample))


def summarize(results: list[dict], client, t_start: int, stopped: str | None, n_sample: int) -> dict:
    cls = Counter(r["class"] for r in results)
    n = len(results)
    bad = sum(v for k, v in cls.items() if k in ("UNEXPLAINED", "MISSING_IN_API", "RECEIPT_FAILED", "AMBIGUOUS"))
    by_age = defaultdict(lambda: Counter())
    for r in results:
        b = "0-7d" if r["age_days"] < 7 else "7-30d" if r["age_days"] < 30 else "30-90d" if r["age_days"] < 90 else "90-180d" if r["age_days"] < 180 else "180d+"
        by_age[b]["tested"] += 1
        by_age[b]["have_receipt"] += r["class"] not in ("MISSING_ON_CHAIN", "RPC_ERROR")
    return {"endpoint": client.label, "sample_size_planned": n_sample, "transactions_tested": n, "calls": client.requests_made - t_start, "bytes": client.bytes_downloaded,
            "stopped_by": stopped, "class_counts": dict(cls), "class_shares": {k: v / n for k, v in cls.items()} if n else {},
            "discrepancy_rate_unexplained_or_missing_in_api": (cls["UNEXPLAINED"] + cls["MISSING_IN_API"]) / n if n else None,
            "not_comparable_rate": sum(cls[k] for k in ("AMBIGUOUS", "MISSING_ON_CHAIN", "RECEIPT_FAILED", "RPC_ERROR", "UNSUPPORTED_LAYOUT", "NO_EXCHANGE_LOG", "RECEIPT_MISMATCH")) / n if n else None,
            "archive_coverage_by_age": {k: {"tested": v["tested"], "receipt_available": v["have_receipt"]} for k, v in sorted(by_age.items())},
            "timestamp_equal_share": float(np.mean([r["timestamp_equal"] for r in results if r.get("timestamp_equal") is not None])) if any(r.get("timestamp_equal") is not None for r in results) else None,
            "timestamp_diff_s_max": max((r["timestamp_diff_s"] for r in results if r.get("timestamp_diff_s") is not None), default=None),
            "layouts_seen": dict(Counter(l for r in results for l in r.get("layouts", []))),
            "exchange_addresses_seen": dict(sum((Counter(r.get("exchange_addresses", {})) for r in results), Counter())),
            "unknown_layout_logs_from_known_exchanges": sum(r.get("unknown_layout_logs", 0) for r in results),
            "all_results": results}
