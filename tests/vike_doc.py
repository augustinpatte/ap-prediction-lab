"""Builds SYNTHETIC provider settlement responses in the documented Vike shape (resolved_block, resolved_ts_ms)."""


def response(cid, block, resolved_ts, tokens=(), payouts=None):
    ids = [str(t) for t in tokens]
    return [{'condition_id': cid, 'resolved_block': block, 'resolved_ts_ms': int(resolved_ts) * 1000, 'market_known': bool(ids),
             'token_ids': ids, 'outcomes': ['Yes', 'No'] if ids else [], 'payouts': payouts, 'winning_index': None,
             'winning_outcome': '', 'winning_token_id': '', 'slug': '', 'question': ''}]
