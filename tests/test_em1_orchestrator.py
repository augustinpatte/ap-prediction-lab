import json
import fcntl
from pathlib import Path
from types import SimpleNamespace
import pytest

from appl.em1_paper import orchestrator
from appl.em1_paper.public import normalize_market, validate_book


@pytest.fixture(autouse=True)
def synthetic_access_scope(monkeypatch):
    monkeypatch.setattr(orchestrator,'require_diagnostic_access',lambda cfg:'synthetic-access-scope')


class Clock:
    def __init__(self): self.t = 1000.0
    def time(self): return self.t
    def monotonic(self): return self.t
    def sleep(self, seconds): self.t += seconds


def test_rest_book_validation_and_restriction():
    raw = {'asset_id':'111','market':'c','tick_size':'0.01','min_order_size':'1','timestamp':'10000',
           'bids':[{'price':'0.49','size':'50'}], 'asks':[{'price':'0.51','size':'50'}]}
    book, err = validate_book(raw, '111', 'c', 10, 11)
    assert err is None and book['token_id'] == '111'
    assert validate_book(raw, '222', 'c', 10, 11)[0] is None
    raw['asks'][0]['size'] = '-1'
    assert validate_book(raw, '111', 'c', 10, 11)[0] is None
    assert normalize_market({'restricted':True}, {'restricted':False}, 'tech')[1] == 'restricted_or_unknown'


