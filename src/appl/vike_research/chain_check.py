"""Actual-chain test of the Protocol V2 verifier on a bounded sample OUTSIDE the reserved research cohort. No Vike request.

Neg-risk: every market of 8 temperature events with observation dates 2026-12-03..06 (decision instants before the reserved
period), identities from cached listings, outcomes read from Polygon only. Cross-check: the range that resolved YES against the
station maximum rebuilt from cached reports. Binary: recent ConditionResolved logs of the BinaryModule (its markets in this
window are short crypto ones, outside every study). Nothing is scored against any price or model.
"""
from __future__ import annotations

import collections
import hashlib
import json
from datetime import date, datetime, timezone

from ..ingestion.rpc import BINARY_MODULE, NEGRISK_MODULE, RpcClient, RpcRefused
from ..multi_strategy import settlement_v2 as v2
from . import ROOT, replay, rules, sample, weather
from .discovery import cached_listings

OUT = ROOT / 'reports/vike_replay_readiness/actual_chain_verification_results.json'
DATES = (date(2026, 12, 3), date(2026, 12, 6))
EVENTS, TRACED, LOG_SPAN, MAX_LOG_WINDOWS = 8, 3, 10, 60


def sample_events(rows, guards, pinned) -> dict:
    """(city, date) -> its V2 markets; the first EVENTS events in hash order."""
    events = collections.defaultdict(list)
    for r in rows:
        m = sample.WEATHER_SLUG.match(r['slug'])
        if not m or m['city'] not in pinned:
            continue
        day = sample.slug_date(m)
        tokens = [str(t) for t in r['token_ids']]
        if day is None or not DATES[0] <= day <= DATES[1] or not v2.identity(r['condition_id'], tokens) or replay.admissible(r, *guards):
            continue
        lo, hi, _ = sample.parse_bracket(m['bracket'])
        events[(m['city'], day)].append({'cid': r['condition_id'].lower(), 'tokens': tokens, 'lo': lo, 'hi': hi})
    order = sorted(events, key=lambda k: hashlib.sha256(f'chain-check:{k[0]}:{k[1]}'.encode()).hexdigest())
    return {k: events[k] for k in order[:EVENTS]}


def first_block_with_result(rpc, verifier, found: dict, low: int, high: int) -> int:
    """Binary search of the first block whose state shows a result (needs an endpoint that keeps historical state)."""
    cid = int(found['condition_id'], 16)
    while low < high:
        mid = (low + high) // 2
        if v2.decode_uint_array(rpc.contract_read(found['contract'], 'getResult(bytes31)', [cid], mid)):
            high = mid
        else:
            low = mid + 1
    return low


def block_at(rpc, ts: int, high: int) -> int:
    low = max(1, high - 600_000)
    while low < high:
        mid = (low + high) // 2
        if int(rpc.call('eth_getBlockByNumber', [hex(mid), False])['timestamp'], 16) < ts:
            low = mid + 1
        else:
            high = mid
    return low


def receipt_matches(rpc, log: dict) -> bool:
    receipt = rpc.call('eth_getTransactionReceipt', [log['transactionHash']])
    same = [x for x in (receipt or {}).get('logs', []) if x.get('logIndex') == log.get('logIndex')]
    return (receipt or {}).get('status') == '0x1' and len(same) == 1 and all(
        same[0].get(k) == log.get(k) for k in ('address', 'data', 'topics', 'blockNumber'))


def trace_log(rpc, verifier, record: dict, found: dict, since: int) -> dict:
    """Find the block where the result first appeared and read the module's event there."""
    block = first_block_with_result(rpc, verifier, found, since, verifier.block)
    logs = rpc.call('eth_getLogs', [{'address': found['contract'], 'fromBlock': hex(block), 'toBlock': hex(block)}])
    out = {'block': block, 'direct_log': False}
    for log in logs:
        topics = [str(t).lower() for t in log.get('topics', [])]
        if topics[:1] == [v2.RESOLVED_TOPIC] and topics[1] == found['condition_id']:
            vector = v2.decode_condition_resolved(log, found['condition_id'], found['contract'])
            out |= {'direct_log': True, 'log_matches_state': vector == record['result'], 'receipt_matches': receipt_matches(rpc, log),
                    'transaction': log['transactionHash']}
    return out


