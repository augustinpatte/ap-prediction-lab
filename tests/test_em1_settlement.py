import pytest
from appl.em1_paper.settlement import CTF, TOPIC, decode_resolution


def resolution(a=1, b=0):
    words = [2, 64, 2, a, b]
    return {'address':CTF, 'topics':[TOPIC, '0x'+'11'*32, '0x'+'00'*32, '0x'+'22'*32],
            'data':'0x'+''.join(x.to_bytes(32, 'big').hex() for x in words),
            'blockNumber':hex(100), 'removed':False, 'transactionHash':'0xabc', 'logIndex':'0x0'}


def test_binary_and_fractional_payouts_are_decoded_but_not_settled():
    for a,b,expected in [(1,0,[1,0]), (0,1,[0,1]), (1,1,[.5,.5])]:
        result = decode_resolution(resolution(a,b), 300)
        assert result['payout_fractions'] == expected
        assert not result['accounting_eligible'] and not result['token_mapping_verified']


def test_rejects_wrong_contract_unfinalized_removed_and_bad_vector():
    for log in [dict(resolution(), address='0x0'), dict(resolution(), removed=True), resolution(0,0),
                dict(resolution(), data='0x00')]:
        with pytest.raises(ValueError): decode_resolution(log, 300)
    with pytest.raises(ValueError, match='confirmations'): decode_resolution(resolution(), 100)


def test_position_id_rejects_unsupported_index_set():
    from appl.em1_paper.settlement import binary_position_id
    with pytest.raises(ValueError):
        binary_position_id('0x'+'00'*32,3,'0x'+'00'*20)


def test_ctf_mapping_and_conflicting_public_evidence():
    from appl.em1_paper.settlement import USDC_E, binary_position_id, verify_binary_evidence
    log = resolution(1,1)
    cid=log['topics'][1]
    tokens=[binary_position_id(cid, i, USDC_E) for i in (1,2)]
    market={'conditionId':cid,'questionID':log['topics'][3],'negRisk':False,'closed':True,
            'umaResolutionStatus':'resolved','clobTokenIds':tokens,'outcomePrices':['0.5','0.5']}
    evidence=verify_binary_evidence(log,300,market,1000)
    assert evidence['token_payouts'] == {tokens[0]:.5,tokens[1]:.5}
    assert evidence['token_mapping_verified'] and not evidence['accounting_eligible']
    for change in ({'negRisk':True}, {'conditionId':'0x'+'33'*32}, {'clobTokenIds':tokens[::-1]},
                   {'umaResolutionStatus':'disputed'}, {'outcomePrices':['1','0']},
                   {'outcomePrices':['NaN','0.5']}, {'outcomePrices':['0.5','Infinity']}):
        with pytest.raises(ValueError): verify_binary_evidence(log,300,market | change,1000)


def test_verified_ctf_evidence_applies_once_to_controlled_position(tmp_path):
    import json
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.settlement import USDC_E, binary_position_id
    log=resolution(1,1); cid=log['topics'][1]; tokens=[binary_position_id(cid,i,USDC_E) for i in (1,2)]
    market={'conditionId':cid,'questionID':log['topics'][3], 'negRisk':False, 'closed':True,
            'umaResolutionStatus':'resolved','clobTokenIds':tokens,'outcomePrices':['0.5','0.5']}
    proof={'log':log,'latest_block':300,'market':market,'received_at':1000,
           'receipt':{'status':'0x1','logs':[log]}}
    e=Engine(tmp_path/'controlled.db',None)
    position={'shares':20,'total_acquisition_cost':12,'token_id':tokens[1],'opened_at':500}
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('p','P0-T300',cid,'e',json.dumps(position)))
        e.db.execute("UPDATE cash SET amount=988 WHERE arm='P0-T300'")
    assert e.settle_ctf('p',proof)
    assert not e.settle_ctf('p',proof)
    assert e.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0] == pytest.approx(998)
    result=json.loads(e.db.execute('SELECT payload FROM settlements').fetchone()[0])
    assert result['payout']==10 and result['realized_pnl']==-2
    e.close()


