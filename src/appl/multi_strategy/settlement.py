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

from appl.em1_paper.settlement import CTF, TOPIC, USDC_E, binary_position_id
from appl.multi_strategy.negrisk import NEGRISK, structure_of, verifier_for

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


# ---------------------------------------------------------------------------------------------------------------------
# Provider response (documented at https://vike.io/docs/data/polymarket/endpoints/settlements-condition-id and observed live
# 2026-12-06): a bare array with 0 or 1 rows. `[]` means the provider records no on-chain resolution. A row carries
# condition_id, resolved_block, resolved_ts_ms, market_known, token_ids, outcomes, payouts, winning_index,
# winning_outcome, winning_token_id, slug and question. It only says WHERE TO LOOK: block, time and payout are all
# re-established from Polygon and any disagreement keeps the position pending.
PARSER_VERSION = 2             # 1 looked for block_number/block/blockNumber, none of which the provider sends
MAX_ATTEMPTS = 4               # provider requests per condition under one parser version
RETRY_COOLDOWN = 6 * 3600      # an unresolved or recoverable condition is not asked again sooner than this
TIME_TOLERANCE = 2             # seconds between the provider's resolution time and the block timestamp


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def parse_hint(hint, condition_id, tokens) -> dict:
    """Classify one provider response as 'resolution', 'no_resolution', 'unrecognised_schema' or 'invalid'.

    'no_resolution' is ONLY the documented empty array. A nonempty response the parser does not understand is a schema
    failure of this program, never evidence that the market is open."""
    def out(kind, reason, **extra):
        return {'kind': kind, 'reason': reason, **extra}
    if not isinstance(hint, list):
        return out('unrecognised_schema', f'unrecognised response schema: expected an array, got {type(hint).__name__}')
    if not hint:
        return out('no_resolution', 'the provider records no on-chain resolution (empty response)')
    if len(hint) != 1:
        return out('invalid', f'{len(hint)} rows for one condition (at most one is documented)')
    row = hint[0]
    if not isinstance(row, dict):
        return out('unrecognised_schema', 'unrecognised response schema: row is not an object')
    cid = row.get('condition_id')
    if not isinstance(cid, str):
        return out('unrecognised_schema', f'unrecognised response schema: no condition_id (fields {sorted(row)})')
    if cid.lower() != condition_id.lower():
        return out('invalid', 'the response is for a different condition')
    for field in ('resolved_block', 'resolved_ts_ms'):
        if field not in row:
            return out('unrecognised_schema', f'unrecognised response schema: no {field} (fields {sorted(row)})')
        if not _is_int(row[field]) or row[field] <= 0:
            return out('unrecognised_schema', f'unrecognised response schema: {field} is not a positive integer')
    if row['resolved_ts_ms'] < 10 ** 12:
        return out('unrecognised_schema', 'unrecognised response schema: resolved_ts_ms is not in milliseconds')
    ids = row.get('token_ids')
    if ids is not None and not isinstance(ids, list):
        return out('unrecognised_schema', 'unrecognised response schema: token_ids is not an array')
    if ids and sorted(str(t) for t in ids) != sorted(str(t) for t in tokens):
        return out('invalid', 'provider token ids differ from the archive token mapping')
    pay = row.get('payouts')
    claimed = None
    if pay is not None and ids:
        if not (isinstance(pay, list) and len(pay) == len(ids) and all(isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 for v in pay)
                and sum(pay) > 0):
            return out('unrecognised_schema', 'unrecognised response schema: payouts do not match token_ids')
        claimed = {str(t): v / sum(pay) for t, v in zip(ids, pay)}
    return out('resolution', None, block=row['resolved_block'], resolved_ts=row['resolved_ts_ms'] / 1000., claimed_payouts=claimed)


class Stop(Exception):
    """An external limit (quota) was reached: pending work is preserved and a later run resumes."""