def binary_sample(rpc, verifier, wanted: int = 5) -> dict:
    """Recent BinaryModule resolutions, found by their events, then verified the same way as any position."""
    seen, high = [], verifier.block
    for _ in range(MAX_LOG_WINDOWS):
        logs = rpc.call('eth_getLogs', [{'address': BINARY_MODULE, 'fromBlock': hex(high - LOG_SPAN + 1), 'toBlock': hex(high),
                                         'topics': [v2.RESOLVED_TOPIC]}])
        seen += logs
        if len(seen) >= wanted:
            break
        high -= LOG_SPAN
    out = collections.Counter()
    examples = []
    for log in seen[:wanted]:
        cid = log['topics'][1].lower()
        tokens = [str(int(cid, 16)), str(int(cid, 16) | 1)]
        vector = v2.decode_condition_resolved(log, cid, BINARY_MODULE)
        record = verifier.verify(cid, tokens)
        out['events_read'] += 1
        out[record['status']] += 1
        out['state_equals_event'] += record.get('result') == vector
        out['receipt_matches'] += receipt_matches(rpc, log)
        out['fractional'] += vector[0] not in (0, v2.DENOMINATOR)
        out['stored_directly'] += record['status'] == 'verified' and verifier.stored_directly(v2.identity(cid, tokens))
        examples.append({'transaction': log['transactionHash'], 'block': int(log['blockNumber'], 16), 'result': vector})
    return {'counts': dict(out), 'public_examples': examples[:3]}


def run(progress=print) -> dict:
    pinned = rules.baseline()
    events = sample_events(cached_listings().values(), sample.guards(), pinned)
    rpc = RpcClient(max_download_bytes=60_000_000)
    out = {'run_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'sample': {'events': len(events), 'dates': [str(d) for d in DATES]},
           'endpoint': rpc.label.split('/')[2]}
    try:
        verifier = v2.Verifier(rpc)
        out['pinned_block'] = verifier.block
        out['module_routing_confirmed_on_chain'] = {'binary': verifier.routed(1), 'negrisk': verifier.routed(2)}
        counts: collections.Counter = collections.Counter()
        weather_check: collections.Counter = collections.Counter()
        traces = []
        for (city, day), markets in events.items():
            winners = []
            records = []
            for m in markets:
                record = verifier.verify(m['cid'], m['tokens'])
                counts['conditions'] += 1
                counts[record['status']] += 1
                if record['status'] != 'verified':
                    continue
                direct = verifier.stored_directly(v2.identity(m['cid'], m['tokens']))
                counts['stored_directly' if direct else 'derived_from_sibling_results'] += 1
                records.append((m, record, direct))
                if record['result'][0] == v2.DENOMINATOR:
                    winners.append(m)
            weather_check['events'] += 1
            weather_check[f'events_with_{len(winners)}_yes_range'] += 1
            if len(winners) == 1:
                observed, _ = weather.station_data(pinned[city]['station'], pinned[city]['unit'], corrected=True)
                got = observed.get(day)
                if got is None:
                    weather_check['no_station_maximum'] += 1
                else:
                    w = winners[0]
                    inside = (w['lo'] is None or got >= w['lo']) and (w['hi'] is None or got <= w['hi'])
                    weather_check['station_maximum_inside_the_yes_range' if inside else 'station_maximum_outside_the_yes_range'] += 1
            if len(traces) < TRACED and winners:
                found = v2.identity(winners[0]['cid'], winners[0]['tokens'])
                since = block_at(rpc, int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()) - 86_400, verifier.block)
                record = next(r for m, r, _ in records if m['cid'] == winners[0]['cid'])
                traces.append(trace_log(rpc, verifier, record, found, since))
        absent = f'0x{(2 << 248) | (int(hashlib.sha256(b"no such condition").hexdigest()[:32], 16) << 120) | (3 << 104):064x}'
        unknown = verifier.verify(absent, [str(int(absent, 16)), str(int(absent, 16) | 1)])
        out |= {'negrisk_temperature': dict(counts), 'cross_check_with_station_reports': dict(weather_check),
                'resolution_events': traces, 'never_resolved_identifier_status': unknown['status'],
                'binary_module': binary_sample(rpc, verifier)}
    except (RpcRefused, RuntimeError) as exc:
        out['stopped'] = str(exc)
    finally:
        out['rpc'] = {'requests': rpc.requests_made, 'bytes': rpc.bytes_downloaded}
        rpc.close()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    replay.registry({'stage': 'chain_check', 'conditions': out.get('negrisk_temperature', {}).get('conditions'), 'stopped': out.get('stopped')})
    return out