def test_observation_service_records_and_applies_proof(tmp_path):
    import json
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.settlement import USDC_E, binary_position_id, observe_ctf_window
    log=resolution(); cid=log['topics'][1]; tokens=[binary_position_id(cid,i,USDC_E) for i in (1,2)]
    market={'conditionId':cid,'questionID':log['topics'][3], 'negRisk':False,'closed':True,
            'umaResolutionStatus':'resolved','clobTokenIds':tokens,'outcomePrices':['1','0']}
    class RPC:
        def call(self, method, params=None):
            if method=='eth_blockNumber': return hex(300)
            if method=='eth_getLogs': return [log]
            if method=='eth_getTransactionReceipt': return {'status':'0x1','logs':[log]}
            raise AssertionError(method)
    class HTTP:
        def get_json(self, url, params): return {'markets':[market]}
    e=Engine(tmp_path/'observed.db',None,strict_observations=True)
    e.db.execute('CREATE TABLE resolution_checks (market TEXT, started REAL, received REAL, payload TEXT)')
    pos={'shares':20,'total_acquisition_cost':12,'token_id':tokens[0],'opened_at':500}
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('p','P0-T300',cid,'e',json.dumps(pos)))
        e.db.execute("UPDATE cash SET amount=988 WHERE arm='P0-T300'")
    result=observe_ctf_window(e,RPC(),HTTP(),cid,100,100,1000)
    assert result['positions_settled']==1
    assert e.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1008
    assert observe_ctf_window(e,RPC(),HTTP(),cid,100,100,1001)['positions_settled']==0
    with pytest.raises(ValueError): observe_ctf_window(e,RPC(),HTTP(),cid,0,10,1000)
    e.close()


def test_ctf_scan_cursor_survives_restart_and_advances_only_empty_windows(tmp_path):
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.settlement import initialize_ctf_scan, poll_ctf_scans
    class RPC:
        latest=300
        def call(self, method, params=None):
            if method=='eth_blockNumber': return hex(self.latest)
            if method=='eth_getLogs': return []
            raise AssertionError(method)
    class HTTP: pass
    rpc=RPC(); path=tmp_path/'scan.db'; e=Engine(path,None)
    initialize_ctf_scan(e,rpc)
    import json
    with e.db: e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('p','P0-T300','0x'+'11'*32,'e',json.dumps({'shares':1})))
    rpc.latest=320
    out=poll_ctf_scans(e,rpc,HTTP(),lambda:1000,max_windows=1)
    assert out['windows_scanned']==1
    assert e.db.execute('SELECT next_block FROM ctf_scan').fetchone()[0]==182
    e.close();e=Engine(path,None);initialize_ctf_scan(e,rpc)
    poll_ctf_scans(e,rpc,HTTP(),lambda:1001,max_windows=1)
    assert e.db.execute('SELECT next_block FROM ctf_scan').fetchone()[0]==192
    e.close()


def test_missing_anchor_refuses_unsafe_resume(tmp_path):
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.settlement import initialize_ctf_scan
    class RPC:
        def call(self,*args): raise AssertionError('must refuse before RPC')
    e=Engine(tmp_path/'old.db',None)
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('p','P0-T300','c','e','{}'))
    with pytest.raises(ValueError, match='safe CTF starting block'):
        initialize_ctf_scan(e,RPC())
    e.close()


def test_observation_refuses_receipt_mismatch_without_settlement(tmp_path):
    import json
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.settlement import observe_ctf_window
    log=resolution(); cid=log['topics'][1]
    class RPC:
        def call(self, method, params=None):
            if method=='eth_blockNumber': return hex(300)
            if method=='eth_getLogs': return [log]
            if method=='eth_getTransactionReceipt': return {'status':'0x0','logs':[log]}
            raise AssertionError(method)
    class HTTP:
        def get_json(self,*args): raise AssertionError('receipt must be checked first')
    e=Engine(tmp_path/'bad-receipt.db',None,strict_observations=True)
    e.db.execute('CREATE TABLE resolution_checks (market TEXT, started REAL, received REAL, payload TEXT)')
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('p','P0-T300',cid,'e',json.dumps({'shares':1})))
    assert observe_ctf_window(e,RPC(),HTTP(),cid,100,100,1000)['reason']=='receipt_mismatch'
    assert e.db.execute('SELECT settled FROM positions').fetchone()[0]==0
    assert e.db.execute('SELECT count(*) FROM resolution_checks').fetchone()[0]==0
    e.close()