def test_actual_orchestrator_midpoint_execution_and_restart(tmp_path, monkeypatch):
    root = Path.cwd()
    class Config:
        budgets=SimpleNamespace(max_download_gb=5, max_storage_gb=5)
        def path(self, *parts):
            if parts[0] == 'experiments': return root.joinpath(*parts)
            return tmp_path.joinpath(*parts)
    class Client:
        bytes_downloaded=0
        def __init__(self, *a, **kw): pass
        def get_json(self, url, params):
            token=params['token_id']
            return {'asset_id':token,'market':'condition','tick_size':'0.01','min_order_size':'1',
                    'timestamp':str(int(clock.time()*1000)),'hash':'stable',
                    'bids':[{'price':'0.49','size':'1000'}], 'asks':[{'price':'0.51','size':'1000'}]}
        def stats(self): return {'requests':0,'bytes_downloaded':0}
        def close(self): pass
    market={'id':'condition','event_id':'event','tokens':['111','222'],'outcomes':['Yes','No'],
            'end':10000.,'category':'tech','accepting':True}
    clock=Clock()
    monkeypatch.setattr(orchestrator,'time',clock)
    monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    monkeypatch.setattr(orchestrator,'discover_keyset',lambda client, engine, now, **kw: (engine.admit(market, now) or [market], {'admitted':1}))
    monkeypatch.setattr(orchestrator,'_refresh',lambda c,m: m)
    args=SimpleNamespace(state=str(tmp_path/'state.db'),resume=False,mode='diagnostic',minutes=10.2,
                         max_markets=1,max_mb=1,immediate_diagnostic=True)
    assert orchestrator.run(Config(), args) == 0
    report=json.loads((tmp_path/'reports/em1_operational/portfolio_status.json').read_text())
    assert report['model_invocations'] == 1
    assert report['entries'] == 6
    assert all(p['pending_positions'] == 1 and p['cash'] < 1000 for p in report['portfolios'])
    assert all(p['cash'] == pytest.approx(989.755) for p in report['portfolios'])
    assert all(p['theoretical_midpoint_coverage'] == 1 for p in report['portfolios'])
    args.resume=True
    args.minutes=.001
    monkeypatch.setattr(orchestrator,'discover_keyset',lambda *a, **kw: ([], {'admitted':0}))
    def synthetic_resolution(engine, client, now):
        for row in engine.db.execute('SELECT id FROM positions WHERE settled=0').fetchall():
            assert engine.settle(row['id'], {'final':True,'settlement_available':True,
                'source':'synthetic','received_at':now,'winning_token':'222'})
    monkeypatch.setattr(orchestrator, '_check_settlements', synthetic_resolution)
    assert orchestrator.run(Config(), args) == 0
    report=json.loads((tmp_path/'reports/em1_operational/portfolio_status.json').read_text())
    assert report['entries'] == 6 and all(p['settled_positions'] == 1 for p in report['portfolios'])
    assert all(p['cash'] == pytest.approx(989.755 + 10/.51) for p in report['portfolios'])
    args.max_markets = 2
    with pytest.raises(ValueError, match='fingerprint'):
        orchestrator.run(Config(), args)
    args.max_markets = 1
    with open(str(tmp_path/'state.db')+'.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match='another engine'):
            orchestrator.run(Config(), args)
    import sqlite3
    with sqlite3.connect(args.state) as db:
        db.execute("UPDATE cash SET amount=amount+1 WHERE arm='P0-T300'")
    ledger_before=(tmp_path/'data/download_ledger.json').read_bytes()
    with pytest.raises(ValueError,match='persisted accounting audit failed: cash_mismatch'):
        orchestrator.run(Config(), args)
    assert (tmp_path/'data/download_ledger.json').read_bytes()==ledger_before


def test_restriction_classifications_do_not_conflate_unknown_and_conflicts():
    from appl.em1_paper.public import restriction_classifications
    assert 'EXPLICITLY_UNRESTRICTED' in restriction_classifications({'restricted': False}, {'restricted': False})
    assert 'EVENT_RESTRICTION_UNKNOWN' in restriction_classifications({'restricted': False}, {})
    assert 'MARKET_RESTRICTION_UNKNOWN' in restriction_classifications({'restricted': None}, {'restricted': False})
    flags = restriction_classifications({'restricted': True}, {'restricted': False})
    assert 'EXPLICITLY_RESTRICTED' in flags and 'CONFLICTING_RESTRICTION_METADATA' in flags
    assert 'PUBLIC_RESEARCH_ACCESS_UNVERIFIED' in flags


def test_duplicate_book_levels_are_rejected():
    from appl.em1_paper.public import validate_book
    raw = {'asset_id': '1', 'market': 'c', 'tick_size': '0.01', 'min_order_size': '1',
           'timestamp': '100000', 'bids': [{'price': '.4', 'size': '1'}, {'price': '.4', 'size': '2'}],
           'asks': [{'price': '.5', 'size': '1'}]}
    book, reason = validate_book(raw, '1', 'c', 100, 100)
    assert book is None and reason == 'duplicate_price_level'


def test_dashboard_escapes_untrusted_content_and_shows_empty_state():
    p = {'arm':'<script>', 'initial_equity':1000, 'cash':1000, 'committed':0,
         'pending_positions':0, 'settled_positions':0, 'realized_pnl':0,
         'cost_basis_equity':1000, 'fees_assumed':0, 'current_capital_utilization':0}
    result = {'portfolios':[p], 'mode':'diagnostic', 'model_invocations':0,
              'execution_attempts':0, 'upcoming_decisions':0, 'coverage':{}, 'decision_reasons':{}}
    page = orchestrator.render_dashboard(result)
    assert '&lt;script&gt;' in page and '<script>' not in page
    assert 'No decisions recorded.' in page and '$1,000.00' in page
    assert 'liquidation value' in page


def test_rolling_discovery_admits_new_market(tmp_path, monkeypatch):
    import sqlite3
    root = Path.cwd()
    class Config:
        budgets = SimpleNamespace(max_download_gb=5, max_storage_gb=5)
        def path(self, *parts):
            return root.joinpath(*parts) if parts[0] == 'experiments' else tmp_path.joinpath(*parts)
    class Client:
        bytes_downloaded = 0
        def __init__(self, *a, **kw): pass
        def stats(self): return {'requests':0, 'bytes_downloaded':0}
        def close(self): pass
    clock = Clock()
    market = {'id':'new', 'event_id':'e', 'tokens':['11','22'], 'outcomes':['A','B'],
              'end':200000., 'category':'tech', 'accepting':True}
    calls = []
    requested_tags = []
    def discover(client, engine, now, **kw):
        calls.append(now)
        requested_tags.append(kw.get('tag_slug'))
        if len(calls) > 1:
            engine.admit(market, now)
        return ([] if len(calls) == 1 else [market]), {'admitted':int(len(calls)>1)}
    monkeypatch.setattr(orchestrator, 'time', clock)
    monkeypatch.setattr(orchestrator, 'ReadOnlyClient', Client)
    monkeypatch.setattr(orchestrator, 'discover_keyset', discover)
    args = SimpleNamespace(state=str(tmp_path/'rolling.db'), resume=False, mode='diagnostic',
                           minutes=5.1, max_markets=1, max_mb=1, immediate_diagnostic=False)
    assert orchestrator.run(Config(), args) == 0
    db = sqlite3.connect(args.state)
    assert db.execute('SELECT id FROM markets').fetchall() == [('new',)]
    assert db.execute('SELECT count(*) FROM discovery_runs').fetchone()[0] == 2
    assert requested_tags==[None,'sports']
    assert db.execute('SELECT next_index FROM discovery_rotation').fetchone()[0]==2
    db.close()


def test_keyset_discovery_resumes_and_rejects_repeated_cursor(tmp_path):
    from appl.em1_paper.public import discover_keyset
    from appl.em1_paper.engine import Engine
    from appl.entry_models.em1 import Bundle
    manifest = json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    engine = Engine(tmp_path/'keyset.db', Bundle.from_state(manifest['body']['entry_model']))
    raw = {'restricted':False, 'active':True, 'closed':False, 'acceptingOrders':True,
           'enableOrderBook':True, 'clobTokenIds':'["1","2"]', 'outcomes':'["A","B"]',
           'conditionId':'0x'+'ab'*32, 'question':'Test market?', 'endDate':'2030-01-01T00:00:00Z',
           'events':[{'id':'e', 'restricted':False, 'tags':[{'slug':'sports'}]}]}
    class Client:
        def __init__(self): self.calls=[]
        def get_json(self, url, params):
            self.calls.append(params.copy())
            if 'after_cursor' not in params:
                return {'markets':[raw], 'next_cursor':'next'}
            return {'markets':[]}
    client = Client()
    first, audit = discover_keyset(client, engine, 1000, max_pages=1)
    assert len(first) == 1 and audit['unique_conditions'] == 1
    engine.close()
    engine = Engine(tmp_path/'keyset.db', Bundle.from_state(manifest['body']['entry_model']))
    second, _ = discover_keyset(client, engine, 1001, max_pages=1)
    assert not second and client.calls[-1]['after_cursor'] == 'next'
    assert engine.db.execute("SELECT cursor, cycle FROM discovery_cursor").fetchone()['cycle'] == 1
    class Loop:
        def get_json(self, url, params): return {'markets':[], 'next_cursor':'loop'}
    with pytest.raises(ValueError, match='cursor repeated'):
        discover_keyset(Loop(), engine, 1002, max_pages=2)
    engine.close()


def test_keyset_fetches_missing_event_metadata_without_assuming_flags(tmp_path):
    from appl.em1_paper.public import discover_keyset
    from appl.em1_paper.engine import Engine
    from appl.entry_models.em1 import Bundle
    manifest = json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    engine = Engine(tmp_path/'details.db', Bundle.from_state(manifest['body']['entry_model']))
    raw = {'restricted':False, 'active':True, 'closed':False, 'acceptingOrders':True,
           'enableOrderBook':True, 'clobTokenIds':'["1","2"]', 'outcomes':'["A","B"]',
           'conditionId':'0x'+'ab'*32, 'question':'Test market?', 'endDate':'2030-01-01T00:00:00Z', 'events':[{'id':'42'}]}
    class Client:
        def __init__(self): self.paths=[]
        def get_json(self, url, params=None):
            self.paths.append(url)
            if url.endswith('/markets/keyset'): return {'markets':[raw]}
            if url.endswith('/events/42'): return {'id':'42', 'restricted':False}
            if url.endswith('/events/42/tags'): return [{'slug':'sports'}]
            raise AssertionError(url)
    client=Client()
    admitted, _ = discover_keyset(client, engine, 1000, max_pages=1)
    assert admitted[0]['category'] == 'sports' and len(client.paths) == 3
    discover_keyset(client, engine, 1001, max_pages=1)
    assert len(client.paths) == 4
    engine.close()


def test_snapshot_rejects_future_exchange_time_with_clock_check(tmp_path, monkeypatch):
    from appl.em1_paper.engine import Engine
    clock=Clock()
    monkeypatch.setattr(orchestrator,'time',clock)
    class Client:
        def get_json(self,url,params):
            return {'asset_id':params['token_id'],'market':'c','tick_size':'0.01','min_order_size':'1',
                    'timestamp':str(int((clock.time()+5)*1000)),'bids':[{'price':'.4','size':'10'}],
                    'asks':[{'price':'.5','size':'10'}]}
    e=Engine(tmp_path/'clock.db',None)
    e.db.execute('CREATE TABLE observations (market TEXT, side TEXT, started REAL, received REAL, payload TEXT)')
    result=orchestrator._snapshot(e,Client(),{'id':'c','tokens':['1','2']},
        clock_estimate={'request_mono_end':clock.monotonic(),'offset_seconds':0,'uncertainty_seconds':1})
    assert result is None
    assert e.db.execute('SELECT count(*) FROM observations').fetchone()[0]==2
    e.close()


def test_keyset_records_restrictions_even_when_tags_missing(tmp_path):
    from appl.em1_paper.public import discover_keyset
    from appl.em1_paper.engine import Engine
    e=Engine(tmp_path/'flags.db',None)
    class Client:
        def get_json(self,url,params):
            return {'markets':[{'conditionId':'0x'+'ab'*32,'restricted':True,'events':[{'id':'1','restricted':True}]}]}
    admitted,audit=discover_keyset(Client(),e,1000,max_pages=1)
    assert not admitted and audit['missing_event_tags']==1
    assert audit['restriction:EXPLICITLY_RESTRICTED']==1
    e.close()


def test_keyset_rejects_unmapped_category_and_preserves_registered_precedence(tmp_path):
    from appl.em1_paper.public import discover_keyset
    from appl.em1_paper.engine import Engine
    e=Engine(tmp_path/'category.db',None)
    def raw(cid, tokens, tags):
        return {'restricted':False,'active':True,'closed':False,'acceptingOrders':True,
                'enableOrderBook':True,'clobTokenIds':tokens,'outcomes':['A','B'],
                'conditionId':'0x'+cid*64,'question':'Test?','endDate':'2030-01-01T00:00:00Z',
                'events':[{'id':cid,'restricted':False,'tags':[{'slug':tag} for tag in tags]}]}
    class Client:
        def get_json(self,url,params):
            return {'markets':[raw('a',['1','2'],['unrelated']),
                               raw('b',['3','4'],['politics','sports'])]}
    admitted,audit=discover_keyset(Client(),e,1000,max_pages=1)
    assert audit['unmapped_category']==1
    assert len(admitted)==1 and admitted[0]['category']=='sports'
    e.close()


def test_genuine_horizon_uses_persisted_pre_cutoff_books(tmp_path,monkeypatch):
    from appl.em1_paper.engine import Engine
    root=Path.cwd();clock=Clock()
    class Config:
        budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5)
        def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else tmp_path.joinpath(*parts)
    class Client:
        bytes_downloaded=0
        def __init__(self,*args,**kwargs): pass
        def get_json(self,url,params):
            return {'asset_id':params['token_id'],'market':'c','tick_size':'.01','min_order_size':'1',
                    'timestamp':str(int(clock.time()*1000)),'hash':'one',
                    'bids':[{'price':'.49','size':'1000'}],'asks':[{'price':'.51','size':'1000'}]}
        def stats(self): return {'requests':0,'bytes_downloaded':0}
        def close(self): pass
    market={'id':'c','event_id':'e','tokens':['11','22'],'outcomes':['A','B'],
            'end':4610.,'category':'tech','accepting':True}
    def discover(client,engine,now,**kwargs):
        engine.admit(market,now)
        return [market],{'admitted':1}
    monkeypatch.setattr(orchestrator,'time',clock)
    monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    monkeypatch.setattr(orchestrator,'discover_keyset',discover)
    monkeypatch.setattr(orchestrator,'_refresh',lambda c,m:m)
    args=SimpleNamespace(state=str(tmp_path/'horizon.db'),resume=False,mode='diagnostic',minutes=.3,
                         max_markets=1,max_mb=1,immediate_diagnostic=False)
    assert orchestrator.run(Config(),args)==0
    import sqlite3
    db=sqlite3.connect(args.state)
    stored=json.loads(db.execute("SELECT payload FROM decision_inputs WHERE horizon='1h'").fetchone()[0])
    decision=json.loads(db.execute("SELECT payload FROM decisions WHERE arm='P0-T300' AND horizon='1h'").fetchone()[0])
    assert stored['reference']['received_at']<=1010
    assert decision['decision_ts']==1010 and decision['invoked_at']>=1010
    assert 'p_hat' in decision and decision['configuration']=='EM1-MIDPOINT-DIAGNOSTIC'
    db.close()


