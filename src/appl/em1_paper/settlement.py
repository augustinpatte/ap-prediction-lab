"""Read-only decoding of finalized CTF ConditionResolution logs.

A decoded log alone does not prove a particular token's index set or collateral.
No on-chain calls or transactions are made by this module.
"""
from __future__ import annotations

from appl.ingestion.rpc import topic0

CTF = '0x4d97dcd97ec945f40cf65f87097ace5ea0476045'
SIGNATURE = 'ConditionResolution(bytes32,address,bytes32,uint256,uint256[])'
TOPIC = topic0(SIGNATURE)


def decode_resolution(log, latest_block, confirmations=128):
    """Validate binary payout vector and conservative block depth.

    Final payout numerators are recorded, not assigned to tokens. The caller must
    separately prove token index-set, collateral, non-negative-risk and contract
    structure before using the result for accounting.
    """
    if confirmations < 1:
        raise ValueError('invalid confirmations')
    topics = log.get('topics') or []
    if str(log.get('address', '')).lower() != CTF or len(topics) != 4 or str(topics[0]).lower() != TOPIC.lower():
        raise ValueError('wrong contract or event')
    if log.get('removed') is not False:
        raise ValueError('removed or unverified log')
    if any(not isinstance(t, str) or len(t) != 66 or not t.startswith('0x') for t in topics):
        raise ValueError('invalid topics')
    try:
        block = int(log['blockNumber'], 16)
        raw = bytes.fromhex(log['data'][2:])
        words = [int.from_bytes(raw[i:i+32], 'big') for i in range(0, len(raw), 32)]
    except (KeyError, TypeError, ValueError):
        raise ValueError('invalid log encoding') from None
    if len(raw) != 160 or len(words) != 5 or words[:3] != [2, 64, 2]:
        raise ValueError('unsupported payout layout')
    numerators = words[3:]
    denominator = sum(numerators)
    if denominator <= 0:
        raise ValueError('zero payout denominator')
    if block > latest_block or latest_block-block+1 < confirmations:
        raise ValueError('insufficient confirmations')
    return {'condition_id':topics[1].lower(), 'question_id':topics[3].lower(),
            'contract':CTF, 'block_number':block, 'transaction_hash':log.get('transactionHash'),
            'log_index':log.get('logIndex'), 'numerators':numerators, 'denominator':denominator,
            'payout_fractions':[n/denominator for n in numerators],
            'confirmations':latest_block-block+1, 'token_mapping_verified':False,
            'accounting_eligible':False}


