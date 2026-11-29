"""Conservative recorded-bid depth valuation; no orders are sent."""
from __future__ import annotations

import math
import json
from appl.v4_em1.execution import _book


def summarize_midpoint_history(points, *, max_open_gap=60):
    """Summarize sampled midpoint marks only with complete bounded coverage."""
    if len(points)<2 or not any(p['open_positions'] for p in points):
        return {'max_drawdown':None,'coverage':'insufficient observations'}
    if any(p['equity'] is None for p in points):
        return {'max_drawdown':None,'coverage':'missing midpoint marks'}
    for before,after in zip(points,points[1:]):
        if after['timestamp']<=before['timestamp']:
            raise ValueError('nonmonotonic valuation history')
        if before['open_positions'] and after['timestamp']-before['timestamp']>max_open_gap:
            return {'max_drawdown':None,'coverage':'gap while positions were open'}
    peak=0.;drawdown=0.
    for point in points:
        value=float(point['equity'])
        if not math.isfinite(value) or value<=0:
            raise ValueError('invalid valuation equity')
        peak=max(peak,value);drawdown=max(drawdown,1-value/peak)
    return {'max_drawdown':drawdown,'coverage':'complete at recorded points with bounded open-position gaps',
            'basis':'sampled theoretical midpoint before liquidation fees; not executable market-risk drawdown'}


def latest_books(db, positions):
    """Read recent recorded books for the specified tokens without requesting data."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'").fetchone():
        return {}
    books = {}
    for position in positions:
        token=position['token_id']
        if token in books: continue
        rows=db.execute('SELECT payload FROM observations WHERE market=? ORDER BY received DESC LIMIT 20',
                        (position['market'],)).fetchall()
        for row in rows:
            book=json.loads(row['payload']).get('book')
            if book and book.get('token_id')==token:
                books[token]=book
                break
    return books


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
