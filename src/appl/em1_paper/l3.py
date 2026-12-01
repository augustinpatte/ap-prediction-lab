"""Strict L3 (recorded-depth) evidence contract.

A caller-set `verified=True` plus an allowed protocol name is NOT evidence. An L3 book must carry:
exact market and token identity, the source dataset and its digest, a valid source schema, real
observation timestamps with recorder receipt-time semantics, depth provenance, reconstruction and gap
status, and acceptance evidence. Every level is validated, not only the first bid and ask.

Diagnostic protocols (REST-SNAPSHOT-DIAGNOSTIC, WS-DIAGNOSTIC) are never L3 evidence. Synthetic or assumed
books belong to the separate L2/engineering mode.
"""
from __future__ import annotations

import math
import re

L3_PROTOCOLS = ('RECORDED-DEPTH', 'RECORDED-TOP-OF-BOOK')
DIAGNOSTIC_PROTOCOLS = ('REST-SNAPSHOT-DIAGNOSTIC', 'WS-DIAGNOSTIC')
DEPTH_PROVENANCE = ('archive_book_reconstruction', 'archive_top_of_book_row')
RECONSTRUCTION = ('reconstructed_complete', 'derived_by_provider')
GAP_STATUS = ('no_gap_detected',)
REQUIRED_SCHEMA = {'RECORDED-TOP-OF-BOOK': ('token_id', 'condition_id', 'ts', 'local_ts', 'bid', 'ask', 'bid_size', 'ask_size'),
                   'RECORDED-DEPTH': ('token_id', 'condition_id', 'ts', 'local_ts', 'event_type', 'bids', 'asks')}
_SHA = re.compile(r'[0-9a-f]{64}')


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_levels(levels, side):
    """Every level: finite price in (0,1), finite positive quantity, no duplicate price.

    Archives do not promise a sort order (Vike ladders arrive worst-first), so order is not part of the
    contract; readers sort, and the best level is max(bids) / min(asks).
    """
    if not isinstance(levels, (list, tuple)) or not levels:
        return f'{side} has no levels'
    seen = set()
    for level in levels:
        if not isinstance(level, (list, tuple)) or len(level) != 2 or not finite(level[0]) or not finite(level[1]):
            return f'{side} has a malformed or non-finite level'
        price, quantity = level
        if not 0 < price < 1:
            return f'{side} price outside (0,1)'
        if quantity <= 0:
            return f'{side} quantity must be positive'
        if price in seen:
            return f'{side} has a duplicated price level'
        seen.add(price)
    return None


def l3_errors(book, *, market_id, token_id, expected_side_token, replay_clock):
    """Return a list of reasons a book is not acceptable L3 evidence (empty list means acceptable)."""
    errors = []
    if not isinstance(book, dict):
        return ['book is not a mapping']
    protocol = book.get('protocol')
    if protocol in DIAGNOSTIC_PROTOCOLS:
        return [f'{protocol} is a diagnostic protocol, not recorded executable depth']
    if protocol not in L3_PROTOCOLS:
        errors.append('protocol is not a recorded-depth protocol')
    if book.get('synthetic') or book.get('assumed'):
        errors.append('synthetic or assumed books are not L3 evidence')
    if not isinstance(book.get('condition_id'), str) or book['condition_id'].lower() != str(market_id).lower():
        errors.append('condition identity missing or mismatched')
    if not isinstance(book.get('token_id'), str) or book['token_id'] != str(expected_side_token) or str(token_id) != str(expected_side_token):
        errors.append('token identity missing or mismatched')
    source = book.get('source')
    if not isinstance(source, dict) or not source.get('dataset_id') or not isinstance(source.get('sha256'), str) \
            or not _SHA.fullmatch(source['sha256']):
        errors.append('source dataset identity or digest missing')
    else:
        required = REQUIRED_SCHEMA.get(protocol, ())
        columns = source.get('schema')
        if not isinstance(columns, (list, tuple)) or any(c not in columns for c in required):
            errors.append('source schema does not contain the required columns')
    ts, local_ts = book.get('ts_ms'), book.get('local_ts_ms')
    if not finite(ts) or not finite(local_ts) or ts <= 0 or local_ts <= 0:
        errors.append('observation timestamps missing or invalid')
    elif not finite(book.get('received_at')) or abs(book['received_at'] - local_ts / 1000.) > 1e-6:
        errors.append('received_at is not the recorder receipt time')
    if book.get('receipt_semantics') != 'recorder_receipt_time':
        errors.append('receipt-time semantics not declared')
    if not finite(book.get('received_at')) or not finite(replay_clock) or book['received_at'] > replay_clock:
        errors.append('book is not available at the replay clock')
    if book.get('depth_provenance') not in DEPTH_PROVENANCE:
        errors.append('depth provenance missing')
    if book.get('reconstruction_status') not in RECONSTRUCTION:
        errors.append('book reconstruction status missing or failed')
    if book.get('gap_status') not in GAP_STATUS:
        errors.append('gap status missing or a gap was detected')
    acceptance = book.get('acceptance_evidence')
    if not isinstance(acceptance, dict) or not acceptance.get('basis'):
        errors.append('market acceptance evidence missing')
    for side in ('bids', 'asks'):
        problem = validate_levels(book.get(side), side)
        if problem:
            errors.append(problem)
    if not errors and not max(p for p, _ in book['bids']) < min(p for p, _ in book['asks']):
        errors.append('crossed or locked book')
    return errors
