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


def test_actual_cli_recovers_after_request_process_death_and_keeps_reservation(tmp_path):
    from appl.ingestion.storage import DownloadLedger
    state=tmp_path/'cli-crash.db'
    code='''import os,sys
from pathlib import Path
from types import SimpleNamespace
from appl import __main__ as cli
from appl.em1_paper import orchestrator
root=Path.cwd();work=Path(sys.argv[1]);phase=sys.argv[2]
class Config:
 budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5,max_workers=2)
 def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else work.joinpath(*parts)
class Clock:
 t=2000. if phase=='repeat' else 1000.
 def time(self): return self.t
 def monotonic(self): return self.t
 def sleep(self,seconds): self.t+=seconds
clock=Clock()
class Client:
 bytes_downloaded=0
 def __init__(self,*args,**kwargs): pass
 def get_json(self,url,params):
  if phase=='crash': os._exit(42)
  return {'asset_id':params['token_id'],'market':'condition','tick_size':'.01','min_order_size':'1',
          'timestamp':str(int(clock.time()*1000)),'hash':'stable',
          'bids':[{'price':'.49','size':'1000'}],'asks':[{'price':'.51','size':'1000'}]}
 def stats(self): return {'requests':0,'bytes_downloaded':0}
 def close(self): pass
market={'id':'condition','event_id':'event','tokens':['111','222'],'outcomes':['A','B'],
        'end':10000.,'category':'tech','accepting':True}
def discovery(client,engine,now,**kwargs):
 engine.admit(market,now)
 return [market],{'admitted':1}
cli.load=lambda:Config()
orchestrator.require_diagnostic_access=lambda cfg:'synthetic-access-scope'
orchestrator.time=clock
orchestrator.ReadOnlyClient=Client
orchestrator.discover_keyset=discovery
orchestrator._refresh=lambda client,market:market
orchestrator._check_settlements=lambda *args:None
command=['em1-paper','--mode','diagnostic','--state',str(work/'cli-crash.db'),'--minutes','10.2',
         '--max-markets','1','--max-mb','1','--immediate-diagnostic']
if phase!='crash': command.append('--resume')
sys.exit(cli.main(command))
'''
    def invoke(phase):
        return subprocess.run([sys.executable,'-c',code,str(tmp_path),phase],timeout=30,check=False,capture_output=True,text=True)
    crashed=invoke('crash')
    assert crashed.returncode==42
    ledger=DownloadLedger(tmp_path/'data/download_ledger.json')
    assert ledger.total()==1_000_000  # the interrupted run's reservation is retained
    assert inspect_accounting(state)['passed']
    resumed=invoke('resume')
    assert resumed.returncode==0, resumed.stderr
    report=json.loads((tmp_path/'reports/em1_operational/portfolio_status.json').read_text())
    assert report['model_invocations']==1 and report['entries']==6
    assert all(p['pending_positions']==1 for p in report['portfolios'])
    assert inspect_accounting(state)['passed']
    repeated=invoke('repeat')
    assert repeated.returncode==0, repeated.stderr
    report=json.loads((tmp_path/'reports/em1_operational/portfolio_status.json').read_text())
    assert report['entries']==6 and all(p['pending_positions']==1 for p in report['portfolios'])
    assert DownloadLedger(tmp_path/'data/download_ledger.json').total()==1_000_000
    assert inspect_accounting(state)['passed']