def test_restart_uses_cached_cutoff_data_not_later_quotes(tmp_path,monkeypatch):
    root=Path.cwd();clock=Clock()
    class Config:
        budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5)
        def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else tmp_path.joinpath(*parts)
    class Client:
        bytes_downloaded=0
        def __init__(self,*a,**kw): pass
        def get_json(self,url,params):
            return {'asset_id':params['token_id'],'market':'c','tick_size':'.01','min_order_size':'1',
                    'timestamp':str(int(clock.time()*1000)),'hash':'one',
                    'bids':[{'price':'.49','size':'1000'}],'asks':[{'price':'.51','size':'1000'}]}
        def stats(self): return {'requests':0,'bytes_downloaded':0}
        def close(self): pass
    market={'id':'c','event_id':'e','tokens':['11','22'],'outcomes':['A','B'],'end':4610.,'category':'tech','accepting':True}
    def discover(client,engine,now,**kw):
        if not engine.db.execute('SELECT 1 FROM markets WHERE id=?',('c',)).fetchone(): engine.admit(market,now)
        return [market],{'admitted':1}
    monkeypatch.setattr(orchestrator,'time',clock);monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    monkeypatch.setattr(orchestrator,'discover_keyset',discover);monkeypatch.setattr(orchestrator,'_refresh',lambda c,m:m)
    args=SimpleNamespace(state=str(tmp_path/'resume.db'),resume=False,mode='diagnostic',minutes=.1,
                         max_markets=1,max_mb=1,immediate_diagnostic=False)
    assert orchestrator.run(Config(),args)==0
    clock.t=1012;args.resume=True;args.minutes=.02
    assert orchestrator.run(Config(),args)==0
    import sqlite3
    db=sqlite3.connect(args.state)
    decision=json.loads(db.execute("SELECT payload FROM decisions WHERE arm='P0-T300' AND horizon='1h'").fetchone()[0])
    assert decision['invoked_at']==1012 and decision['reference']['received_at']==1000
    assert 'p_hat' in decision
    db.close()


