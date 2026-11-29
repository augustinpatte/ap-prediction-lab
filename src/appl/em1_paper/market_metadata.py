"""Cross-check Gamma and documented CLOB market metadata without trading."""
from __future__ import annotations

import json
import math


def compare_market_info(gamma, clob):
    """Reject conflicting token labels, fee curves and market parameters.

    Base fees expressed in basis points are recorded separately from curve rate;
    the two are never treated as interchangeable. Exponents other than one remain
    unverified because the registered historical model uses a different rule.
    """
    try:
        tokens=gamma['clobTokenIds']; outcomes=gamma['outcomes']
        tokens=json.loads(tokens) if isinstance(tokens,str) else tokens
        outcomes=json.loads(outcomes) if isinstance(outcomes,str) else outcomes
        if len(tokens)!=2 or len(outcomes)!=2 or len(set(map(str,tokens)))!=2:
            raise ValueError('invalid Gamma token mapping')
        clob_tokens=clob['t']
        if [(str(x['t']),x['o']) for x in clob_tokens] != list(zip(map(str,tokens),outcomes)):
            raise ValueError('token or outcome mapping conflict')
        tick=float(clob['mts']);minimum=float(clob['mos'])
        if not (math.isfinite(tick) and 0 < tick < 1 and math.isfinite(minimum) and minimum > 0):
            raise ValueError('invalid market parameters')
        gamma_tick=gamma.get('orderPriceMinTickSize'); gamma_min=gamma.get('orderMinSize')
        if gamma_tick is not None and (not math.isfinite(float(gamma_tick)) or abs(float(gamma_tick)-tick)>1e-12): raise ValueError('tick conflict')
        if gamma_min is not None and (not math.isfinite(float(gamma_min)) or abs(float(gamma_min)-minimum)>1e-12): raise ValueError('minimum size conflict')
        enabled=gamma.get('feesEnabled'); g=gamma.get('feeSchedule'); c=clob.get('fd')
        if (enabled is False and isinstance(c,dict) and not isinstance(c.get('r'),bool)
                and c.get('r') is not None and float(c['r']) == 0):
            rate=0.; fee_status='cross_checked_fee_free'
        elif enabled is True and isinstance(g,dict) and isinstance(c,dict):
            rate=float(g['rate']); exponent=float(g['exponent'])
            clob_rate=float(c['r']); clob_exponent=float(c['e'])
            if not (math.isfinite(rate) and math.isfinite(clob_rate) and math.isfinite(clob_exponent)
                    and 0<=rate<1 and exponent==1 and
                    abs(rate-clob_rate)<1e-12 and exponent==clob_exponent):
                raise ValueError('fee curve conflict or unsupported exponent')
            fee_status='cross_checked_curve_unrounded'
        else:
            raise ValueError('fee information unavailable')
        return {'verified':True,'tick_size':tick,'minimum_order_size':minimum,'fee_rate':rate,
                'fee_status':fee_status,'taker_base_fee_bps':clob.get('tbf'),
                'rounding':'five decimal places documented; tie-breaking and per-fill aggregation not established',
                'token_ids':list(map(str,tokens)),'outcomes':outcomes}
    except (KeyError,TypeError,ValueError,OverflowError) as exc:
        return {'verified':False,'reason':str(exc)}


def observe_market_info(client, condition_id, gamma):
    """Read documented per-condition CLOB parameters and compare to Gamma."""
    if not isinstance(condition_id,str) or len(condition_id)!=66 or not condition_id.startswith('0x'):
        raise ValueError('invalid condition identifier')
    int(condition_id[2:],16)
    if str(gamma.get('conditionId','')).lower()!=condition_id.lower():
        raise ValueError('condition mismatch')
    clob=client.get_json('https://clob.polymarket.com/clob-markets/'+condition_id)
    return compare_market_info(gamma,clob)