@pytest.mark.parametrize('phase',['after_quote','during_request','after_one_fill','after_deadline'])
def test_cli_never_skips_first_execution_quote_after_process_death(tmp_path,phase):
    from appl.ingestion.storage import DownloadLedger
    state=tmp_path/'window-crash.db'
    code='''import os,sys
from pathlib import Path
from types import SimpleNamespace
from appl import __main__ as cli
from appl.em1_paper import orchestrator
from appl.em1_paper.engine import Engine as BaseEngine
root=Path.cwd();work=Path(sys.argv[1]);phase=sys.argv[2];scenario=sys.argv[3]
class Config:
 budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5,max_workers=2)
 def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else work.joinpath(*parts)
class Clock:
 t=(1400. if scenario=='after_deadline' else 1301.) if phase=='resume' else 1000.
 def time(self): return self.t
 def monotonic(self): return self.t
 def sleep(self,seconds): self.t+=seconds
clock=Clock()
class Client:
 bytes_downloaded=0
 def __init__(self,*args,**kwargs): pass
 def get_json(self,url,params):
  if phase=='during_request' and clock.time()>=1300: os._exit(42)
  bad=phase=='after_quote' and clock.time()>=1300
  changed=phase=='resume' and scenario=='after_one_fill' and clock.time()<1400
  bid,ask=('.98','.99') if bad else (('.59','.60') if changed else ('.49','.51'))
  return {'asset_id':params['token_id'],'market':'condition','tick_size':'.01','min_order_size':'1',
          'timestamp':str(int(clock.time()*1000)),'hash':'stable',
          'bids':[{'price':bid,'size':'1000'}],'asks':[{'price':ask,'size':'1000'}]}
 def stats(self): return {'requests':0,'bytes_downloaded':0}
 def close(self): pass
class Engine(BaseEngine):
 def attempt(self,*args,**kwargs):
  if phase in ('after_quote','after_deadline') and clock.time()>=1300: os._exit(42)
  if phase=='after_one_fill' and getattr(self,'filled_once',False): os._exit(42)
  result=super().attempt(*args,**kwargs)
  if phase=='after_one_fill' and result and result.get('executed'): self.filled_once=True
  return result
market={'id':'condition','event_id':'event','tokens':['111','222'],'outcomes':['A','B'],
        'end':10000.,'category':'tech','accepting':True}
def discovery(client,engine,now,**kwargs):
 engine.admit(market,now)
 return [market],{'admitted':1}
cli.load=lambda:Config()
orchestrator.require_diagnostic_access=lambda cfg:'synthetic-access-scope'
orchestrator.time=clock
orchestrator.ReadOnlyClient=Client
orchestrator.Engine=Engine
orchestrator.discover_keyset=discovery
orchestrator._refresh=lambda client,market:market
orchestrator._check_settlements=lambda *args:None
command=['em1-paper','--mode','diagnostic','--state',str(work/'window-crash.db'),'--minutes','6',
         '--max-markets','1','--max-mb','1','--immediate-diagnostic']
if phase=='resume': command.append('--resume')
sys.exit(cli.main(command))
'''
    def invoke(which):
        return subprocess.run([sys.executable,'-c',code,str(tmp_path),which,phase],timeout=30,check=False,capture_output=True,text=True)
    crashed=invoke(phase)
    assert crashed.returncode==42, crashed.stderr
    import sqlite3
    with sqlite3.connect(state) as db:
        checkpoint=db.execute('SELECT status FROM execution_windows').fetchone()[0]
    assert checkpoint==('in_flight' if phase=='during_request' else 'observed')
    assert inspect_accounting(state)['passed']
    resumed=invoke('resume')
    assert resumed.returncode==0, resumed.stderr
    with sqlite3.connect(state) as db:
        executions=[json.loads(row[0]) for row in db.execute("SELECT e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm LIKE '%T300'")]
    assert len(executions)==3
    if phase=='after_quote':
        assert not any(item['executed'] for item in executions)
        assert all(item['reason']=='insufficient_depth_or_budget' and item['observed_ask']==.99 for item in executions)
        assert all(item['execution_observed_ts']==1300 and item['execution_processed_at']==1301 for item in executions)
    elif phase=='during_request':
        assert not any(item['executed'] for item in executions)
        assert all(item['reason']=='execution_observation_gap_after_restart' and item['observation_id'] is None for item in executions)
    elif phase=='after_deadline':
        assert not any(item['executed'] for item in executions)
        assert all(item['reason']=='execution_processing_timeout' and item['observed_ask']==.51 for item in executions)
    else:
        assert all(item['executed'] and item['observed_ask']==.51 for item in executions)
        assert all(item['execution_observed_ts']==1300 for item in executions)
    report=json.loads((tmp_path/'reports/em1_operational/portfolio_status.json').read_text())
    assert report['entries']==(6 if phase=='after_one_fill' else 3)
    assert DownloadLedger(tmp_path/'data/download_ledger.json').total()==1_000_000
    assert inspect_accounting(state)['passed']