def test_provider_denial_is_journaled_and_reservation_reconciled(tmp_path,monkeypatch):
    import sqlite3
    from appl.ingestion.http import AccessRefused
    from appl.ingestion.storage import DownloadLedger
    root=Path.cwd()
    class Config:
        budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5)
        def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else tmp_path.joinpath(*parts)
    class Client:
        bytes_downloaded=123
        def __init__(self,*a,**kw): pass
        def get_json(self,*a,**kw): raise AccessRefused('HTTP 403; not retried')
        def close(self): pass
    monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    args=SimpleNamespace(state=str(tmp_path/'denied.db'),resume=False,mode='diagnostic',minutes=1,
                         max_markets=1,max_mb=1,immediate_diagnostic=False)
    with pytest.raises(AccessRefused): orchestrator.run(Config(),args)
    db=sqlite3.connect(args.state)
    assert db.execute('SELECT kind FROM run_faults').fetchone()[0]=='AccessRefused'
    db.close()
    assert DownloadLedger(tmp_path/'data/download_ledger.json').total()==123


def test_actual_orchestrator_scans_and_settles_supported_ctf_positions(tmp_path,monkeypatch):
    from appl.em1_paper.settlement import USDC_E, binary_position_id
    from test_em1_settlement import resolution
    root=Path.cwd();clock=Clock();log=resolution(0,1);cid=log['topics'][1]
    log['blockNumber']=hex(460)
    tokens=[binary_position_id(cid,i,USDC_E) for i in (1,2)]
    market={'id':cid,'event_id':'e','tokens':tokens,'outcomes':['A','B'],'end':4602.,'category':'tech','accepting':True}
    gamma={'conditionId':cid,'questionID':log['topics'][3],'negRisk':False,'closed':True,
           'umaResolutionStatus':'resolved','clobTokenIds':tokens,'outcomePrices':['0','1']}
    class Config:
        budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5)
        def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else tmp_path.joinpath(*parts)
    class Client:
        bytes_downloaded=0
        def __init__(self,*a,**kw): pass
        def get_json(self,url,params):
            if url.endswith('/markets/keyset'): return {'markets':[gamma]}
            return {'asset_id':params['token_id'],'market':cid,'tick_size':'.01','min_order_size':'1',
                    'timestamp':str(int(clock.time()*1000)),'hash':'one',
                    'bids':[{'price':'.49','size':'1000'}],'asks':[{'price':'.51','size':'1000'}]}
        def stats(self): return {'requests':0,'bytes_downloaded':0}
        def close(self): pass
    class RPC:
        bytes_downloaded=0
        def __init__(self,*a,**kw): pass
        def call(self,method,params=None):
            if method=='eth_blockNumber': return hex(300+int((clock.t-1000)/2))
            if method=='eth_getLogs':
                spec=params[0];return [log] if int(spec['fromBlock'],16)<=460<=int(spec['toBlock'],16) else []
            if method=='eth_getTransactionReceipt': return {'status':'0x1','logs':[log]}
            raise AssertionError(method)
        def close(self): pass
    def discover(client,engine,now,**kw):
        if not engine.db.execute('SELECT 1 FROM markets WHERE id=?',(cid,)).fetchone(): engine.admit(market,now)
        return [market],{'admitted':1}
    monkeypatch.setattr(orchestrator,'time',clock);monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    monkeypatch.setattr(orchestrator,'RpcClient',RPC);monkeypatch.setattr(orchestrator,'discover_keyset',discover)
    monkeypatch.setattr(orchestrator,'_refresh',lambda client,m:m)
    args=SimpleNamespace(state=str(tmp_path/'ctf.db'),resume=False,mode='diagnostic',minutes=11.2,
                         max_markets=1,max_mb=1,immediate_diagnostic=False,ctf_settlement=True)
    assert orchestrator.run(Config(),args)==0
    import sqlite3
    db=sqlite3.connect(args.state)
    assert db.execute('SELECT count(*) FROM settlements').fetchone()[0]==3
    assert db.execute("SELECT count(*) FROM positions WHERE settled=1 AND arm LIKE '%T300'").fetchone()[0]==3
    assert db.execute("SELECT count(*) FROM positions WHERE settled=0 AND arm LIKE '%T600'").fetchone()[0]==3
    db.close()
    args.resume=True;args.minutes=.02
    assert orchestrator.run(Config(),args)==0
    db=sqlite3.connect(args.state)
    assert db.execute('SELECT count(*) FROM settlements').fetchone()[0]==3
    db.close()


def test_dashboard_draws_only_observed_history():
    p={'arm':'P0-T300','initial_equity':1000,'cash':990,'committed':10,'pending_positions':1,
       'settled_positions':0,'realized_pnl':0,'cost_basis_equity':1000,'fees_assumed':0,
       'current_capital_utilization':.01,
       'history':[{'timestamp':1,'equity':1000,'cash':1000,'committed':0,'realized_pnl':0},
                  {'timestamp':2,'equity':1000,'cash':990,'committed':10,'realized_pnl':0}]}
    result={'portfolios':[p],'mode':'diagnostic','model_invocations':1,'execution_attempts':1,
            'upcoming_decisions':0,'coverage':{},'decision_reasons':{}}
    page=orchestrator.render_dashboard(result)
    assert '<polyline' in page and 'Cost-basis equity by portfolio' in page
    p['history']=[]
    assert '<polyline' not in orchestrator.render_dashboard(result)


