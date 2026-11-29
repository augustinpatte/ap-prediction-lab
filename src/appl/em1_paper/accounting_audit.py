"""Read-only consistency checks for the six paper portfolio ledgers."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sqlite3
from urllib.parse import quote

from appl.em1_paper.engine import ARMS


def inspect_accounting(path):
    """Audit one consistent database snapshot without changing state.

    Checks derive expected cash from persisted acquisitions and settlements.
    A passing result checks accounting consistency, not execution or profitability.
    """
    db=sqlite3.connect('file:'+quote(str(Path(path).resolve()))+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    errors=Counter()
    try:
        db.execute('BEGIN')
        if [r[0] for r in db.execute('PRAGMA quick_check')] != ['ok']:
            errors['database_integrity']+=1
        cash={r['arm']:r['amount'] for r in db.execute('SELECT arm,amount FROM cash')}
        if set(cash)!=set(ARMS): errors['portfolio_set']+=1
        markets={r['id']:json.loads(r['metadata']) for r in db.execute('SELECT id,metadata FROM markets')}
        decisions={r['id']:json.loads(r['payload']) for r in db.execute('SELECT id,payload FROM decisions')}
        executions={r['id']:json.loads(r['payload']) for r in db.execute('SELECT id,payload FROM executions')}
        settlements={r['id']:json.loads(r['payload']) for r in db.execute('SELECT id,payload FROM settlements')}
        positions=db.execute('SELECT id,arm,market,event_id,payload,settled FROM positions').fetchall()
        summaries={arm:{'cash':cash.get(arm),'acquisition_cost':0.,'settlement_proceeds':0.,'committed':0.,
                        'open_positions':0,'settled_positions':0} for arm in ARMS}
        event_exposure=defaultdict(float); open_markets=Counter();position_ids=set()
        def number(value):
            try: out=float(value)
            except (TypeError,ValueError,OverflowError): return None
            return out if math.isfinite(out) else None
        for row in positions:
            ident=row['id'];position_ids.add(ident);arm=row['arm']
            if arm not in summaries:
                errors['unknown_portfolio']+=1;continue
            try: position=json.loads(row['payload'])
            except (ValueError,TypeError): errors['invalid_position_payload']+=1;continue
            cost=number(position.get('total_acquisition_cost'));notional=number(position.get('acquisition_notional'))
            shares=number(position.get('shares'));fee=number(position.get('fees'));token=position.get('token_id')
            if (cost is None or notional is None or shares is None or fee is None or
                    cost < 0 or notional < 0 or fee < 0 or shares<=0 or abs(cost-notional-fee)>1e-7):
                errors['invalid_position_economics']+=1;continue
            summaries[arm]['acquisition_cost']+=cost
            market=markets.get(row['market'])
            if not market or token not in market.get('tokens',[]): errors['market_token_mismatch']+=1
            if (not market or market.get('event_id') != row['event_id'] or
                    position.get('event_id') != row['event_id'] or position.get('market') != row['market']):
                errors['position_identity_mismatch']+=1
            decision=decisions.get(ident);execution=executions.get(ident)
            if not decision or decision.get('token_id')!=token or decision.get('arm')!=arm or decision.get('market')!=row['market'] or decision.get('event_id')!=row['event_id']:
                errors['decision_identity_mismatch']+=1
            execution_cost=number(execution.get('total_acquisition_cost')) if execution else None
            if (not execution or execution.get('executed') is not True or execution.get('token_id')!=token
                    or execution_cost is None or abs(execution_cost-cost)>1e-7):
                errors['execution_mismatch']+=1
            settlement=settlements.get(ident)
            if row['settled'] not in (0,1): errors['invalid_settled_flag']+=1
            if bool(row['settled']) != (settlement is not None): errors['settlement_state_mismatch']+=1
            if row['settled']:
                summaries[arm]['settled_positions']+=1
                payout=number(settlement.get('payout')) if settlement else None
                pnl=number(settlement.get('realized_pnl')) if settlement else None
                if payout is None or payout < 0 or payout>shares+1e-7 or pnl is None or abs(pnl-(payout-cost))>1e-7:
                    errors['invalid_settlement_economics']+=1
                else: summaries[arm]['settlement_proceeds']+=payout
            else:
                summaries[arm]['open_positions']+=1;summaries[arm]['committed']+=cost
                event_exposure[(arm,row['event_id'])]+=cost;open_markets[(arm,row['market'])]+=1
        errors['orphan_settlement']+=len(set(settlements)-position_ids)
        errors['orphan_filled_execution']+=sum(bool(v.get('executed')) and k not in position_ids for k,v in executions.items())
        errors['p1_multiple_open_market']+=sum(count>1 for (arm,_),count in open_markets.items() if arm.startswith('P1'))
        errors['p2_event_cap']+=sum(value>50+1e-7 for (arm,_),value in event_exposure.items() if arm.startswith('P2'))
        for arm,summary in summaries.items():
            observed=number(summary['cash'])
            expected=1000-summary['acquisition_cost']+summary['settlement_proceeds']
            summary['expected_cash']=expected
            if observed is None or observed < 0: errors['invalid_cash']+=1
            elif abs(observed-expected)>1e-6: errors['cash_mismatch']+=1
        errors={key:value for key,value in sorted(errors.items()) if value}
        return {'passed':not errors,'errors':errors,'portfolios':summaries,
                'scope':'persisted paper accounting only; no execution or profitability validation'}
    finally:
        db.close()
