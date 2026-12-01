"""Conservative, deterministic EM1 decision and recorded-depth execution primitives.

A caller must supply verified point-in-time market metadata, model input and books.
No order is sent and no missing book or depth is filled by assumption.
"""
from appl.entry_models.pricing import price_ceiling, ev_at, fee
import polars as pl


def _book(book, timestamp, max_age):
    if not book or not book.get('verified') or book.get('received_at') is None:
        return None
    age = timestamp-book['received_at']
    if age < 0 or age > max_age:
        return None
    try:
        bids=sorted([(float(p),float(q)) for p,q in book['bids'] if float(q)>0],reverse=True)
        asks=sorted([(float(p),float(q)) for p,q in book['asks'] if float(q)>0])
    except (KeyError,TypeError,ValueError):
        return None
    if not bids or not asks or not 0 < bids[0][0] < asks[0][0] < 1:
        return None
    return bids,asks


def decide(model, p, category, horizon, decision_ts, books, rate, k=1.0, latency_s=600):
    if latency_s not in (300, 600):
        raise ValueError('latency must be a preregistered 300 or 600 seconds')
    row={'horizon':horizon,'decision_ts':decision_ts,'reference_probability':p,'category':category,'accepted':False}
    d=pl.DataFrame({'p':[p],'category':[category]})
    if not model.in_range(d)[0]: return {**row,'reason':'input_outside_valid_range'}
    if not all(_book(books.get(s),decision_ts,60) for s in ('A','B')):
        return {**row,'reason':'missing_or_invalid_decision_book'}
    ph,se=(float(a[0]) for a in model.predict(d)); candidates=[]
    for side,prob in [('A',ph),('B',1-ph)]:
        bids,asks=_book(books[side],decision_ts,60); bid,ask=bids[0][0],asks[0][0]
        ceiling=price_ceiling(prob,se,k,rate); eligible=ceiling is not None and ask<=ceiling+1e-12
        candidates.append((eligible,ev_at(prob,ask,rate),side,prob,ceiling,bid,ask))
    eligible,ev,side,prob,ceiling,bid,ask=max(candidates,key=lambda x:x[:2]); hs=(ask-bid)/2
    row.update(p_hat=ph,se=se,side=side,p_side=prob,ceiling=ceiling,decision_bid=bid,decision_ask=ask,decision_half_spread=hs,decision_ev=ev,rate=rate)
    if not eligible: return {**row,'reason':'no_positive_ev_at_decision'}
    if hs>0.010000000001: return {**row,'reason':'half_spread_exceeds_one_cent'}
    return {**row,'accepted':True,'reason':'awaiting_post_latency_book','earliest_exec_ts':decision_ts+latency_s,'latency_s':latency_s}


def execute(decision, book, observed_ts, accepting_orders, budget, min_shares=5, notional_target=None, max_age=60):
    row={**decision,'executed':False,'execution_observed_ts':observed_ts}
    if not decision['accepted']: return {**row,'reason':'decision_rejected'}
    if not accepting_orders: return {**row,'reason':'market_not_accepting_orders'}
    if observed_ts < decision['earliest_exec_ts'] or observed_ts>decision['earliest_exec_ts']+60:
        return {**row,'reason':'outside_execution_window'}
    parsed=_book(book,observed_ts,max_age)
    if not parsed: return {**row,'reason':'missing_or_invalid_execution_book'}
    bids,asks=parsed; remaining=float(budget); shares=cost=fees=0.0; filled=[]
    for price,quantity in asks:
        if price>decision['ceiling']+1e-12: break
        unit=price+fee(price,decision['rate']); q=min(quantity,remaining/unit)
        if notional_target is not None:
            q=min(q,max(0.,notional_target-cost)/price)
        if q<=0: break
        shares+=q; cost+=q*price; fees+=q*fee(price,decision['rate']); remaining-=q*unit;filled.append([price,q])
    if shares<min_shares: return {**row,'reason':'insufficient_depth_or_budget','available_shares_under_ceiling':shares}
    return {**row,'executed':True,'reason':'recorded_depth_fill','shares':shares,'acquisition_notional':cost,'fees':fees,'total_acquisition_cost':cost+fees,'levels':filled,'execution_bid':bids[0][0],'execution_ask':asks[0][0],'execution_half_spread':(asks[0][0]-bids[0][0])/2,'book_age_seconds':observed_ts-book['received_at']}


def execute_first(decision, observations, budget, min_shares=5):
    """Use the first valid received book after latency, never a later favorable one.

    Each observation carries observed_ts, book and contemporaneous accepting_orders.
    The caller is responsible for providing the complete observed interval for the chosen token.
    """
    if not decision['accepted']:
        return {**decision, 'executed': False, 'reason': 'decision_rejected'}
    start = decision['earliest_exec_ts']
    for item in sorted(observations, key=lambda x: x['observed_ts']):
        t = item['observed_ts']
        if t < start:
            continue
        if t > start + 60:
            break
        if _book(item.get('book'), t, 60):
            return execute(decision, item['book'], t, item.get('accepting_orders') is True, budget, min_shares)
    return {**decision, 'executed': False, 'reason': 'no_valid_post_latency_book'}
