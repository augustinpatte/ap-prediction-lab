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