def test_simultaneous_horizons_collect_before_cutoff_without_blocking_sleep(tmp_path,monkeypatch):
    root=Path.cwd();clock=Clock()
    class Config:
        budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5)
        def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else tmp_path.joinpath(*parts)
    markets=[{'id':'a','event_id':'e1','tokens':['11','12'],'outcomes':['A','B'],'end':4610.,'category':'tech','accepting':True},
             {'id':'b','event_id':'e2','tokens':['21','22'],'outcomes':['A','B'],'end':4610.,'category':'tech','accepting':True}]
    mapping={t:m['id'] for m in markets for t in m['tokens']}
    class Client:
        bytes_downloaded=0
        def __init__(self,*a,**kw): pass
        def get_json(self,url,params):
            clock.sleep(2)
            token=params['token_id']
            return {'asset_id':token,'market':mapping[token],'tick_size':'.01','min_order_size':'1',
                    'timestamp':str(int(clock.time()*1000)),'hash':'x',
                    'bids':[{'price':'.49','size':'1000'}],'asks':[{'price':'.51','size':'1000'}]}
        def stats(self): return {'requests':0,'bytes_downloaded':0}
        def close(self): pass
    def discover(client,engine,now,**kw):
        for m in markets: engine.admit(m,now)
        return markets,{'admitted':2}
    monkeypatch.setattr(orchestrator,'time',clock);monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    monkeypatch.setattr(orchestrator,'discover_keyset',discover);monkeypatch.setattr(orchestrator,'_refresh',lambda c,m:m)
    args=SimpleNamespace(state=str(tmp_path/'simultaneous.db'),resume=False,mode='diagnostic',minutes=.3,
                         max_markets=2,max_mb=1,immediate_diagnostic=False)
    assert orchestrator.run(Config(),args)==0
    import sqlite3
    db=sqlite3.connect(args.state)
    ds=[json.loads(x[0]) for x in db.execute("SELECT payload FROM decisions WHERE arm='P0-T300' AND horizon='1h'")]
    assert len(ds)==2 and all('p_hat' in d for d in ds)
    assert all(d['reference']['received_at']<=1010 for d in ds)
    db.close()


def test_metadata_failure_does_not_fabricate_future_execution_time(tmp_path,monkeypatch):
    root=Path.cwd();clock=Clock()
    class Config:
        budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5)
        def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else tmp_path.joinpath(*parts)
    class Client:
        bytes_downloaded=0
        def __init__(self,*a,**kw): pass
        def get_json(self,url,params):
            return {'asset_id':params['token_id'],'market':'c','tick_size':'.01','min_order_size':'1',
                    'timestamp':str(int(clock.time()*1000)),'hash':'one',
                    'bids':[{'price':'.49','size':'1000'}],'asks':[{'price':'.51','size':'1000'}]}
        def stats(self): return {'requests':0,'bytes_downloaded':0}
        def close(self): pass
    market={'id':'c','event_id':'e','tokens':['11','22'],'outcomes':['A','B'],'end':10000.,'category':'tech','accepting':True}
    def discover(client,engine,now,**kw):
        if not engine.db.execute('SELECT 1 FROM markets').fetchone(): engine.admit(market,now)
        return [market],{'admitted':1}
    failed=[]
    def refresh(client,m):
        if clock.t>=1300 and not failed:
            failed.append(clock.t);return None
        return m
    monkeypatch.setattr(orchestrator,'time',clock);monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    monkeypatch.setattr(orchestrator,'discover_keyset',discover);monkeypatch.setattr(orchestrator,'_refresh',refresh)
    args=SimpleNamespace(state=str(tmp_path/'metadata.db'),resume=False,mode='diagnostic',minutes=5.1,
                         max_markets=1,max_mb=1,immediate_diagnostic=True)
    assert orchestrator.run(Config(),args)==0
    import sqlite3
    db=sqlite3.connect(args.state)
    records=[json.loads(x[0]) for x in db.execute('SELECT payload FROM executions')]
    assert failed==[1300] and len(records)==3
    assert all(x['execution_observed_ts']==1301 for x in records)
    assert db.execute("SELECT count(*) FROM observations WHERE side='META'").fetchone()[0]==1
    db.close()


def test_invalid_discovery_checkpoint_is_rejected_before_network(tmp_path):
    from appl.em1_paper.public import discover_keyset
    from appl.em1_paper.engine import Engine
    e=Engine(tmp_path/'corrupt.db',None)
    e.db.execute('CREATE TABLE discovery_cursor (name TEXT PRIMARY KEY,cursor TEXT,cycle INTEGER NOT NULL)')
    e.db.execute("INSERT INTO discovery_cursor VALUES ('markets','',-1)");e.db.commit()
    class Client:
        def get_json(self,*args): raise AssertionError('network must not be used')
    with pytest.raises(ValueError,match='invalid discovery checkpoint'): discover_keyset(Client(),e,1000)
    e.close()


def test_normalization_rejects_duplicate_numeric_and_invalid_condition():
    raw={'restricted':False,'active':True,'closed':False,'acceptingOrders':True,'enableOrderBook':True,
         'clobTokenIds':['01','1'],'outcomes':['A','B'],'conditionId':'0x'+'ab'*32,'endDate':'2030-01-01T00:00:00Z'}
    assert normalize_market(raw,{'id':'1','restricted':False},'sports')[1]=='invalid_tokens'
    raw['clobTokenIds']=['1','2'];raw['conditionId']='not-a-condition'
    assert normalize_market(raw,{'id':'1','restricted':False},'sports')[1]=='invalid_identity_or_category'


def test_normalized_market_records_question_outcomes_and_metadata_version():
    raw={'restricted':False,'active':True,'closed':False,'acceptingOrders':True,'enableOrderBook':True,
         'clobTokenIds':['1','2'],'outcomes':['Red','Blue'],'conditionId':'0x'+'ab'*32,
         'endDate':'2030-01-01T00:00:00Z','question':'Which color?'}
    market,error=normalize_market(raw,{'id':'1','restricted':False},'sports')
    assert error is None and market['question']=='Which color?' and market['outcomes']==['Red','Blue']
    assert market['venue']=='polymarket-international' and len(market['metadata_version'])==64
    assert market['restriction_flags']=={'market':False,'event':False}
    assert normalize_market(raw | {'question':''},{'id':'1','restricted':False},'sports')[1]=='missing_market_question'