def _shared_scan_world(tmp_path, conditions=3, resolve_at=None, api_ready_after=0):
    """Engine with open positions in several conditions and a fake chain."""
    import json
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.settlement import USDC_E, binary_position_id, initialize_shared_ctf_scan
    worlds = []
    for i in range(conditions):
        cid = '0x' + f'{i + 1:02x}' * 32
        tokens = [binary_position_id(cid, k, USDC_E) for k in (1, 2)]
        worlds.append((cid, tokens))

    def make_log(cid, block, payout=(1, 0), index=0):
        words = [2, 64, 2, *payout]
        return {'address': CTF, 'topics': [TOPIC, cid, '0x' + '00' * 32, '0x' + '22' * 32],
                'data': '0x' + ''.join(x.to_bytes(32, 'big').hex() for x in words),
                'blockNumber': hex(block), 'removed': False, 'transactionHash': '0xabc' + str(block),
                'logIndex': hex(index)}

    class RPC:
        latest = 1000
        logs = []
        calls = 0
        def call(self, method, params=None):
            if method == 'eth_blockNumber':
                return hex(self.latest)
            if method == 'eth_getLogs':
                self.calls += 1
                f = params[0]
                lo, hi = int(f['fromBlock'], 16), int(f['toBlock'], 16)
                assert hi - lo <= 9 and f['topics'] == [TOPIC] and f['address'] == CTF
                return [l for l in self.logs if lo <= int(l['blockNumber'], 16) <= hi]
            if method == 'eth_getTransactionReceipt':
                hash_ = params[0]
                return {'status': '0x1', 'logs': [l for l in self.logs if l['transactionHash'] == hash_]}
            raise AssertionError(method)

    class HTTP:
        ready = True
        def get_json(self, url, params):
            cid = params['condition_ids']
            tokens = dict(worlds)[cid]
            status = 'resolved' if self.ready else 'proposed'
            data = next(l['data'] for l in rpc.logs if l['topics'][1] == cid)
            nums = [int(data[2 + 64 * k:2 + 64 * (k + 1)], 16) for k in (3, 4)]
            prices = [str(n / sum(nums)) for n in nums]
            return {'markets': [{'conditionId': cid, 'questionID': '0x' + '22' * 32, 'negRisk': False, 'closed': True,
                                 'umaResolutionStatus': status, 'clobTokenIds': tokens, 'outcomePrices': prices}]}

    rpc = RPC()
    e = Engine(tmp_path / 'shared.db', None)
    initialize_shared_ctf_scan(e, rpc)
    e.db.execute('CREATE TABLE IF NOT EXISTS resolution_checks (market TEXT, started REAL, received REAL, payload TEXT)')
    with e.db:
        for i, (cid, tokens) in enumerate(worlds):
            pos = {'shares': 20, 'total_acquisition_cost': 12, 'token_id': tokens[0], 'opened_at': 500}
            e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)', (f'p{i}', 'P0-T300', cid, f'e{i}', json.dumps(pos)))
            e.db.execute("UPDATE cash SET amount=amount-12 WHERE arm='P0-T300'")
    return e, rpc, HTTP(), worlds, make_log


def test_shared_cursor_work_does_not_grow_with_open_conditions(tmp_path):
    from appl.em1_paper.settlement import poll_shared_ctf_scan
    few_dir = tmp_path / 'a'; few_dir.mkdir()
    few = _shared_scan_world(few_dir, conditions=1)
    many_dir = tmp_path / 'b'; many_dir.mkdir()
    many = _shared_scan_world(many_dir, conditions=12)
    for e, rpc, http, worlds, make in (few, many):
        rpc.latest = 1200
        out = poll_shared_ctf_scan(e, rpc, http, lambda: 1000, max_windows=20)
        assert out['windows_scanned'] > 0
    assert few[1].calls == many[1].calls          # one getLogs per window, not one per condition


def test_late_early_and_fractional_resolutions_each_settle_once(tmp_path):
    from appl.em1_paper.settlement import poll_shared_ctf_scan
    e, rpc, http, worlds, make = _shared_scan_world(tmp_path, conditions=3)
    rpc.latest = 1300
    # early (just after the anchor), late (hundreds of blocks later) and a 50/50 split
    rpc.logs = [make(worlds[0][0], 880), make(worlds[1][0], 985), make(worlds[2][0], 890, payout=(1, 1))]
    for _ in range(30):
        poll_shared_ctf_scan(e, rpc, http, lambda: 2000, max_windows=20)
    cash = e.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]
    assert e.db.execute('SELECT count(*) FROM positions WHERE settled=1').fetchone()[0] == 3
    # three 20-share positions on the first token: wins pay 20 and 20, the 50/50 split pays 10
    assert cash == pytest.approx(1000 - 36 + 20 + 20 + 10)
    again = poll_shared_ctf_scan(e, rpc, http, lambda: 2001, max_windows=20)
    assert again['positions_settled'] == 0
    assert e.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0] == pytest.approx(cash)


