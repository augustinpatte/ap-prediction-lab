"""Wallet accounting quality: error metrics, token-level reconciliation and history coverage (V3.1).

Replaces the V3 reconcile_replay metric, which reported the MEDIAN SIGNED relative difference. A signed median lets positive and
negative errors cancel: two wallets with +50 percent and -50 percent errors show a median near zero (audit finding 6, regression
test in tests/test_v31_wallet_metrics.py).

The API's own realized P&L is documented only as weighted-average cost with a fee-exclusive entry basis (docs.polymarket.com,
positions endpoint, read 2026-11-27). It is therefore a REFERENCE, not ground truth: a difference is reported, never assumed to
be our error.
"""
from __future__ import annotations

import numpy as np

NEAR_ZERO_USD = 10.0
TOLERANCES = (0.01, 0.05, 0.10)          # relative; each also accepts an absolute difference of at most 1 USD


def error_metrics(replay_values, reference_values, near_zero_usd: float = NEAR_ZERO_USD) -> dict:
    """Per-account comparison of a replayed quantity against a reference (both in USD).

    Relative metrics use only accounts with |reference| >= near_zero_usd; the others are reported on their own with absolute dollar
    differences, because a relative error against a reference close to zero is unstable (a 0.50 USD difference on a 0.20 USD
    reference is a 250 percent 'error' that means nothing)."""
    r = np.asarray(replay_values, float)
    ref = np.asarray(reference_values, float)
    ok = np.isfinite(r) & np.isfinite(ref)
    r, ref = r[ok], ref[ok]
    diff = r - ref
    big = np.abs(ref) >= near_zero_usd
    out = {"n_accounts": int(len(r)), "n_relative": int(big.sum()), "n_near_zero_reference": int((~big).sum()), "near_zero_threshold_usd": near_zero_usd}
    if big.any():
        rel = diff[big] / np.abs(ref[big])
        ab = np.abs(rel)
        out["relative_error"] = {"median_signed": float(np.median(rel)), "median_absolute": float(np.median(ab)), "mean_absolute": float(np.mean(ab)),
                                 "p90_absolute": float(np.quantile(ab, 0.9)), "max_absolute": float(ab.max())}
        out["share_within"] = {f"{int(t * 100)}pct_or_1usd": float(np.mean((ab <= t) | (np.abs(diff[big]) <= 1.0))) for t in TOLERANCES}
    else:
        out["relative_error"], out["share_within"] = None, None
    if len(r):
        ad = np.abs(diff)
        out["absolute_dollar_difference"] = {"median": float(np.median(ad)), "mean": float(np.mean(ad)), "p90": float(np.quantile(ad, 0.9)), "max": float(ad.max()),
                                             "sum_signed": float(diff.sum())}
    if (~big).any():
        out["near_zero_reference_accounts"] = {"median_abs_diff_usd": float(np.median(np.abs(diff[~big]))), "max_abs_diff_usd": float(np.abs(diff[~big]).max()),
                                               "share_within_1usd": float(np.mean(np.abs(diff[~big]) <= 1.0))}
    return out


def token_position_reconciliation(replay_positions: dict, api_positions: list[dict], min_window_start: int | None = None) -> dict:
    """Token-position level: for each API position whose life started INSIDE our fill window, compare lifetime bought shares
    (`total_size`), entry cost (`entry_cost_usdc`, fee-exclusive) and realized P&L with the replay of the same token.
    `replay_positions`: token_id -> TokenPosition-like (needs .bought_cost, .realized); bought shares are summed by the caller into
    `bought_shares` if available. Positions that began before the window cannot be reconciled (starting inventory unknown) and are
    counted, not compared."""
    rows, skipped_before_window, missing = [], 0, 0
    for p in api_positions:
        tok = p.get("token_id")
        if min_window_start is not None and (not p.get("first_entry_at") or p["first_entry_at"] < min_window_start):
            skipped_before_window += 1
            continue
        pos = replay_positions.get(tok)
        if pos is None:
            missing += 1
            continue
        rows.append({"api_cost": float(p.get("entry_cost_usdc") or 0.0), "replay_cost": float(pos.bought_cost),
                     "api_realized": float(p.get("realized_pnl") or 0.0), "replay_realized": float(pos.realized)})
    out = {"positions_compared": len(rows), "positions_started_before_window_not_comparable": skipped_before_window,
           "api_positions_with_no_replay_token": missing}
    if rows:
        out["entry_cost"] = error_metrics([r["replay_cost"] for r in rows], [r["api_cost"] for r in rows])
        out["realized_pnl"] = error_metrics([r["replay_realized"] for r in rows], [r["api_realized"] for r in rows])
    return out


