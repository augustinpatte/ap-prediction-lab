"""Process-death recovery checks with synthetic inputs and no network."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from appl.em1_paper.accounting_audit import inspect_accounting
from appl.em1_paper.engine import Engine
from appl.em1_paper.public import discover_keyset
from appl.entry_models.em1 import Bundle


def frozen_bundle():
    manifest=json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    return Bundle.from_state(manifest['body']['entry_model'])


@pytest.mark.parametrize('phase',['acquisition','settlement'])
def test_process_death_inside_real_engine_accounting_rolls_back(tmp_path,phase):
    path=tmp_path/(phase+'.db')
    code='''import json,os,sys
from pathlib import Path
from appl.em1_paper.engine import Engine
from appl.entry_models.em1 import Bundle
manifest=json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
e=Engine(sys.argv[1],Bundle.from_state(manifest['body']['entry_model']))
e.admit({'id':'m','event_id':'e','end':10000,'category':'politics','tokens':['111','222'],'outcomes':['A','B']},0)
def book(t): return {'verified':True,'received_at':t,'bids':[[.09,1000]],'asks':[[.1,1000]]}
ref={'value':.5,'source':'synthetic','convention':'original','timestamp':6400,'received_at':6400}
e.evaluate('m','1h',6400,ref,{'A':book(6400),'B':book(6400)},True)
ident='P0-T300:m:1h'
if sys.argv[2]=='settlement':
 fill=e.attempt(ident,'book',book(6700),6700,True)
e.db.create_function('kill_process',0,lambda:os._exit(42))
with e.db: e.db.execute("CREATE TRIGGER kill_cash BEFORE UPDATE ON cash BEGIN SELECT kill_process(); END")
if sys.argv[2]=='acquisition':
 e.attempt(ident,'book',book(6700),6700,True)
else:
 e.settle(ident,{'final':True,'settlement_available':True,'source':'synthetic','received_at':10001,'winning_token':fill['token_id']})
'''
    result=subprocess.run([sys.executable,'-c',code,str(path),phase],timeout=20,check=False)
    assert result.returncode==42
    assert inspect_accounting(path)['passed']
    engine=Engine(path,frozen_bundle())
    with engine.db: engine.db.execute('DROP TRIGGER kill_cash')
    ident='P0-T300:m:1h'
    if phase=='acquisition':
        assert engine.db.execute('SELECT count(*) FROM executions').fetchone()[0]==0
        assert engine.db.execute('SELECT count(*) FROM positions').fetchone()[0]==0
        assert engine.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1000
        book={'verified':True,'received_at':6700,'bids':[[.09,1000]],'asks':[[.1,1000]]}
        assert engine.attempt(ident,'book',book,6700,True)['executed']
    else:
        assert engine.db.execute('SELECT count(*) FROM settlements').fetchone()[0]==0
        row=engine.db.execute('SELECT payload,settled FROM positions WHERE id=?',(ident,)).fetchone()
        assert row['settled']==0
        position=json.loads(row['payload'])
        evidence={'final':True,'settlement_available':True,'source':'synthetic','received_at':10001,'winning_token':position['token_id']}
        assert engine.settle(ident,evidence) and not engine.settle(ident,evidence)
    engine.close()
    assert inspect_accounting(path)['passed']


def test_process_death_during_discovery_preserves_completed_cursor(tmp_path):
    path=tmp_path/'discovery.db'
    code='''import os,sys
from appl.em1_paper.engine import Engine
from appl.em1_paper.public import discover_keyset
raw={'restricted':False,'active':True,'closed':False,'acceptingOrders':True,'enableOrderBook':True,
     'clobTokenIds':['1','2'],'outcomes':['A','B'],'conditionId':'0x'+'ab'*32,'question':'Test?',
     'endDate':'2030-01-01T00:00:00Z','events':[{'id':'e','restricted':False,'tags':[{'slug':'sports'}]}]}
class Client:
 def get_json(self,url,params):
  if 'after_cursor' in params: os._exit(42)
  return {'markets':[raw],'next_cursor':'next'}
e=Engine(sys.argv[1],None)
discover_keyset(Client(),e,1000,max_pages=2)
'''
    assert subprocess.run([sys.executable,'-c',code,str(path)],timeout=20,check=False).returncode==42
    engine=Engine(path,None)
    assert engine.db.execute("SELECT cursor FROM discovery_cursor WHERE name='markets'").fetchone()[0]=='next'
    assert engine.db.execute('SELECT count(*) FROM markets').fetchone()[0]==1
    class Client:
        def get_json(self,url,params):
            assert params['after_cursor']=='next'
            return {'markets':[]}
    admitted,_=discover_keyset(Client(),engine,1001,max_pages=1)
    assert admitted==[] and engine.db.execute('SELECT count(*) FROM markets').fetchone()[0]==1
    engine.close()


def test_process_death_during_observation_request_preserves_ledger(tmp_path):
    path=tmp_path/'observation.db'
    code='''import os,sys
from appl.em1_paper.engine import Engine
from appl.em1_paper.orchestrator import _snapshot
class Client:
 def get_json(self,url,params): os._exit(42)
e=Engine(sys.argv[1],None)
e.db.execute('CREATE TABLE observations (market TEXT,side TEXT,started REAL,received REAL,payload TEXT)')
e.db.commit()
_snapshot(e,Client(),{'id':'m','tokens':['1','2']})
'''
    assert subprocess.run([sys.executable,'-c',code,str(path)],timeout=20,check=False).returncode==42
    engine=Engine(path,None)
    assert engine.db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    assert engine.db.execute('SELECT count(*) FROM observations').fetchone()[0]==0
    assert engine.db.execute('SELECT count(*) FROM positions').fetchone()[0]==0
    assert engine.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1000
    engine.close()
