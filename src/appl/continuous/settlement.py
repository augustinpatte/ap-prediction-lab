"""Settlement on independent Polygon evidence only, through the already approved read-only RPC client.

Protocol V2 positions: the module result (settlement_v2.Verifier). Older positions: the resolution log, located with a provider
hint that names a block and proves nothing (multi_strategy.settlement.fetch_record). Anything else stays pending.
"""
from __future__ import annotations

from pathlib import Path

from ..multi_strategy import settlement as legacy
from ..multi_strategy import settlement_v2
from ..vike_research import chain
from . import STATE

PER_RUN = 200


def settle(engine, session=None, directory: Path | None = None, hint=None, now_s: float | None = None, progress=print) -> dict:
    """`hint(cid)` returns the provider row naming a resolution block, or None. `session` is a chain.Session (or a test double)."""
    wanted = engine.open_cids()
    out = {'due': len(wanted), 'verified': 0, 'pending': 0, 'unsupported': 0}
    if not wanted:
        return out
    own = session is None
    rpc = chain.Session(directory or STATE) if own else session
    verifier = latest = None
    try:
        for n, (cid, (tokens, end_ts)) in enumerate(sorted(wanted.items())):
            if n >= PER_RUN or tokens is None or (now_s is not None and end_ts > now_s):
                out['pending'] += 1
                continue
            if settlement_v2.identity(cid, tokens):
                if verifier is None or n % 100 == 0:       # a fresh pinned block, as the daily replay does
                    verifier = settlement_v2.Verifier(rpc)
                record = verifier.verify(cid, tokens)
            else:
                found = hint(cid) if hint else None
                if not found:
                    out['pending'] += 1
                    continue
                latest = latest or int(rpc.call('eth_blockNumber'), 16)
                record = legacy.fetch_record(cid, list(tokens), vike_get=None, rpc=rpc, latest_block=latest, stored_hint=[found])
            if record['status'] == 'verified':
                engine.add_proof(record)
                out['verified'] += 1
            elif record['status'] == 'unsupported':
                out['unsupported'] += 1
            else:
                out['pending'] += 1
    except RuntimeError as exc:                  # a refusal or a transport failure: stop once, never loop
        progress(f'settlement stopped, the rest stays pending: {exc}')
        out['stopped'] = str(exc)
    finally:
        if own:
            rpc.close()
    return out
