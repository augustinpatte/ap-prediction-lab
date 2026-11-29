"""Read-only inspection of an EM1 paper database."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sqlite3
import time
from urllib.parse import quote
from appl.em1_paper.engine import ARMS
from appl.em1_paper.quality import summarize_quality
from appl.reporting.financial import realized_concentration, realized_cost_breakdown
from appl.em1_paper.valuation import latest_books, liquidation_estimate


def inspect_state(path, now=None, *, arms=None, initial_capital=1000.):
    arms=tuple(ARMS if arms is None else arms)
    now=time.time() if now is None else now
    uri='file:'+quote(str(Path(path).resolve()))+'?mode=ro'
    db=sqlite3.connect(uri,uri=True)
    db.row_factory=sqlite3.Row
    try:
        portfolios=[]
        for arm in arms:
            row=db.execute('SELECT amount FROM cash WHERE arm=?',(arm,)).fetchone()
            if not row: raise ValueError('missing portfolio cash')
            positions=[(dict(json.loads(r['payload']),id=r['id']),r['settled']) for r in db.execute('SELECT id,payload,settled FROM positions WHERE arm=?',(arm,))]
            settled=[(json.loads(r['settlement']),json.loads(r['position'])) for r in db.execute(
                'SELECT s.payload AS settlement,p.payload AS position FROM settlements s JOIN positions p ON p.id=s.id WHERE p.arm=?',(arm,))]
            cost_breakdown=realized_cost_breakdown(settled)
            executions=[json.loads(r[0]) for r in db.execute('SELECT e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?',(arm,))]
            committed=sum(p['total_acquisition_cost'] for p,done in positions if not done)
            open_positions=[p for p,done in positions if not done]
            valuation_positions=[p for p in open_positions if p.get('token_id') and p.get('shares')]
            valuation=liquidation_estimate(valuation_positions,latest_books(db,valuation_positions),now)
            midpoint=[p['theoretical_midpoint_value'] for p in valuation['positions'] if p['theoretical_midpoint_value'] is not None]
            gross=[p['gross_proceeds'] for p in valuation['positions'] if p['gross_proceeds'] is not None]
            portfolios.append({'arm':arm,'initial_equity':initial_capital,'cash':row[0],'committed':committed,
                'cost_basis_equity':row[0]+committed,'pending_positions':sum(not done for _,done in positions),
                'settled_positions':len(settled),'realized_pnl':sum(s['realized_pnl'] for s,_ in settled),
                'realized_gross_pnl':cost_breakdown['gross_pnl'],'realized_fees_assumed':cost_breakdown['assumed_fees'],
                'realized_cost_breakdown_unavailable_reason':cost_breakdown['reason'],
                'realized_profit_concentration':realized_concentration([
                    {'event_id':p.get('event_id'),'received_at':s['received_at'],'realized_pnl':s['realized_pnl']} for s,p in settled]),
                'open_exposure_by_event':{event:sum(p['total_acquisition_cost'] for p,done in positions if not done and p.get('event_id')==event)
                                          for event in sorted({p.get('event_id') for p,done in positions if not done and p.get('event_id')})},
                'theoretical_midpoint_equity':row[0]+sum(midpoint) if open_positions and len(midpoint)==len(open_positions) else None,
                'theoretical_midpoint_coverage':len(midpoint)/len(open_positions) if open_positions else None,
                'observed_gross_liquidation_proceeds':sum(gross) if gross else None,
                'liquidation_valuation_coverage':valuation['fully_observed']/len(open_positions) if open_positions else None,
                'liquidation_valuation':valuation,
                'fees_assumed':sum(x.get('fees',0) for x in executions if x.get('executed')),
                'current_capital_utilization':committed/initial_capital,'market_risk_drawdown':None,
                'history':[{'timestamp':r['ts'],'cash':r['cash'],'committed':r['committed'],
                            'equity':r['cash']+r['committed'],'realized_pnl':r['realized']}
                           for r in db.execute('SELECT * FROM marks WHERE arm=? ORDER BY ts',(arm,))]})
        decisions=[json.loads(r[0]) for r in db.execute('SELECT payload FROM decisions WHERE arm=?',(arms[0],))]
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
