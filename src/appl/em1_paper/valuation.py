"""Conservative recorded-bid depth valuation; no orders are sent."""
from __future__ import annotations

import math
from appl.v4_em1.execution import _book


def liquidation_estimate(positions, books, now, *, max_age=60, fee_rates=None):
    """Allocate each token's observed bid depth once across positions.

    A partial result is only the observed proceeds, never a full-position mark.
    Missing fee parameters make net proceeds unavailable, not zero cost.
    """
    fee_rates = fee_rates or {}
    remaining={}
    results=[]
    for position in sorted(positions,key=lambda p:str(p['id'])):
        token=str(position['token_id']); qty=float(position['shares'])
        if not math.isfinite(qty) or qty <= 0:
            raise ValueError('invalid position quantity')
        book=books.get(token)
        parsed=_book(book,now,max_age)
        if not parsed or book.get('token_id') != token or book.get('condition_id') != position.get('market'):
            results.append({'id':position['id'],'status':'unavailable','quantity':qty,'observed_quantity':0.,'gross_proceeds':None,'net_proceeds':None,'theoretical_midpoint_value':None})
            continue
        if token not in remaining:
            remaining[token]=[[p,q] for p,q in parsed[0]]
        left=qty; gross=fee=0.; rate=fee_rates.get(token)
        if rate is not None and (not math.isfinite(rate) or rate < 0):
            raise ValueError('invalid fee rate')
        for level in remaining[token]:
            price,available=level
            take=min(left,available)
            gross+=take*price
            if rate is not None: fee+=take*rate*price*(1-price)
            level[1]-=take; left-=take
            if left <= 1e-12: break
        observed=qty-left
        status='fully_observed' if left<=1e-12 else ('partially_observed' if observed>0 else 'unavailable')
        results.append({'id':position['id'],'status':status,'quantity':qty,'observed_quantity':observed,
                        'gross_proceeds':gross if observed else None,
                        'net_proceeds':gross-fee if observed and rate is not None else None,
                        'theoretical_midpoint_value':qty*(parsed[0][0][0]+parsed[1][0][0])/2})
    return {'positions':results,'fully_observed':sum(x['status']=='fully_observed' for x in results),
            'position_count':len(results), 'complete_net_valuation':all(x['status']=='fully_observed' and x['net_proceeds'] is not None for x in results),
            'basis':'recorded bid depth; displayed liquidity does not guarantee execution',
            'midpoint_basis':'theoretical midpoint before liquidation fees; not an executable value'}
