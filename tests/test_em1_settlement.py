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


def test_documented_token_id_example():
    from appl.em1_paper.settlement import binary_position_id
    condition = '0x1fad72fae204143ff1c3035e99e7c0f65ea8d5cd9bd1070987bd1a3316f772be'
    collateral = '0x2791bca1f2de4661ed88a30c99a7a9449aa84174'
    assert binary_position_id(condition, 1, collateral) == '98022490269692409998126496127597032490334070080325855126491859374983463996227'
    assert binary_position_id(condition, 2, collateral) == '53831553061883006530739877284105938919721408776239639687877978808906551086026'
    with pytest.raises(ValueError): binary_position_id(condition, 3, collateral)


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
                   {'umaResolutionStatus':'disputed'}, {'outcomePrices':['1','0']}):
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