def test_event_keyset_category_filters_have_separate_resumable_cursors(tmp_path):
    from appl.em1_paper.public import discover_keyset
    from appl.em1_paper.engine import Engine
    e=Engine(tmp_path/'tagged.db',None)
    def market(cid,tokens):
        return {'restricted':False,'active':True,'closed':False,'acceptingOrders':True,
                'enableOrderBook':True,'clobTokenIds':tokens,'outcomes':['A','B'],
                'conditionId':'0x'+cid*64,'question':'Test?','endDate':'2030-01-01T00:00:00Z'}
    class Client:
        def __init__(self): self.calls=[]
        def get_json(self,url,params):
            self.calls.append((url,params.copy()))
            assert url.endswith('/events/keyset') and params['limit']<=5
            tag=params['tag_slug']
            if 'after_cursor' in params:
                return {'events':[]}
            valid={'id':tag,'restricted':False,'tags':[{'slug':tag}],
                   'markets':[market('a' if tag=='sports' else 'b',['1','2'] if tag=='sports' else ['3','4'])]}
            ignored={'id':'ignored','restricted':False,'tags':[{'slug':'other'}],
                     'markets':[market('c',['5','6'])]}
            return {'events':[valid,ignored], 'next_cursor':'shared-cursor'}
    client=Client()
    sports,first=discover_keyset(client,e,1000,max_pages=1,tag_slug='sports')
    politics,second=discover_keyset(client,e,1000,max_pages=1,tag_slug='politics')
    assert [m['category'] for m in sports]==['sports']
    assert [m['category'] for m in politics]==['politics']
    assert first['tag_filter_unverified_or_mismatched']==second['tag_filter_unverified_or_mismatched']==1
    assert first['unique_conditions']==1 and second['cumulative_unique_conditions']==2
    e.close();e=Engine(tmp_path/'tagged.db',None)
    resumed,_=discover_keyset(client,e,1001,max_pages=1,tag_slug='sports')
    assert resumed==[] and client.calls[-1][1]['after_cursor']=='shared-cursor'
    assert e.db.execute("SELECT cycle FROM discovery_cursor WHERE name='events:sports'").fetchone()[0]==1
    assert e.db.execute("SELECT cursor FROM discovery_cursor WHERE name='events:politics'").fetchone()[0]=='shared-cursor'
    e.close()


def test_discovery_uses_actual_receipt_time_and_reports_oversized_page(tmp_path):
    from appl.em1_paper.public import discover_keyset
    from appl.em1_paper.engine import Engine
    e=Engine(tmp_path/'late-discovery.db',None)
    def raw(cid,tokens):
        return {'restricted':False,'active':True,'closed':False,'acceptingOrders':True,
                'enableOrderBook':True,'clobTokenIds':tokens,'outcomes':['A','B'],
                'conditionId':'0x'+cid*64,'question':'Test?','endDate':'1970-01-01T01:16:50Z',
                'events':[{'id':cid,'restricted':False,'tags':[{'slug':'sports'}]}]}
    class Client:
        def get_json(self,url,params):
            return {'markets':[raw('a',['1','2']),raw('b',['3','4'])]}
    admitted,audit=discover_keyset(Client(),e,1000,max_pages=1,page_size=1,clock=lambda:1011)
    assert len(admitted)==1 and audit['market_rows_truncated']==1
    assert e.db.execute("SELECT observed FROM markets").fetchone()[0]==1011
    assert e.db.execute("SELECT status FROM schedules WHERE horizon='1h'").fetchone()[0]=='missed'
    e.close()


def test_market_end_without_timezone_is_rejected():
    raw={'restricted':False,'active':True,'closed':False,'acceptingOrders':True,
         'enableOrderBook':True,'clobTokenIds':['1','2'],'outcomes':['A','B'],
         'conditionId':'0x'+'a'*64,'question':'Test?','endDate':'2030-01-01T00:00:00'}
    assert normalize_market(raw,{'id':'1','restricted':False},'sports')[1]=='invalid_end'


def test_parallel_snapshot_journals_both_started_requests_when_one_is_denied(tmp_path):
    import threading
    from appl.em1_paper.engine import Engine
    from appl.ingestion.http import AccessRefused
    barrier=threading.Barrier(2)
    class Client:
        def get_json(self,url,params):
            barrier.wait(timeout=3)
            if params['token_id']=='1': raise AccessRefused('HTTP 403')
            return {'asset_id':'2','market':'m','tick_size':'.01','min_order_size':'1',
                    'timestamp':str(int(__import__('time').time()*1000)),
                    'bids':[{'price':'.4','size':'10'}],'asks':[{'price':'.5','size':'10'}]}
    e=Engine(tmp_path/'parallel-denial.db',None)
    e.db.execute('CREATE TABLE observations (market TEXT,side TEXT,started REAL,received REAL,payload TEXT)')
    with pytest.raises(AccessRefused):
        orchestrator._snapshot(e,Client(),{'id':'m','tokens':['1','2']})
    records=[json.loads(r[0]) for r in e.db.execute('SELECT payload FROM observations ORDER BY side')]
    assert len(records)==2 and 'AccessRefused' in records[0]['error']
    assert records[1]['book']['token_id']=='2'
    e.close()


def test_execution_snapshot_requests_only_selected_token(tmp_path):
    import time
    from appl.em1_paper.engine import Engine
    class Client:
        def __init__(self): self.tokens=[]
        def get_json(self,url,params):
            self.tokens.append(params['token_id'])
            return {'asset_id':params['token_id'],'market':'m','tick_size':'.01','min_order_size':'1',
                    'timestamp':str(int(time.time()*1000)),
                    'bids':[{'price':'.4','size':'10'}],'asks':[{'price':'.5','size':'10'}]}
    e=Engine(tmp_path/'single-side.db',None)
    e.db.execute('CREATE TABLE observations (market TEXT,side TEXT,started REAL,received REAL,payload TEXT)')
    client=Client()
    books=orchestrator._snapshot(e,client,{'id':'m','tokens':['1','2']},require_both=False,sides=('B',))
    assert client.tokens==['2'] and list(books)==['B']
    assert e.db.execute('SELECT count(*) FROM observations').fetchone()[0]==1
    e.close()


