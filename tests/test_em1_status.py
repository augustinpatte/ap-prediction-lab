import sqlite3
from appl.em1_paper.engine import Engine
from appl.em1_paper.status import inspect_state


def test_status_is_read_only_and_empty_state_is_honest(tmp_path):
    path=tmp_path/'state.db';e=Engine(path,None);e.close()
    before=path.read_bytes()
    result=inspect_state(path)
    assert len(result['portfolios'])==6
    assert all(p['cash']==1000 and p['pending_positions']==0 for p in result['portfolios'])
    assert result['model_invocations']==0 and result['entries']==0
    assert path.read_bytes()==before


def test_read_only_status_uses_persisted_event_concentration(tmp_path):
    import json
    path=tmp_path/'positions.db';e=Engine(path,None)
    position={'event_id':'e','total_acquisition_cost':10,'market':'m'}
    settlement={'received_at':100,'realized_pnl':5,'payout':15}
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,1)',('p','P0-T300','m','e',json.dumps(position)))
        e.db.execute('INSERT INTO settlements VALUES (?,?)',('p',json.dumps(settlement)))
        e.db.execute("UPDATE cash SET amount=1005 WHERE arm='P0-T300'")
    e.close();before=path.read_bytes()
    portfolio=inspect_state(path)['portfolios'][0]
    assert portfolio['realized_pnl']==5
    assert portfolio['realized_gross_pnl'] is None and portfolio['realized_fees_assumed'] is None
    assert portfolio['realized_profit_concentration']['event']['net_pnl']=={'e':5}
    assert portfolio['realized_profit_concentration']['event']['largest_positive_share']==1
    assert path.read_bytes()==before


def test_read_only_status_reports_next_horizon_and_fingerprint(tmp_path):
    path=tmp_path/'schedule.db';e=Engine(path,None)
    e.admit({'id':'m','event_id':'e','end':10000,'category':'sports',
             'tokens':['1','2'],'outcomes':['A','B']},0)
    with e.db:
        e.db.execute('CREATE TABLE run_config (fingerprint TEXT NOT NULL)')
        e.db.execute("INSERT INTO run_config VALUES ('abc')")
    e.report('P0-T300',10);e.close()
    result=inspect_state(path)
    assert result['configuration_fingerprint']=='abc'
    assert result['research_start_timestamp']==10
    assert result['next_scheduled_horizon']=={'horizon':'1h','due':6400}
