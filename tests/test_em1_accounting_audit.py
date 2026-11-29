import json
import pytest
from appl.em1_paper.accounting_audit import inspect_accounting
from appl.em1_paper.engine import Engine


def test_audit_reconciles_cash_and_detects_tampering_without_writes(tmp_path):
    path=tmp_path/'audit.db';e=Engine(path,None)
    e.admit({'id':'m','event_id':'e','end':10000,'category':'sports','tokens':['1','2'],'outcomes':['A','B']},0)
    decision={'token_id':'1','arm':'P0-T300','market':'m','event_id':'e'}
    position={'token_id':'1','market':'m','event_id':'e','shares':20,'acquisition_notional':10,'fees':.2,
              'total_acquisition_cost':10.2}
    execution={'executed':True,'token_id':'1','total_acquisition_cost':10.2}
    with e.db:
        e.db.execute('INSERT INTO decisions VALUES (?,?,?,?,?)',('p','m','1h','P0-T300',json.dumps(decision)))
        e.db.execute('INSERT INTO executions VALUES (?,?)',('p',json.dumps(execution)))
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('p','P0-T300','m','e',json.dumps(position)))
        e.db.execute("UPDATE cash SET amount=989.8 WHERE arm='P0-T300'")
    e.close();before=path.read_bytes()
    result=inspect_accounting(path)
    assert result['passed'] and result['portfolios']['P0-T300']['committed']==10.2
    assert result['portfolios']['P0-T300']['expected_cash']==pytest.approx(989.8)
    assert path.read_bytes()==before
    e=Engine(path,None)
    with e.db:
        e.db.execute('UPDATE positions SET settled=1 WHERE id=?',('p',))
        e.db.execute('INSERT INTO settlements VALUES (?,?)',('p',json.dumps({'payout':20,'realized_pnl':9.8})))
        e.db.execute("UPDATE cash SET amount=1009.8 WHERE arm='P0-T300'")
    e.close()
    assert inspect_accounting(path)['passed']
    e=Engine(path,None)
    with e.db: e.db.execute("UPDATE cash SET amount=1010 WHERE arm='P0-T300'")
    e.close()
    assert inspect_accounting(path)['errors']['cash_mismatch']==1


def test_audit_detects_orphan_and_token_mismatch(tmp_path):
    path=tmp_path/'bad.db';e=Engine(path,None)
    e.admit({'id':'m','event_id':'e','end':10000,'category':'sports','tokens':['1','2'],'outcomes':['A','B']},0)
    position={'token_id':'3','market':'m','event_id':'e','shares':20,'acquisition_notional':10,'fees':0,
              'total_acquisition_cost':10}
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('p','P0-T300','m','e',json.dumps(position)))
        e.db.execute('INSERT INTO settlements VALUES (?,?)',('orphan',json.dumps({'payout':1})))
    e.close()
    errors=inspect_accounting(path)['errors']
    assert errors['market_token_mismatch']==1 and errors['orphan_settlement']==1
    assert errors['decision_identity_mismatch']==1 and errors['execution_mismatch']==1
    assert errors['cash_mismatch']==1


def test_audit_detects_p1_duplicate_market_and_p2_event_cap(tmp_path):
    path=tmp_path/'caps.db';e=Engine(path,None)
    e.admit({'id':'m','event_id':'e','end':10000,'category':'sports','tokens':['1','2'],'outcomes':['A','B']},0)
    with e.db:
        for arm in ('P1-T300','P2-T300'):
            for index in range(2):
                ident=arm+str(index)
                position={'token_id':'1','market':'m','event_id':'e','shares':60,'acquisition_notional':30,'fees':0,
                          'total_acquisition_cost':30}
                decision={'token_id':'1','arm':arm,'market':'m','event_id':'e'}
                execution={'executed':True,'token_id':'1','total_acquisition_cost':30}
                e.db.execute('INSERT INTO decisions VALUES (?,?,?,?,?)',(ident,'m',str(index),arm,json.dumps(decision)))
                e.db.execute('INSERT INTO executions VALUES (?,?)',(ident,json.dumps(execution)))
                e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',(ident,arm,'m','e',json.dumps(position)))
            e.db.execute('UPDATE cash SET amount=940 WHERE arm=?',(arm,))
    e.close();errors=inspect_accounting(path)['errors']
    assert errors=={'p1_multiple_open_market':1,'p2_event_cap':1}


def test_audit_accepts_actual_engine_acquisition_and_settlement(tmp_path):
    from pathlib import Path
    from appl.entry_models.em1 import Bundle
    manifest=json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    path=tmp_path/'real-engine.db';e=Engine(path,Bundle.from_state(manifest['body']['entry_model']))
    e.admit({'id':'m','event_id':'e','end':10000,'category':'politics','tokens':['1','2'],'outcomes':['A','B']},0)
    def book(t): return {'verified':True,'received_at':t,'bids':[[.09,1000]],'asks':[[.1,1000]]}
    ref={'value':.5,'source':'synthetic','convention':'original','timestamp':6400,'received_at':6400}
    e.evaluate('m','1h',6400,ref,{'A':book(6400),'B':book(6400)},True)
    ident='P0-T300:m:1h';fill=e.attempt(ident,'b',book(6700),6700,True)
    assert fill['executed'];e.close()
    assert inspect_accounting(path)['passed']
    e=Engine(path,Bundle.from_state(manifest['body']['entry_model']))
    assert e.settle(ident,{'final':True,'settlement_available':True,'source':'synthetic',
                           'received_at':10001,'winning_token':fill['token_id']})
    e.close()
    assert inspect_accounting(path)['passed']
