"""Bounded planning for condition-resolution scanning.

The existing scanner advances at most four ten-block windows per poll. That is
adequate only when each condition is scanned from a narrow window near its
resolution, not from the block at which the market was first admitted.
"""
from __future__ import annotations

import math

POLYGON_BLOCK_SECONDS = 2.1


def scan_plan(*, horizon_seconds, lead_seconds=3600, block_seconds=POLYGON_BLOCK_SECONDS,
              blocks_per_window=10, windows_per_poll=4, poll_seconds=60, open_conditions=1,
              scan_mode='per_condition'):
    """Estimate windows and polls for a targeted versus lifetime scan.

    Returns only planning arithmetic. It does not query a node or authorize a
    scan, and it assumes the documented ten-block free-tier limit.
    """
    for name, value in (('horizon_seconds', horizon_seconds), ('lead_seconds', lead_seconds),
                        ('block_seconds', block_seconds), ('poll_seconds', poll_seconds),
                        ('open_conditions', open_conditions)):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
            raise ValueError(f'invalid {name}')
    if not (1 <= blocks_per_window <= 10) or not (1 <= windows_per_poll <= 20):
        raise ValueError('invalid scan bounds')
    lifetime_blocks = horizon_seconds / block_seconds
    targeted_seconds = min(horizon_seconds, lead_seconds)
    targeted_blocks = targeted_seconds / block_seconds
    blocks_per_poll = blocks_per_window * windows_per_poll
    blocks_per_minute = blocks_per_poll * 60 / poll_seconds
    chain_blocks_per_minute = 60 / block_seconds
    if scan_mode not in ('per_condition', 'shared_cursor'):
        raise ValueError('invalid scan mode')
    # With one cursor per condition every cursor must cover the whole chain, so the
    # work needed to keep up is chain growth times the number of open conditions.
    # A shared cursor with a topic filter needs chain growth once.
    required_blocks_per_minute = chain_blocks_per_minute * (open_conditions if scan_mode == 'per_condition' else 1)
    scan_multiplier = open_conditions if scan_mode == 'per_condition' else 1
    lifetime_polls = math.ceil(lifetime_blocks * scan_multiplier / blocks_per_poll)
    targeted_polls = math.ceil(targeted_blocks * scan_multiplier / blocks_per_poll)
    return {
        'open_conditions': open_conditions,
        'lifetime_blocks_per_condition': lifetime_blocks,
        'targeted_blocks_per_condition': targeted_blocks,
        'blocks_scanned_per_poll': blocks_per_poll,
        'blocks_scanned_per_minute': blocks_per_minute,
        'chain_blocks_per_minute': chain_blocks_per_minute,
        'scan_mode': scan_mode,
        'required_blocks_per_minute': required_blocks_per_minute,
        'capacity_to_required_ratio': blocks_per_minute / required_blocks_per_minute,
        'keeps_up_with_chain_when_polled_every_minute': blocks_per_minute >= required_blocks_per_minute,
        'lifetime_polls': lifetime_polls,
        'targeted_polls': targeted_polls,
        'lifetime_minutes_at_one_poll_per_minute': lifetime_polls,
        'targeted_minutes_at_one_poll_per_minute': targeted_polls,
        'reduction_factor': (lifetime_blocks / targeted_blocks) if targeted_blocks else None,
        'note': 'A lifetime scan from admission is infeasible for long horizons; start near the scheduled end.',
    }
