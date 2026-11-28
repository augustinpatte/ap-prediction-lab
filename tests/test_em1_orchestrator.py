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
    monkeypatch.setattr(orchestrator,'discover',lambda *a: ([market], {'admitted':1}))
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
    monkeypatch.setattr(orchestrator,'discover',lambda *a: ([], {'admitted':0}))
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