def test_sqlite_growth_cap_stops_atomic_write_and_preserves_integrity(tmp_path):
    import sqlite3
    from appl.em1_paper.engine import Engine
    from appl.ingestion.storage import dir_size_bytes
    path=tmp_path/'capped.db';engine=Engine(path,None)
    engine.db.execute('CREATE TABLE large_evidence (payload TEXT NOT NULL)');engine.db.commit()
    page_size=engine.db.execute('PRAGMA page_size').fetchone()[0]
    used=dir_size_bytes(tmp_path)
    bounds=orchestrator._cap_sqlite_growth(engine,tmp_path,(used+2*page_size)/1e9,reserve_bytes=0)
    assert bounds['max_page_count']<=bounds['page_count']+2
    with pytest.raises(sqlite3.OperationalError,match='full'):
        with engine.db: engine.db.execute('INSERT INTO large_evidence VALUES (?)',('x'*100000,))
    assert engine.db.execute('SELECT count(*) FROM large_evidence').fetchone()[0]==0
    assert engine.db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    assert engine.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1000
    engine.close()


@pytest.mark.parametrize('tag,category',[('elections','politics'),('ai','tech'),('other','other')])
def test_category_aliases_match_registered_first_match_rule(tmp_path,tag,category):
    from appl.em1_paper.public import discover_keyset
    from appl.em1_paper.engine import Engine
    e=Engine(tmp_path/'category-alias.db',None)
    raw={'restricted':False,'active':True,'closed':False,'acceptingOrders':True,
         'enableOrderBook':True,'clobTokenIds':['1','2'],'outcomes':['A','B'],
         'conditionId':'0x'+'a'*64,'question':'Test?','endDate':'2030-01-01T00:00:00Z'}
    class Client:
        def get_json(self,url,params):
            assert params['tag_slug']==tag
            return {'events':[{'id':'1','restricted':False,'tags':[{'slug':tag}],'markets':[raw]}]}
    admitted,_=discover_keyset(Client(),e,1000,max_pages=1,tag_slug=tag)
    assert [item['category'] for item in admitted]==[category]
    e.close()


def test_changed_end_rejects_existing_execution_without_new_quote(tmp_path,monkeypatch):
    from appl.em1_paper.engine import Engine
    from appl.entry_models.em1 import Bundle
    manifest=json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    engine=Engine(tmp_path/'end-change-execution.db',Bundle.from_state(manifest['body']['entry_model']))
    market={'id':'m','event_id':'e','end':10000.,'category':'politics','tokens':['1','2'],'outcomes':['A','B'],'accepting':True}
    engine.admit(market,0)
    book={'verified':True,'received_at':6400,'bids':[[.09,100]],'asks':[[.1,100]]}
    ref={'value':.5,'source':'synthetic','convention':'original','timestamp':6400,'received_at':6400}
    engine.evaluate('m','1h',6400,ref,{'A':book,'B':book},True)
    engine.db.execute('CREATE TABLE observations (market TEXT,side TEXT,started REAL,received REAL,payload TEXT)')
    engine.db.execute('CREATE TABLE execution_windows (market TEXT,side TEXT,earliest REAL,status TEXT,payload TEXT,PRIMARY KEY(market,side,earliest))')
    engine.db.commit()
    rows=engine.db.execute("SELECT id,payload FROM decisions WHERE arm LIKE '%T300'").fetchall()
    group=[(row,json.loads(row['payload'])) for row in rows]
    side=group[0][1]['side']
    clock=Clock();clock.t=6700
    monkeypatch.setattr(orchestrator,'time',clock)
    monkeypatch.setattr(orchestrator,'_refresh',lambda client,old:market | {'end':11000.})
    class Client:
        def get_json(self,*args,**kwargs): raise AssertionError('no quote after changed end')
    orchestrator._execute_group(engine,Client(),'m',side,6700,group,None,None)
    results=[json.loads(row[0]) for row in engine.db.execute('SELECT payload FROM executions')]
    assert len(results)==3 and all(item['reason']=='scheduled_end_changed_before_execution' for item in results)
    assert engine.db.execute('SELECT count(*) FROM positions').fetchone()[0]==0
    assert json.loads(engine.db.execute("SELECT metadata FROM markets WHERE id='m'").fetchone()[0])['end']==11000
    engine.close()


def test_invalid_execution_book_is_journaled_before_first_valid_retry(tmp_path,monkeypatch):
    root=Path.cwd();clock=Clock();invalid=[]
    class Config:
        budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5)
        def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else tmp_path.joinpath(*parts)
    class Client:
        bytes_downloaded=0
        def __init__(self,*a,**kw): pass
        def get_json(self,url,params):
            crossed=clock.t>=1300 and not invalid
            if crossed: invalid.append(clock.t)
            bid='.52' if crossed else '.49'
            return {'asset_id':params['token_id'],'market':'c','tick_size':'.01','min_order_size':'1',
                    'timestamp':str(int(clock.time()*1000)),'hash':'one',
                    'bids':[{'price':bid,'size':'1000'}],'asks':[{'price':'.51','size':'1000'}]}
        def stats(self): return {'requests':0,'bytes_downloaded':0}
        def close(self): pass
    market={'id':'c','event_id':'e','tokens':['11','22'],'outcomes':['A','B'],'end':10000.,'category':'tech','accepting':True}
    def discover(client,engine,now,**kw):
        engine.admit(market,now);return [market],{'admitted':1}
    monkeypatch.setattr(orchestrator,'time',clock);monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    monkeypatch.setattr(orchestrator,'discover_keyset',discover);monkeypatch.setattr(orchestrator,'_refresh',lambda c,m:m)
    args=SimpleNamespace(state=str(tmp_path/'invalid-first.db'),resume=False,mode='diagnostic',minutes=5.1,
                         max_markets=1,max_mb=1,immediate_diagnostic=True)
    assert orchestrator.run(Config(),args)==0
    import sqlite3
    with sqlite3.connect(args.state) as db:
        results=[json.loads(row[0]) for row in db.execute('SELECT payload FROM executions')]
        failures=[json.loads(row[0]) for row in db.execute('SELECT payload FROM observations') if json.loads(row[0]).get('error')=='empty_or_crossed']
        checkpoint=db.execute('SELECT status FROM execution_windows').fetchone()[0]
    assert invalid==[1300] and len(failures)==1 and checkpoint=='observed'
    assert len(results)==3 and all(item['executed'] and item['execution_observed_ts']==1301 for item in results)


