"""Exercise the actual CLI with deterministic synthetic market observations."""
import json
from pathlib import Path
from types import SimpleNamespace

from appl import __main__ as cli
from appl.em1_paper import orchestrator


def test_cli_diagnostic_and_resume_with_synthetic_adapters(tmp_path,monkeypatch,capsys):
    root=Path.cwd()
    class Config:
        budgets=SimpleNamespace(max_download_gb=5,max_storage_gb=5,max_workers=2)
        def path(self,*parts):
            return root.joinpath(*parts) if parts[0]=='experiments' else tmp_path.joinpath(*parts)
    class Clock:
        t=1000.
        def time(self): return self.t
        def monotonic(self): return self.t
        def sleep(self,seconds): self.t+=seconds
    clock=Clock()
    class Client:
        bytes_downloaded=0
        def __init__(self,*args,**kwargs): pass
        def get_json(self,url,params):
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
    monkeypatch.setattr(cli,'load',lambda:Config())
    monkeypatch.setattr(orchestrator,'require_diagnostic_access',lambda cfg:'synthetic-access-scope')
    monkeypatch.setattr(orchestrator,'time',clock)
    monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    monkeypatch.setattr(orchestrator,'discover_keyset',discovery)
    monkeypatch.setattr(orchestrator,'_refresh',lambda client,market:market)
    monkeypatch.setattr(orchestrator,'_check_settlements',lambda *args:None)
    state=tmp_path/'cli.db'
    command=['em1-paper','--mode','diagnostic','--state',str(state),'--minutes','10.2',
             '--max-markets','1','--max-mb','1','--immediate-diagnostic']
    assert cli.main(command)==0
    report=json.loads((tmp_path/'reports/em1_operational/portfolio_status.json').read_text())
    assert report['model_invocations']==1 and report['entries']==6
    assert all(p['pending_positions']==1 for p in report['portfolios'])
    resume=command.copy();resume[resume.index('10.2')]='.001';resume.append('--resume')
    assert cli.main(resume)==0
    report=json.loads((tmp_path/'reports/em1_operational/portfolio_status.json').read_text())
    assert report['entries']==6 and all(p['pending_positions']==1 for p in report['portfolios'])
    assert cli.main(resume)==0
    report=json.loads((tmp_path/'reports/em1_operational/portfolio_status.json').read_text())
    assert report['entries']==6 and all(p['pending_positions']==1 for p in report['portfolios'])
    records=[json.loads(line) for line in (tmp_path/'logs/commands.jsonl').read_text().splitlines()]
    assert [row['exit_code'] for row in records]==[0,0,0]
    capsys.readouterr()