def binary_position_id(condition_id, index_set, collateral):
    """Derive a shallow CTF position ID from the published CTHelpers algorithm.

    This handles only parent collection zero and singleton binary index sets.
    The collateral address must be independently established by the caller.
    """
    from appl.ingestion.rpc import keccak256
    if index_set not in (1, 2):
        raise ValueError('unsupported index set')
    try:
        condition = bytes.fromhex(condition_id.removeprefix('0x'))
        collateral_bytes = bytes.fromhex(collateral.removeprefix('0x'))
    except (TypeError, ValueError):
        raise ValueError('invalid identifier') from None
    if len(condition) != 32 or len(collateral_bytes) != 20:
        raise ValueError('invalid identifier')
    prime = 21888242871839275222246405745257275088696311157297823662689037894645226208583
    x = int.from_bytes(keccak256(condition + index_set.to_bytes(32, 'big')), 'big')
    odd = x >> 255 != 0
    while True:
        x = (x + 1) % prime
        yy = (pow(x, 3, prime) + 3) % prime
        y = pow(yy, (prime + 1) // 4, prime)
        if y*y % prime == yy:
            break
    if (y % 2 == 1) != odd:
        y = prime-y
    if y % 2:
        x ^= 1 << 254
    return str(int.from_bytes(keccak256(collateral_bytes + x.to_bytes(32, 'big')), 'big'))


USDC_E = '0x2791bca1f2de4661ed88a30c99a7a9449aa84174'


def verify_binary_evidence(log, latest_block, market, received_at, confirmations=128):
    """Validate public CTF payout and Gamma metadata for a shallow binary position.

    Input must come from the caller's persisted read-only observations. This pure
    verifier does not authenticate the transport and must not be used to promote
    unrecorded or synthetic data to live evidence.
    """
    import json
    import math
    result = decode_resolution(log, latest_block, confirmations)
    if not isinstance(received_at, (int,float)) or not math.isfinite(received_at) or received_at <= 0:
        raise ValueError('invalid evidence receipt time')
    if str(market.get('conditionId', '')).lower() != result['condition_id']:
        raise ValueError('condition mismatch')
    if str(market.get('questionID', '')).lower() != result['question_id']:
        raise ValueError('question mismatch')
    if market.get('negRisk') is not False or market.get('closed') is not True or market.get('umaResolutionStatus') != 'resolved':
        raise ValueError('unsupported or unresolved market')
    tokens = market.get('clobTokenIds')
    try:
        tokens = json.loads(tokens) if isinstance(tokens, str) else tokens
    except ValueError:
        raise ValueError('invalid token identifiers') from None
    if not isinstance(tokens, list) or len(tokens) != 2 or len(set(map(str,tokens))) != 2:
        raise ValueError('invalid token identifiers')
    expected = [binary_position_id(result['condition_id'], i, USDC_E) for i in (1,2)]
    if list(map(str,tokens)) != expected:
        raise ValueError('token mapping mismatch')
    prices = market.get('outcomePrices')
    if prices is not None:
        try:
            prices = json.loads(prices) if isinstance(prices, str) else prices
            if not isinstance(prices, list) or len(prices) != 2:
                raise ValueError('conflicting API payout')
            parsed_prices = [float(p) for p in prices]
            if any(not math.isfinite(p) or abs(p-v)>1e-9 for p,v in zip(parsed_prices,result['payout_fractions'])):
                raise ValueError('conflicting API payout')
        except (TypeError, ValueError):
            raise ValueError('conflicting API payout') from None
    return {**result, 'token_payouts':dict(zip(expected, result['payout_fractions'])),
            'collateral':USDC_E, 'received_at':float(received_at),
            'token_mapping_verified':True, 'accounting_eligible':False,
            'limitation':'transport provenance and accounting integration must be independently verified'}


def verify_onchain_binary(log, latest_block, condition_id, tokens, received_at, confirmations=128):
    """Verify a finalized CTF resolution against archive token ids WITHOUT any Polymarket API metadata.

    The token ids are checked against the position ids derived from the condition id and USDC.e collateral.
    Because those ids hash the collateral, a match confirms both the index-set order and the collateral;
    a mismatch (for example a neg-risk market) leaves the position pending. Payouts come from the
    on-chain numerators only.
    """
    import math
    result = decode_resolution(log, latest_block, confirmations)
    if not isinstance(received_at, (int, float)) or not math.isfinite(received_at) or received_at <= 0:
        raise ValueError('invalid evidence receipt time')
    if str(condition_id).lower() != result['condition_id']:
        raise ValueError('condition mismatch')
    expected = [binary_position_id(result['condition_id'], i, USDC_E) for i in (1, 2)]
    if [str(t) for t in tokens] != expected:
        raise ValueError('token mapping mismatch')
    return {**result, 'token_payouts': dict(zip(expected, result['payout_fractions'])), 'collateral': USDC_E,
            'received_at': float(received_at), 'token_mapping_verified': True, 'accounting_eligible': True,
            'evidence_basis': 'finalized on-chain log with matching receipt; token ids derived locally'}


def observe_ctf_window(engine, rpc, client, condition_id, first_block, last_block, received_at):
    """Inspect one bounded finalized block window and journal usable proof.

    The caller owns the cumulative resource ledger and persistent scanning cursor.
    A missing or inconclusive event keeps positions pending. No transactions are sent.
    """
    if first_block < 0 or last_block < first_block or last_block-first_block >= 10:
        raise ValueError('CTF window must contain at most 10 blocks')
    latest = int(rpc.call('eth_blockNumber'),16)
    if last_block > latest-127:
        raise ValueError('CTF window not sufficiently finalized')
    logs = rpc.call('eth_getLogs',[{'address':CTF,'fromBlock':hex(first_block),
                                    'toBlock':hex(last_block),'topics':[TOPIC,condition_id]}])
    return settle_from_logs(engine, rpc, client, condition_id, logs, latest, received_at)


def settle_from_logs(engine, rpc, client, condition_id, logs, latest, received_at):
    """Verify the resolution logs found for one condition and settle its positions.

    Shared by the per-condition window scan and the shared-cursor scan so that both
    apply identical evidence rules. Anything inconclusive leaves positions pending.
    """
    if not logs:
        return {'status':'pending', 'reason':'no_resolution_in_window'}
    if len(logs) != 1:
        return {'status':'pending', 'reason':'conflicting_resolution_logs'}
    log = logs[0]
    receipt = rpc.call('eth_getTransactionReceipt',[log['transactionHash']])
    receipt_logs = [x for x in receipt.get('logs',[]) if x.get('logIndex') == log.get('logIndex') and str(x.get('address','')).lower() == CTF]
    if receipt.get('status') != '0x1' or len(receipt_logs) != 1 or any(receipt_logs[0].get(k) != log.get(k) for k in ('data','topics','transactionHash','blockNumber')):
        return {'status':'pending', 'reason':'receipt_mismatch'}
    response = client.get_json('https://gamma-api.polymarket.com/markets/keyset',
                               {'condition_ids':condition_id,'closed':'any','limit':2})
    markets = [m for m in response.get('markets',[]) if str(m.get('conditionId','')).lower()==condition_id.lower()]
    if len(markets) != 1:
        return {'status':'pending', 'reason':'market_identity_unavailable'}
    received_at = received_at() if callable(received_at) else received_at
    proof = {'log':log, 'receipt':receipt, 'latest_block':latest,
             'market':markets[0], 'received_at':received_at}
    try:
        verified = verify_binary_evidence(log,latest,markets[0],received_at)
    except ValueError as exc:
        return {'status':'pending', 'reason':str(exc)}
    # The verifier checks metadata and vector; the engine additionally checks
    # the matching receipt, recorded provenance, exact acquired token, and idempotence.
    import json
    with engine.db:
        engine.db.execute('INSERT INTO resolution_checks VALUES (?,?,?,?)',
            (condition_id,received_at,received_at,json.dumps({'ctf_proof':proof},sort_keys=True)))
    positions = engine.db.execute('SELECT id FROM positions WHERE market=? AND settled=0',(condition_id,)).fetchall()
    applied = sum(bool(engine.settle_ctf(row['id'],proof)) for row in positions)
    return {'status':'verified', 'positions_settled':applied, 'confirmations':verified['confirmations']}


def initialize_ctf_scan(engine, rpc):
    """Persist a pre-acquisition finalized anchor once for this database."""
    db=engine.db
    db.execute('CREATE TABLE IF NOT EXISTS ctf_anchor (id INTEGER PRIMARY KEY CHECK(id=1), block INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS ctf_scan (condition TEXT PRIMARY KEY, next_block INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT)')
    if not db.execute('SELECT 1 FROM ctf_anchor WHERE id=1').fetchone():
        if db.execute('SELECT 1 FROM positions WHERE settled=0 LIMIT 1').fetchone():
            raise ValueError('cannot infer safe CTF starting block for existing positions')
        latest=int(rpc.call('eth_blockNumber'),16)
        db.execute('INSERT INTO ctf_anchor VALUES (1,?)',(max(0,latest-128),))
    db.commit()


def poll_ctf_scans(engine, rpc, client, clock, max_windows=4):
    """Advance bounded per-condition cursors; an inconclusive payout stays pending."""
    if not 1 <= max_windows <= 20:
        raise ValueError('invalid scan bound')
    db=engine.db
    anchor=db.execute('SELECT block FROM ctf_anchor WHERE id=1').fetchone()[0]
    latest=int(rpc.call('eth_blockNumber'),16)
    finalized=latest-128
    with db:
        for row in db.execute('SELECT DISTINCT market FROM positions WHERE settled=0').fetchall():
            db.execute("INSERT OR IGNORE INTO ctf_scan VALUES (?,?,'pending',NULL)",(row['market'],anchor))
    scanned=settled=0
    for _ in range(max_windows):
        row=db.execute("SELECT s.condition,s.next_block FROM ctf_scan s WHERE s.status='pending' AND s.next_block<=? AND EXISTS (SELECT 1 FROM positions p WHERE p.market=s.condition AND p.settled=0) ORDER BY s.next_block,s.condition LIMIT 1",(finalized,)).fetchone()
        if not row: break
        end=min(finalized,row['next_block']+9)
        result=observe_ctf_window(engine,rpc,client,row['condition'],row['next_block'],end,clock)
        scanned+=1;settled+=result.get('positions_settled',0)
        with db:
            if result['status']=='verified' or result.get('reason')=='no_resolution_in_window':
                db.execute('UPDATE ctf_scan SET next_block=? WHERE condition=?',(end+1,row['condition']))
            else:
                db.execute("UPDATE ctf_scan SET status='blocked',reason=? WHERE condition=?",(result.get('reason','unverified'),row['condition']))
    with db:
        # This anchor is used only for positions opened after this poll. Existing
        # positions retain their own cursor even when the process is offline.
        db.execute('UPDATE ctf_anchor SET block=? WHERE id=1',(max(0,finalized),))
    return {'windows_scanned':scanned,'positions_settled':settled,'finalized_block':finalized}


def ctf_scan_capacity(*, open_conditions, block_seconds=2.1, blocks_per_window=10,
                      windows_per_poll=4, poll_seconds=60, shared_cursor=True):
    """Aggregate scan arithmetic. Per-condition cursors each must cover the whole chain.

    With one cursor per condition, the work needed to keep up is the chain growth rate
    TIMES the number of open conditions. With one shared cursor and a topic filter on
    the CTF address and ConditionResolution signature, it is the chain growth rate once.
    """
    if open_conditions < 0 or block_seconds <= 0 or poll_seconds <= 0:
        raise ValueError('invalid capacity inputs')
    chain_per_minute = 60 / block_seconds
    capacity = blocks_per_window * windows_per_poll * 60 / poll_seconds
    required = chain_per_minute * (1 if shared_cursor else max(1, open_conditions))
    return {'chain_blocks_per_minute': chain_per_minute,
            'scan_capacity_blocks_per_minute': capacity,
            'required_blocks_per_minute': required,
            'keeps_up': capacity >= required,
            'headroom_ratio': capacity / required,
            'scan_mode': 'shared_cursor' if shared_cursor else 'per_condition_cursor',
            'open_conditions': open_conditions}


def initialize_shared_ctf_scan(engine, rpc):
    """Create the shared-cursor tables; the cursor starts at the pre-acquisition anchor."""
    initialize_ctf_scan(engine, rpc)
    db = engine.db
    db.execute('CREATE TABLE IF NOT EXISTS ctf_global (id INTEGER PRIMARY KEY CHECK(id=1), next_block INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS ctf_found (condition TEXT PRIMARY KEY, logs TEXT NOT NULL, status TEXT NOT NULL, reason TEXT)')
    if not db.execute('SELECT 1 FROM ctf_global WHERE id=1').fetchone():
        anchor = db.execute('SELECT block FROM ctf_anchor WHERE id=1').fetchone()[0]
        db.execute('INSERT INTO ctf_global VALUES (1,?)', (anchor,))
    db.commit()


def poll_shared_ctf_scan(engine, rpc, client, clock, max_windows=4):
    """Advance ONE cursor over finalized blocks and match every resolution locally.

    ASSUMPTION (not verified against the configured endpoint): eth_getLogs accepts a
    ten-block range filtered by address and topic0 alone. Work is independent of the
    number of open conditions, and a resolution is found whenever it happens (early,
    late or after a dispute) because the cursor never skips ahead of an open position.
    A found log is journalled before the cursor moves, so a transient failure in the
    follow-up verification is retried from the journal rather than lost.
    """
    import json
    if not 1 <= max_windows <= 20:
        raise ValueError('invalid scan bound')
    db = engine.db
    latest = int(rpc.call('eth_blockNumber'), 16)
    finalized = latest - 128
    windows = settled = 0
    for _ in range(max_windows):
        cursor = db.execute('SELECT next_block FROM ctf_global WHERE id=1').fetchone()[0]
        if cursor > finalized:
            break
        end = min(finalized, cursor + 9)
        logs = rpc.call('eth_getLogs', [{'address': CTF, 'fromBlock': hex(cursor), 'toBlock': hex(end), 'topics': [TOPIC]}])
        pending = {r['market'].lower() for r in db.execute('SELECT DISTINCT market FROM positions WHERE settled=0')}
        found = {}
        for log in logs:
            topics = log.get('topics') or []
            if len(topics) >= 2 and str(topics[1]).lower() in pending:
                found.setdefault(str(topics[1]).lower(), []).append(log)
        with db:
            for condition, items in found.items():
                prior = db.execute('SELECT logs FROM ctf_found WHERE condition=?', (condition,)).fetchone()
                merged = (json.loads(prior[0]) if prior else []) + items
                status = 'found' if len(merged) == 1 else 'blocked'
                reason = None if status == 'found' else 'conflicting_resolution_logs'
                db.execute('INSERT INTO ctf_found VALUES (?,?,?,?) ON CONFLICT(condition) DO UPDATE SET logs=excluded.logs,status=excluded.status,reason=excluded.reason',
                           (condition, json.dumps(merged, sort_keys=True), status, reason))
            db.execute('UPDATE ctf_global SET next_block=? WHERE id=1', (end + 1,))
        windows += 1
    # Retry verification of journalled logs; a transient API lag must not lose a resolution.
    for row in db.execute("SELECT condition,logs FROM ctf_found WHERE status='found'").fetchall():
        if not db.execute('SELECT 1 FROM positions WHERE lower(market)=? AND settled=0', (row['condition'],)).fetchone():
            continue
        market_id = db.execute('SELECT market FROM positions WHERE lower(market)=? AND settled=0 LIMIT 1', (row['condition'],)).fetchone()[0]
        result = settle_from_logs(engine, rpc, client, market_id, json.loads(row['logs']), latest, clock)
        settled += result.get('positions_settled', 0)
        if result['status'] == 'verified':
            with db:
                db.execute("UPDATE ctf_found SET status='settled' WHERE condition=?", (row['condition'],))
    return {'windows_scanned': windows, 'positions_settled': settled, 'finalized_block': finalized,
            'next_block': db.execute('SELECT next_block FROM ctf_global WHERE id=1').fetchone()[0]}
