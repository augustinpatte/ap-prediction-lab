"""Conservative server clock and observation timing checks."""
from __future__ import annotations

import math


def server_offset(server_time, wall_start, wall_end, mono_start, mono_end, *, max_rtt=3., max_clock_jump=.5):
    """Estimate server-minus-local offset with half-RTT uncertainty.

    Assumes server_time was sampled somewhere within the request interval; it
    cannot infer one-way latency or eliminate server timestamp quantization.
    """
    vals=(server_time,wall_start,wall_end,mono_start,mono_end)
    if any(not math.isfinite(float(x)) for x in vals):
        raise ValueError('nonfinite clock value')
    elapsed=mono_end-mono_start; wall_elapsed=wall_end-wall_start
    if elapsed<0 or wall_elapsed<0:
        raise ValueError('nonmonotonic clock')
    if abs(wall_elapsed-elapsed)>max_clock_jump:
        raise ValueError('wall clock jump')
    if elapsed>max_rtt:
        raise ValueError('server time request too slow')
    return {'offset_seconds':server_time-(wall_start+wall_end)/2,
            'uncertainty_seconds':elapsed/2 + 1.0,
            'rtt_seconds':elapsed,'wall_elapsed_seconds':wall_elapsed,
            'assumption':'server timestamp sampled during request; 1-second quantization allowance'}


def check_observation(exchange_time, receipt_wall, receipt_mono, normalized_mono, cutoff,
                      offset, uncertainty, *, max_age=60., max_future=2.):
    values=(exchange_time,receipt_wall,receipt_mono,normalized_mono,cutoff,offset,uncertainty)
    if any(not math.isfinite(float(x)) for x in values) or uncertainty < 0:
        raise ValueError('invalid timing value')
    if normalized_mono < receipt_mono:
        return {'valid':False,'reason':'nonmonotonic_processing'}
    if receipt_wall > cutoff:
        return {'valid':False,'reason':'received_after_cutoff'}
    # Exchange time translated to local interval includes clock uncertainty.
    estimated=exchange_time-offset
    age_lower=receipt_wall-(estimated+uncertainty)
    age_upper=receipt_wall-(estimated-uncertainty)
    if age_lower < -max_future:
        return {'valid':False,'reason':'future_exchange_time','age_lower':age_lower,'age_upper':age_upper}
    if age_upper > max_age:
        return {'valid':False,'reason':'stale_or_uncertain_exchange_time','age_lower':age_lower,'age_upper':age_upper}
    return {'valid':True,'reason':None,'age_lower':age_lower,'age_upper':age_upper,
            'normalization_seconds':normalized_mono-receipt_mono}


def measure_server_time(client, clock):
    """Record a bracketed GET /time sample from the documented public endpoint."""
    ws=clock.time(); ms=clock.monotonic()
    value=client.get_json('https://clob.polymarket.com/time')
    me=clock.monotonic(); we=clock.time()
    if isinstance(value,bool) or not isinstance(value,(int,float)):
        raise ValueError('unexpected server time response')
    return {**server_offset(float(value),ws,we,ms,me),'server_time':float(value),
            'request_wall_start':ws,'request_wall_end':we,'request_mono_start':ms,'request_mono_end':me}


def compare_clock_samples(previous, current, *, max_clock_jump=.5):
    """Reject wall-clock discontinuities between independent server-time samples."""
    wall=current['request_wall_end']-previous['request_wall_end']
    mono=current['request_mono_end']-previous['request_mono_end']
    if mono < 0 or wall < 0 or abs(wall-mono)>max_clock_jump:
        raise ValueError('wall clock jump between samples')
    return {'wall_elapsed_seconds':wall,'monotonic_elapsed_seconds':mono,
            'wall_monotonic_difference':wall-mono}
