"""Outcomes of the daily replay, for evaluation only: verified on-chain records, never a provider answer."""
from __future__ import annotations


def first_token_outcomes(proofs: dict, rows: list) -> dict:
    """condition id -> (y, resolved_ts) for the FIRST token. A fractional payout is not a binary outcome: it is left out."""
    out = {}
    for r in rows:
        record = proofs.get(r['cid'].lower())
        if record is None:
            continue
        y = record['token_payouts'][r['token_a']]
        if y in (0.0, 1.0):
            out[r['cid']] = (y, record['historical_available_at'])
    return out
