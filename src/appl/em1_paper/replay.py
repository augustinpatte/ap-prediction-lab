"""Deterministic offline replay of recorded or reconstructed EM1 events.

The replay is a simulator, not a collector. Every event is supplied by the
caller with an explicit timestamp, and the runner refuses any observation that
would have been unavailable at that point. Evidence level L2 means assumed
prices and execution; L3 means recorded depth under the strict contract in l3.py. Neither is prospective
paper evidence (L4).

THIS MODULE IS AN ENGINEERING REPLAY OF CALLER-SUPPLIED DECISIONS. It never invokes the frozen model, so its
results are not EM1 evidence whatever the book quality. The genuine frozen-model replay is genuine.py.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from appl.em1_paper.engine import Engine, make_arms
from appl.em1_paper.l3 import l3_errors

EVENT_TYPES = ('market', 'decision', 'book', 'settlement')
EVIDENCE_LEVELS = ('L2', 'L3')
# Diagnostic protocols are deliberately absent: they are not recorded executable depth (see l3.py).
from appl.em1_paper.l3 import L3_PROTOCOLS  # noqa: E402


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def load_events(path):
    """Load a JSONL event stream and reject malformed or unordered records."""
    events = []
    with Path(path).open() as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError as exc:
                raise ValueError(f'invalid JSON on line {line_number}') from exc
            if not isinstance(event, dict) or event.get('type') not in EVENT_TYPES:
                raise ValueError(f'unsupported event type on line {line_number}')
            if not _number(event.get('ts')):
                raise ValueError(f'invalid event timestamp on line {line_number}')
            event['_sequence'] = len(events)
            events.append(event)
    if not events:
        raise ValueError('empty replay stream')
    events.sort(key=lambda item: (item['ts'], item['_sequence']))
    return events


def _validate_market(market):
    required = ('id', 'event_id', 'end', 'category', 'tokens', 'outcomes')
    if not isinstance(market, dict) or any(key not in market for key in required):
        raise ValueError('incomplete replay market')
    if len(market['tokens']) != 2 or len(set(map(str, market['tokens']))) != 2:
        raise ValueError('replay market must be binary')
    if len(market['outcomes']) != 2:
        raise ValueError('replay market needs two outcomes')


def _validate_book(book, level, side, market, ts, tokens=None):
    if not isinstance(book, dict):
        raise ValueError('invalid replay book')
    if not _number(book.get('received_at')) or not math.isfinite(book['received_at']) or book['received_at'] > ts:
        raise ValueError('book is unavailable at the replay clock')
    if level == 'L3':
        expected = tokens[0 if side == 'A' else 1] if tokens else None
        errors = l3_errors(book, market_id=market, token_id=expected, expected_side_token=expected, replay_clock=ts)
        if errors:
            raise ValueError('L3 replay requires verified recorded depth: ' + errors[0])
        return
    if book.get('protocol') != 'REPLAY-ASSUMED':
        raise ValueError('L2 replay requires explicitly assumed books')
    if not book.get('bids') or not book.get('asks'):
        raise ValueError('replay book needs both sides')
    if any(len(level_row) != 2 or not _number(level_row[0]) or not _number(level_row[1])
           or not math.isfinite(level_row[0]) or not math.isfinite(level_row[1])
           for level_row in list(book['bids']) + list(book['asks'])):
        raise ValueError('invalid replay book level')
    if not 0 < book['bids'][0][0] < book['asks'][0][0] < 1:
        raise ValueError('crossed or out-of-range replay book')


def assumed_book(ts, bid, ask, depth=1e9, token_id=None, condition_id=None):
    """Build an explicitly labelled L2 book from an assumed execution price."""
    if not (0 < bid < ask < 1):
        raise ValueError('invalid assumed quote')
    return {'verified': True, 'assumed': True, 'protocol': 'REPLAY-ASSUMED',
            'received_at': ts, 'token_id': token_id, 'condition_id': condition_id,
            'bids': [[float(bid), float(depth)]], 'asks': [[float(ask), float(depth)]]}


def replay(events, *, arms=None, initial_capital=1000., evidence='L2'):
    """Run one event stream through the paper engine.

    Returns a report with per-arm outcomes and an explicit evidence label. The
    caller owns the input data and must have established its provenance.
    """
    if evidence not in EVIDENCE_LEVELS:
        raise ValueError('unsupported replay evidence level')
    arms = tuple(make_arms()) if arms is None else tuple(arms)
    events = sorted(events, key=lambda item: (item['ts'], item.get('_sequence', 0)))
    engine = Engine(':memory:', None, arms=arms, initial_capital=initial_capital)
    markets, decisions = {}, {}
    counts = {name: 0 for name in EVENT_TYPES}
    rejections = []
    try:
        for event in events:
            ts, kind = float(event['ts']), event['type']
            counts[kind] += 1
            if kind == 'market':
                market = event['market']
                _validate_market(market)
                if market['end'] < ts:
                    raise ValueError('market admitted after its end')
                engine.admit(market, ts)
                markets[market['id']] = market
            elif kind == 'decision':
                market_id, horizon = event['market_id'], event['horizon']
                if market_id not in markets:
                    raise ValueError('decision for an unknown market')
                due = float(event['due'])
                if ts < due:
                    raise ValueError('decision event precedes its due time')
                payload = dict(event['decision'])
                payload['decision_ts'] = due
                market = markets[market_id]
                if payload.get('accepted'):
                    side = payload.get('side')
                    expected_token = market['tokens'][0 if side == 'A' else 1]
                    if str(payload.get('token_id')) != str(expected_token):
                        raise ValueError('decision token does not match its side')
                rows = engine.record_decision(market_id, horizon, due, payload)
                for row in rows:
                    decisions[f"{row['arm']}:{market_id}:{horizon}"] = row
            elif kind == 'book':
                market_id, side = event['market_id'], event['side']
                if market_id not in markets or side not in ('A', 'B'):
                    raise ValueError('book for an unknown market or side')
                book = event['book']
                _validate_book(book, evidence, side, market_id, ts, markets[market_id]['tokens'])
                expected_token = markets[market_id]['tokens'][0 if side == 'A' else 1]
                if book.get('token_id') is not None and str(book['token_id']) != str(expected_token):
                    raise ValueError('book token does not match its side')
                book_id = event.get('book_id') or f"{market_id}:{side}:{book['received_at']}"
                for key, decision in decisions.items():
                    if decision['market'] != market_id or decision['side'] != side:
                        continue
                    if engine.db.execute('SELECT 1 FROM executions WHERE id=?', (key,)).fetchone():
                        continue
                    if book['received_at'] < decision['earliest_exec_ts']:
                        continue
                    result = engine.attempt(key, book_id, book, book['received_at'], True,
                                            processed_at=book['received_at'])
                    if result is not None and not result.get('executed'):
                        rejections.append({'decision': key, 'reason': result.get('reason')})
                    elif result is not None and result.get('executed'):
                        for arm in arms:
                            engine.report(arm, book['received_at'])
            elif kind == 'settlement':
                market_id = event['market_id']
                market = markets.get(market_id)
                if not market:
                    raise ValueError('settlement for an unknown market')
                winning = str(event['winning_token'])
                if winning not in list(map(str, market['tokens'])):
                    raise ValueError('settlement token does not belong to the market')
                for row in engine.db.execute("SELECT id FROM positions WHERE market=? AND settled=0", (market_id,)).fetchall():
                    opened = json.loads(engine.db.execute('SELECT payload FROM positions WHERE id=?', (row[0],)).fetchone()[0])['opened_at']
                    if ts < opened:
                        raise ValueError('settlement precedes position opening')
                    engine.settle(row[0], {'source': 'synthetic', 'final': True,
                                           'settlement_available': True, 'received_at': ts,
                                           'winning_token': winning})
                for arm in arms:
                    engine.report(arm, ts)
        final_ts = float(events[-1]['ts'])
        reports = {arm: engine.report(arm, final_ts) for arm in arms}
        executions = engine.db.execute('SELECT count(*) FROM executions').fetchone()[0]
    finally:
        engine.close()
    return {
        'mode': 'engineering_replay_of_supplied_decisions',
        'model_invoked': False,
        'epistemic_status': 'engineering demonstration; the decisions were supplied by the caller, so this is NOT EM1 evidence',
        'evidence_level': evidence,
        'evidence_note': ('L2 assumed prices and execution' if evidence == 'L2'
                          else 'L3 recorded depth; simulated fills only'),
        'arms': list(arms),
        'initial_capital': initial_capital,
        'events': counts,
        'decisions': len(decisions),
        'executions': executions,
        'rejections': rejections,
        'reports': reports,
        'input_digest': hashlib.sha256(json.dumps(
            [{k: v for k, v in event.items() if k != '_sequence'} for event in events],
            sort_keys=True, allow_nan=False).encode()).hexdigest(),
    }