def test_execution_never_assumes_market_acceptance(tmp_path,monkeypatch):
    from appl.em1_paper.engine import Engine
    from appl.entry_models.em1 import Bundle
    manifest=json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    engine=Engine(tmp_path/'not-accepting.db',Bundle.from_state(manifest['body']['entry_model']))
    market={'id':'m','event_id':'e','end':10000.,'category':'politics','tokens':['1','2'],'outcomes':['A','B'],'accepting':True}
    engine.admit(market,0)
    book={'verified':True,'received_at':6400,'bids':[[.09,100]],'asks':[[.1,100]]}
    ref={'value':.5,'source':'synthetic','convention':'original','timestamp':6400,'received_at':6400}
    engine.evaluate('m','1h',6400,ref,{'A':book,'B':book},True)
    engine.db.execute('CREATE TABLE observations (market TEXT,side TEXT,started REAL,received REAL,payload TEXT)')
    engine.db.execute('CREATE TABLE execution_windows (market TEXT,side TEXT,earliest REAL,status TEXT,payload TEXT,PRIMARY KEY(market,side,earliest))')
    engine.db.commit()
    rows=engine.db.execute("SELECT id,payload FROM decisions WHERE arm LIKE '%T300'").fetchall()
    group=[(row,json.loads(row['payload'])) for row in rows]
    clock=Clock();clock.t=6700
    monkeypatch.setattr(orchestrator,'time',clock)
    monkeypatch.setattr(orchestrator,'_refresh',lambda client,old:market | {'accepting':False})
    class Client:
        def get_json(self,*args,**kwargs): raise AssertionError('no quote when acceptance is false')
    orchestrator._execute_group(engine,Client(),'m',group[0][1]['side'],6700,group,None,None)
    assert engine.db.execute('SELECT count(*) FROM execution_windows').fetchone()[0]==0
    assert engine.db.execute('SELECT count(*) FROM executions').fetchone()[0]==0
    assert engine.db.execute('SELECT count(*) FROM positions').fetchone()[0]==0
    engine.close()


def test_eight_simultaneous_horizons_collect_before_cutoff_under_delay(tmp_path,monkeypatch):
    root=Path.cwd();clock=Clock()
    class Config:
        budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5)
        def path(self,*parts): return root.joinpath(*parts) if parts[0]=='experiments' else tmp_path.joinpath(*parts)
    markets=[{'id':f'm{i}','event_id':f'e{i}','tokens':[str(2*i+1),str(2*i+2)],'outcomes':['A','B'],
              'end':4650.,'category':'tech','accepting':True} for i in range(8)]
    token_market={token:market['id'] for market in markets for token in market['tokens']}
    class Client:
        bytes_downloaded=0
        def __init__(self,*args,**kwargs): pass
        def get_json(self,url,params):
            clock.sleep(2)
            return {'asset_id':params['token_id'],'market':token_market[params['token_id']],
                    'tick_size':'.01','min_order_size':'1','timestamp':str(int(clock.time()*1000)),
                    'bids':[{'price':'.49','size':'1000'}],'asks':[{'price':'.51','size':'1000'}]}
        def stats(self): return {'requests':0,'bytes_downloaded':0}
        def close(self): pass
    def discover(client,engine,now,**kw):
        for market in markets: engine.admit(market,now)
        return markets,{'admitted':len(markets)}
    monkeypatch.setattr(orchestrator,'time',clock);monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    monkeypatch.setattr(orchestrator,'discover_keyset',discover);monkeypatch.setattr(orchestrator,'_refresh',lambda c,m:m)
    monkeypatch.setattr(orchestrator,'_check_settlements',lambda *args:None)
    args=SimpleNamespace(state=str(tmp_path/'simultaneous.db'),resume=False,mode='diagnostic',minutes=1,
                         max_markets=8,max_mb=1,immediate_diagnostic=False)
    assert orchestrator.run(Config(),args)==0
    import sqlite3
    with sqlite3.connect(args.state) as db:
        decisions=[json.loads(row[0]) for row in db.execute("SELECT payload FROM decisions WHERE arm='P0-T300' AND horizon='1h'")]
    assert len(decisions)==8 and all('p_hat' in item for item in decisions)
    assert all(item['reference']['received_at']<=1050 for item in decisions)
    assert all(item['invoked_at']>=1050 for item in decisions)


def test_pair_receipt_skew_and_clock_discontinuity_are_journaled(tmp_path):
    from appl.em1_paper.engine import Engine
    engine=Engine(tmp_path/'pair-quality.db',None)
    engine.db.execute('CREATE TABLE observations (market TEXT,side TEXT,started REAL,received REAL,payload TEXT)')
    def pair(wall_b,mono_b):
        return {'A':{'received_at':100,'received_monotonic':50},
                'B':{'received_at':wall_b,'received_monotonic':mono_b}}
    assert orchestrator._record_pair_quality(engine,'m',pair(102,52))
    assert not orchestrator._record_pair_quality(engine,'m',pair(103,53))
    assert not orchestrator._record_pair_quality(engine,'m',pair(103,51))
    assert not orchestrator._record_pair_quality(engine,'m',pair(99,51))
    payloads=[json.loads(row[0]) for row in engine.db.execute('SELECT payload FROM observations ORDER BY rowid')]
    assert [p['error'] for p in payloads]==[None,'ab_receipt_skew','ab_clock_discontinuity','ab_clock_discontinuity']
    assert all(p['atomic'] is False for p in payloads)
    engine.close()
