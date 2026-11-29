"""Read-only inspection of an EM1 paper database."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sqlite3
from urllib.parse import quote
from appl.em1_paper.engine import ARMS
from appl.em1_paper.quality import summarize_quality
from appl.reporting.financial import realized_concentration


def inspect_state(path):
    uri='file:'+quote(str(Path(path).resolve()))+'?mode=ro'
    db=sqlite3.connect(uri,uri=True)
    db.row_factory=sqlite3.Row
    try:
        portfolios=[]
        for arm in ARMS:
            row=db.execute('SELECT amount FROM cash WHERE arm=?',(arm,)).fetchone()
            if not row: raise ValueError('missing portfolio cash')
            positions=[(json.loads(r['payload']),r['settled']) for r in db.execute('SELECT payload,settled FROM positions WHERE arm=?',(arm,))]
            settled=[(json.loads(r['settlement']),json.loads(r['position'])) for r in db.execute(
                'SELECT s.payload AS settlement,p.payload AS position FROM settlements s JOIN positions p ON p.id=s.id WHERE p.arm=?',(arm,))]
            executions=[json.loads(r[0]) for r in db.execute('SELECT e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?',(arm,))]
            committed=sum(p['total_acquisition_cost'] for p,done in positions if not done)
            portfolios.append({'arm':arm,'initial_equity':1000.,'cash':row[0],'committed':committed,
                'cost_basis_equity':row[0]+committed,'pending_positions':sum(not done for _,done in positions),
                'settled_positions':len(settled),'realized_pnl':sum(s['realized_pnl'] for s,_ in settled),
                'realized_profit_concentration':realized_concentration([
                    {'event_id':p.get('event_id'),'received_at':s['received_at'],'realized_pnl':s['realized_pnl']} for s,p in settled]),
                'open_exposure_by_event':{event:sum(p['total_acquisition_cost'] for p,done in positions if not done and p.get('event_id')==event)
                                          for event in sorted({p.get('event_id') for p,done in positions if not done and p.get('event_id')})},
                'fees_assumed':sum(x.get('fees',0) for x in executions if x.get('executed')),
                'current_capital_utilization':committed/1000.,'market_risk_drawdown':None,
                'history':[{'timestamp':r['ts'],'cash':r['cash'],'committed':r['committed'],
                            'equity':r['cash']+r['committed'],'realized_pnl':r['realized']}
                           for r in db.execute('SELECT * FROM marks WHERE arm=? ORDER BY ts',(arm,))]})
        decisions=[json.loads(r[0]) for r in db.execute('SELECT payload FROM decisions WHERE arm=?',(ARMS[0],))]
        executions=[json.loads(r[0]) for r in db.execute('SELECT payload FROM executions')]
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        run=db.execute('SELECT payload FROM discovery_runs ORDER BY rowid DESC LIMIT 1').fetchone() if 'discovery_runs' in tables else None
        coverage = json.loads(run[0]) if run else {}
        coverage.pop('cursor_progression', None)
        next_schedule=db.execute("SELECT horizon,due FROM schedules WHERE status='pending' ORDER BY due LIMIT 1").fetchone()
        fingerprint=db.execute('SELECT fingerprint FROM run_config LIMIT 1').fetchone() if 'run_config' in tables else None
        return {'mode':'EM1-MIDPOINT-DIAGNOSTIC','coverage':coverage,
                'portfolios':portfolios,'upcoming_decisions':db.execute("SELECT count(*) FROM schedules WHERE status='pending'").fetchone()[0],
                'configuration_fingerprint':fingerprint[0] if fingerprint else None,
                'research_start_timestamp':db.execute('SELECT min(ts) FROM marks').fetchone()[0],
                'next_scheduled_horizon':dict(next_schedule) if next_schedule else None,
                'model_invocations':sum('p_hat' in x for x in decisions),'execution_attempts':len(executions),
                'entries':sum(bool(x.get('executed')) for x in executions),
                'decision_reasons':dict(Counter(str(x.get('reason')) for x in decisions)),
                'quality':summarize_quality(db,decisions,executions) if 'observations' in tables else {},
                'warning':'Diagnostic only; cost-basis equity is not market-value equity.'}
    finally:
        db.close()