def test_resolution_before_api_catches_up_is_retried_not_lost(tmp_path):
    from appl.em1_paper.settlement import poll_shared_ctf_scan
    e, rpc, http, worlds, make = _shared_scan_world(tmp_path, conditions=1)
    rpc.latest = 1300
    rpc.logs = [make(worlds[0][0], 880)]
    http.ready = False
    for _ in range(30):
        poll_shared_ctf_scan(e, rpc, http, lambda: 2000, max_windows=20)
    assert e.db.execute('SELECT count(*) FROM positions WHERE settled=1').fetchone()[0] == 0
    cursor_after = e.db.execute('SELECT next_block FROM ctf_global').fetchone()[0]
    assert cursor_after > 880                    # the cursor moved on, so the log must be journalled
    http.ready = True
    poll_shared_ctf_scan(e, rpc, http, lambda: 2002, max_windows=1)
    assert e.db.execute('SELECT count(*) FROM positions WHERE settled=1').fetchone()[0] == 1


def test_conflicting_resolution_logs_stay_pending(tmp_path):
    from appl.em1_paper.settlement import poll_shared_ctf_scan
    e, rpc, http, worlds, make = _shared_scan_world(tmp_path, conditions=1)
    rpc.latest = 1300
    rpc.logs = [make(worlds[0][0], 880, (1, 0)), make(worlds[0][0], 881, (0, 1), index=1)]
    for _ in range(30):
        poll_shared_ctf_scan(e, rpc, http, lambda: 2000, max_windows=20)
    assert e.db.execute('SELECT count(*) FROM positions WHERE settled=1').fetchone()[0] == 0
    assert e.db.execute("SELECT status FROM ctf_found").fetchone()[0] == 'blocked'


def test_shared_cursor_survives_restart(tmp_path):
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.settlement import poll_shared_ctf_scan, initialize_shared_ctf_scan
    e, rpc, http, worlds, make = _shared_scan_world(tmp_path, conditions=1)
    rpc.latest = 1300
    poll_shared_ctf_scan(e, rpc, http, lambda: 1000, max_windows=2)
    cursor = e.db.execute('SELECT next_block FROM ctf_global').fetchone()[0]
    e.close()
    e2 = Engine(tmp_path / 'shared.db', None)
    initialize_shared_ctf_scan(e2, rpc)
    assert e2.db.execute('SELECT next_block FROM ctf_global').fetchone()[0] == cursor
    e2.close()


def test_onchain_settlement_needs_matching_receipt_tokens_and_applies_once(tmp_path):
    import json
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.settlement import USDC_E, binary_position_id
    log = resolution(1, 0); cid = log['topics'][1]; tokens = [binary_position_id(cid, i, USDC_E) for i in (1, 2)]
    proof = {'log': log, 'receipt': {'status': '0x1', 'logs': [log]}, 'latest_block': 400, 'condition_id': cid,
             'tokens': tokens, 'received_at': 1000}
    e = Engine(tmp_path / 'c.db', None)
    pos = {'shares': 20, 'total_acquisition_cost': 12, 'token_id': tokens[1], 'opened_at': 500}
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)', ('p', 'P0-T300', cid, 'e', json.dumps(pos)))
        e.db.execute("UPDATE cash SET amount=988 WHERE arm='P0-T300'")
    bad_tokens = dict(proof, tokens=['1', '2'])                      # neg-risk or wrong mapping stays pending
    assert not e.settle_onchain('p', bad_tokens)
    bad_receipt = dict(proof, receipt={'status': '0x0', 'logs': [log]})
    assert not e.settle_onchain('p', bad_receipt)
    assert not e.settle_onchain('p', dict(proof, latest_block=110))   # insufficient confirmations
    assert e.settle_onchain('p', proof)
    assert not e.settle_onchain('p', proof)
    assert e.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0] == pytest.approx(988)  # losing token pays 0
    s = json.loads(e.db.execute('SELECT payload FROM settlements').fetchone()[0])
    assert s['realized_pnl'] == -12 and s['source'] == 'ctf_finalized_log_onchain'
    e.close()
