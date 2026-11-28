import json
import fcntl
from pathlib import Path
from types import SimpleNamespace
import pytest

from appl.em1_paper import orchestrator
from appl.em1_paper.public import normalize_market, validate_book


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
    def discover(client, engine, now, **kw):
        calls.append(now)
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
    db.close()


def test_keyset_discovery_resumes_and_rejects_repeated_cursor(tmp_path):
    from appl.em1_paper.public import discover_keyset
    from appl.em1_paper.engine import Engine
    from appl.entry_models.em1 import Bundle
    manifest = json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    engine = Engine(tmp_path/'keyset.db', Bundle.from_state(manifest['body']['entry_model']))
    raw = {'restricted':False, 'active':True, 'closed':False, 'acceptingOrders':True,
           'enableOrderBook':True, 'clobTokenIds':'["1","2"]', 'outcomes':'["A","B"]',
           'conditionId':'c', 'endDate':'2030-01-01T00:00:00Z',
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
           'conditionId':'c', 'endDate':'2030-01-01T00:00:00Z', 'events':[{'id':'42'}]}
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