def fetch_record(cid, tokens, *, vike_get, rpc, latest_block, now=None, stored_hint=None):
    """Fetch and verify one condition. `vike_get(path)` does one accounted request and returns parsed JSON.
    `stored_hint` is an earlier provider response that already named a resolution: it is reused, costing no request."""
    now = now or time.time()
    key = proof_key(cid, tokens)
    base = {'key': key, 'chain': CHAIN, 'chain_id': CHAIN_ID, 'contract': CTF, 'condition_id': cid.lower(),
            'token_mapping': [str(t) for t in tokens], 'fetched_at': now, 'parser_version': PARSER_VERSION}
    reused = stored_hint is not None and parse_hint(stored_hint, cid, tokens)['kind'] == 'resolution'
    hint = stored_hint if reused else vike_get(f'/v1/polymarket/settlements/{cid}')
    parsed = parse_hint(hint, cid, tokens)
    base['hint'] = {'kind': parsed['kind'], 'raw_block': parsed.get('block'), 'response': hint, 'reused': reused}

    def pending(reason, retry):
        return base | {'status': 'pending', 'reason': reason, 'retry': retry}
    if parsed['kind'] != 'resolution':
        return pending(parsed['reason'], parsed['kind'] != 'invalid')
    block = parsed['block']
    logs = rpc.call('eth_getLogs', [{'address': CTF, 'fromBlock': hex(max(0, block - 4)), 'toBlock': hex(block + 5), 'topics': [TOPIC, cid]}])
    if len(logs) != 1:
        return pending(f'{len(logs)} matching logs near the reported block', len(logs) == 0)
    log = logs[0]
    if int(log['blockNumber'], 16) != block:
        return pending('the on-chain log is not in the reported resolved_block', False)
    receipt = rpc.call('eth_getTransactionReceipt', [log['transactionHash']])
    proof = {'log': log, 'receipt': receipt, 'latest_block': latest_block, 'condition_id': cid, 'tokens': [str(t) for t in tokens],
             'received_at': now}
    structure = structure_of(cid, tokens)
    if structure == NEGRISK:
        proof['structure'] = base['structure'] = NEGRISK
    try:
        verified = verifier_for(proof.get('structure'))(log, latest_block, cid, tokens, now)
    except (KeyError, TypeError, ValueError) as exc:
        return pending(f'verification failed: {exc}', 'confirmations' in str(exc))
    matches = [x for x in (receipt or {}).get('logs', []) if x.get('logIndex') == log.get('logIndex') and str(x.get('address', '')).lower() == CTF]
    if (receipt or {}).get('status') != '0x1' or len(matches) != 1 or any(matches[0].get(k) != log.get(k) for k in ('data', 'topics', 'transactionHash', 'blockNumber')):
        return pending('receipt does not match the log', False)
    mined = _block_time(rpc, verified['block_number'])
    if mined is None:
        return pending('the resolution block timestamp is unavailable', True)
    if abs(mined - parsed['resolved_ts']) > TIME_TOLERANCE:
        return pending('the provider resolution time differs from the block timestamp', False)
    claimed = parsed['claimed_payouts']
    if claimed is not None and any(abs(claimed[t] - verified['token_payouts'][t]) > 1e-9 for t in claimed):
        return pending('the provider payout conflicts with the on-chain payout', False)
    available = _block_time(rpc, verified['block_number'] + CONFIRMATIONS - 1)
    if available is None or available < mined:
        return pending('the confirmation block timestamp is unavailable', True)
    proof['historical_available_at'] = available
    proof['resolution_block'] = verified['block_number']
    return base | {'status': 'verified', 'tx_hash': log['transactionHash'], 'log_index': log.get('logIndex'),
                   'block_number': verified['block_number'], 'resolved_at': mined, 'historical_available_at': available,
                   'token_payouts': verified['token_payouts'], 'proof_digest': digest({'log': log, 'receipt': receipt}), 'proof': proof}


def _block_time(rpc, number):
    got = rpc.call('eth_getBlockByNumber', [hex(number), False])
    return int(got['timestamp'], 16) if isinstance(got, dict) and 'timestamp' in got else None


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


def retry_allowed(rec, now) -> bool:
    """Bounded retry of a pending record. A record written by an older parser is retried once straight away."""
    if rec.get('status') != 'pending':
        return False
    if rec.get('parser_version') != PARSER_VERSION:
        return True                       # the earlier answer was never understood, whatever it was labelled
    return bool(rec.get('retry')) and rec.get('attempts', 1) < MAX_ATTEMPTS and now - rec['fetched_at'] >= RETRY_COOLDOWN


def settle_conditions(order, tokens_of, cache, engines, *, vike_get, rpc, latest_block, permit, reserve=25, retry_pending=False,
                      stored_hints=None, now=None, fetch=None):
    """Process `order` (outcome-blind priority order) one condition at a time. Stops cleanly when `permit` refuses.
    History is append-only: a retry adds a record, it never rewrites one."""
    report = {'verified': 0, 'cached_hits': 0, 'fetched': 0, 'reused_responses': 0, 'pending': {}, 'applied': 0, 'rejected': 0, 'stopped': None}
    stored_hints = {k.lower(): v for k, v in (stored_hints or {}).items()}
    fetch = fetch or fetch_record
    for cid in order:
        rec = cache.get(cid, tokens_of[cid])
        clock = now or time.time()
        if rec is None or (retry_pending and retry_allowed(rec, clock)):
            stored = stored_hints.get(cid.lower()) or ((rec or {}).get('hint') or {}).get('response')
            reuse = stored is not None and parse_hint(stored, cid, tokens_of[cid])['kind'] == 'resolution'
            if not reuse:
                ok, why = permit(reserve)
                if not ok:
                    report['stopped'] = why
                    break
            prior = rec
            try:
                rec = fetch(cid, tokens_of[cid], vike_get=vike_get, rpc=rpc, latest_block=latest_block, stored_hint=stored if reuse else None, now=now)
            except Stop as exc:
                report['stopped'] = str(exc)
                break
            except RuntimeError as exc:           # chain endpoint refusal or transport failure: stop once, never loop
                report['stopped'] = f'chain read failed, stopping safely: {exc}'
                break
            same = prior is not None and prior.get('parser_version') == PARSER_VERSION
            rec['attempts'] = (prior.get('attempts', 1) + 1) if same else 1
            cache.store(rec)
            report['reused_responses' if reuse else 'fetched'] += 1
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
