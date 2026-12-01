"""Shared resolution-proof cache and idempotent per-position settlement.

One verified resolution proof per (chain, contract, condition, token mapping) is fetched once, cached on disk and applied
to every position of every strategy and arm that holds that condition. Each position still gets its own idempotent
accounting settlement inside its engine database. Resolution evidence is the finalized on-chain ConditionResolution log
plus its matching receipt; the provider block hint only says where to look and is never trusted as proof.

Historical capital availability (separate from verification time):
  decision time        end - horizon, from the registration
  acquisition time     the recorded execution row time
  resolution block     block of the ConditionResolution log
  historical availability  timestamp of block (resolution block + 127): the first block at which the project's
                       128-confirmation rule holds. Redemption latency is NOT modelled (an upper bound on speed).
  verification time    when this program fetched and verified the proof (today); never used to release capital.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from appl.em1_paper.settlement import CTF, TOPIC, USDC_E, binary_position_id, verify_onchain_binary

CHAIN, CHAIN_ID, CONFIRMATIONS = 'polygon', 137, 128


def proof_key(condition_id, tokens) -> str:
    return f"{CHAIN_ID}:{CTF}:{condition_id.lower()}:{'/'.join(str(t) for t in tokens)}"


def digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


class ProofCache:
    """Append-only JSONL, last record per key wins. A torn final line (interrupted write) is ignored on load."""

    def __init__(self, path):
        self.path = Path(path)
        self.records = {}
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                self.records[rec['key']] = rec

    def get(self, condition_id, tokens):
        return self.records.get(proof_key(condition_id, tokens))

    def store(self, rec):
        self.records[rec['key']] = rec
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open('a') as f:
            f.write(json.dumps(rec, sort_keys=True) + '\n')
            f.flush()


def block_hint(hint):
    row = (hint[0] if isinstance(hint, list) and hint else hint) if hint else None
    if isinstance(row, dict):
        for k in ('block_number', 'block', 'blockNumber'):
            if isinstance(row.get(k), int) and not isinstance(row.get(k), bool):
                return row[k]
    return None


class Stop(Exception):
    """An external limit (quota) was reached: pending work is preserved and a later run resumes."""


def fetch_record(cid, tokens, *, vike_get, rpc, latest_block, now=None):
    """Fetch and verify one condition. `vike_get(path)` does one accounted request and returns parsed JSON."""
    now = now or time.time()
    key = proof_key(cid, tokens)
    base = {'key': key, 'chain': CHAIN, 'chain_id': CHAIN_ID, 'contract': CTF, 'condition_id': cid.lower(),
            'token_mapping': [str(t) for t in tokens], 'fetched_at': now}
    hint = vike_get(f'/v1/polymarket/settlements/{cid}')
    block = block_hint(hint)
    base['hint'] = {'raw_block': block}
    if block is None:
        return base | {'status': 'pending', 'reason': 'no block hint from the provider response', 'retry': True}
    logs = rpc.call('eth_getLogs', [{'address': CTF, 'fromBlock': hex(max(0, block - 4)), 'toBlock': hex(block + 5), 'topics': [TOPIC, cid]}])
    if len(logs) != 1:
        return base | {'status': 'pending', 'reason': f'{len(logs)} matching logs near the hinted block', 'retry': len(logs) == 0}
    log = logs[0]
    receipt = rpc.call('eth_getTransactionReceipt', [log['transactionHash']])
    proof = {'log': log, 'receipt': receipt, 'latest_block': latest_block, 'condition_id': cid, 'tokens': [str(t) for t in tokens],
             'received_at': now}
    try:
        verified = verify_onchain_binary(log, latest_block, cid, tokens, now)
    except (KeyError, TypeError, ValueError) as exc:
        return base | {'status': 'pending', 'reason': f'verification failed: {exc}', 'retry': False}
    matches = [x for x in receipt.get('logs', []) if x.get('logIndex') == log.get('logIndex') and str(x.get('address', '')).lower() == CTF]
    if receipt.get('status') != '0x1' or len(matches) != 1:
        return base | {'status': 'pending', 'reason': 'receipt does not match the log', 'retry': False}
    final_block = verified['block_number'] + CONFIRMATIONS - 1
    ts = rpc.call('eth_getBlockByNumber', [hex(final_block), False])
    available = int(ts['timestamp'], 16) if isinstance(ts, dict) and 'timestamp' in ts else None
    proof['historical_available_at'] = available
    proof['resolution_block'] = verified['block_number']
    return base | {'status': 'verified', 'tx_hash': log['transactionHash'], 'log_index': log.get('logIndex'),
                   'block_number': verified['block_number'], 'historical_available_at': available,
                   'token_payouts': verified['token_payouts'], 'proof_digest': digest({'log': log, 'receipt': receipt}), 'proof': proof}


def apply_record(engines, rec) -> dict:
    """Apply one verified record to every open position on that condition in every engine. Idempotent."""
    applied = skipped = 0
    for engine in engines:
        for r in engine.db.execute('SELECT id FROM positions WHERE market=? AND settled=0', (rec['condition_id'],)).fetchall():
            if engine.settle_onchain(r['id'], rec['proof']):
                applied += 1
            else:
                skipped += 1
    return {'applied': applied, 'rejected': skipped}


def settle_conditions(order, tokens_of, cache, engines, *, vike_get, rpc, latest_block, permit, reserve=25, retry_pending=False):
    """Process `order` (outcome-blind priority order) one condition at a time. Stops cleanly when `permit` refuses."""
    report = {'verified': 0, 'cached_hits': 0, 'fetched': 0, 'pending': {}, 'applied': 0, 'rejected': 0, 'stopped': None}
    for cid in order:
        rec = cache.get(cid, tokens_of[cid])
        if rec is None or (rec['status'] == 'pending' and rec.get('retry') and retry_pending):
            ok, why = permit(reserve)
            if not ok:
                report['stopped'] = why
                break
            try:
                rec = fetch_record(cid, tokens_of[cid], vike_get=vike_get, rpc=rpc, latest_block=latest_block)
            except Stop as exc:
                report['stopped'] = str(exc)
                break
            cache.store(rec)
            report['fetched'] += 1
        else:
            report['cached_hits'] += 1
        if rec['status'] == 'verified':
            r = apply_record(engines, rec)
            report['verified'] += 1
            report['applied'] += r['applied']
            report['rejected'] += r['rejected']
        else:
            report['pending'][cid] = rec['reason']
    return report