def level_summary(values_by_level: dict[str, tuple[list, list]]) -> dict:
    """{level: error_metrics} for several reconciliation levels (token position, market, wallet)."""
    return {k: error_metrics(a, b) for k, (a, b) in values_by_level.items()}


def history_coverage(doc: dict, conditions_to_event: dict | None = None, now_ts: int | None = None) -> dict:
    """Coverage facts for ONE wallet document (B2 raw format). Never labels a truncated history complete.

    transfer coverage: the Data API activity feed has no ERC-1155 transfer type, so transfers of outcome tokens between wallets are
    NOT observable from it (they would need chain logs); this is recorded as `not_observable_via_data_api`.
    fee coverage: fees are not rows in the trade feed; they are recomputed with an assumed rate (ASSUMPTION) for takers only.
    starting inventory: unknown unless the history is complete from the wallet's first event."""
    trades = doc.get("trades_all") or []
    ts = [int(t["timestamp"]) for t in trades]
    markets = {t["condition_id"] for t in trades}
    events = {conditions_to_event.get(c, "unmapped:" + c) for c in markets} if conditions_to_event is not None else None
    trunc = doc.get("truncated", {})
    act = doc.get("activity") or []
    types = {a.get("type") for a in act}
    taker_n, all_n = len(doc.get("trades_taker") or []), len(trades)
    complete = not any(trunc.values()) if trunc else False
    first, last = (min(ts), max(ts)) if ts else (None, None)
    return {"observed_window": {"first_fill_ts": first, "last_fill_ts": last, "days": (last - first) / 86400 if ts else None},
            "n_fills": all_n, "n_taker_rows": taker_n, "n_maker_rows_inferred": all_n - taker_n,
            "distinct_markets": len(markets), "distinct_events": None if events is None else len(events),
            "maker_taker_coverage": {"both_feeds_fetched": bool(trades and doc.get("trades_taker") is not None), "maker_share_of_rows": (all_n - taker_n) / all_n if all_n else None,
                                     "role_source": "inferred_by_multiset_match (no role field in the API)"},
            "truncated": {k: bool(v) for k, v in trunc.items()}, "history_complete": complete,
            "starting_inventory_status": "known_zero_only_if_history_complete_from_first_event" if complete else "UNKNOWN_history_truncated",
            "transfer_coverage": "not_observable_via_data_api (no transfer activity type)",
            "settlement_coverage": {"redeem_rows": sum(a.get("type") == "REDEEM" for a in act), "closed_position_rows": len(doc.get("positions_closed") or []),
                                    "activity_types_requested_in_B2": "SPLIT,MERGE,REDEEM,REWARD,CONVERSION,MAKER_REBATE,TAKER_REBATE,YIELD,MIGRATION"},
            "split_merge_conversion_present": bool(types & {"SPLIT", "MERGE", "CONVERSION"}),
            "rewards_or_rebates_present": bool(types & {"REWARD", "MAKER_REBATE", "TAKER_REBATE", "YIELD"}),
            "fee_coverage": "taker fee recomputed with an assumed rate; maker rebates present as activity rows only if requested"}
