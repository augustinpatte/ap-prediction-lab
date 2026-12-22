"""FRESHNESS-PILOT-2, hand-started, one step at a time. Run from the CAMPAIGN folder (the Vike key is read from its .env and is
never printed):

    cd ../ap-prediction-lab
    PYTHONPATH=../ap-prediction-lab-continuous/src .venv/bin/python ../ap-prediction-lab-continuous/scripts/freshness_pilot.py STEP

STEP: sample (8 listing + 16 metadata requests), round (2), books (4), report (0 requests).
"""
from __future__ import annotations

import gzip
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.config import Config  # noqa: E402
from appl.continuous import freshness as F  # noqa: E402
from appl.multi_strategy.holdout_identity import ProtectedRegistry  # noqa: E402

CAMPAIGN = ROOT.parent / 'ap-prediction-lab'
OUT = ROOT / 'data/continuous/freshness_pilot'
REPORT = ROOT / 'reports/continuous_2/freshness_results.json'


def replay_done_today() -> bool:
    """The campaign log shows a finished replay run in the current UTC day. Read only."""
    log = Path.home() / 'Library/Logs/AP-Prediction-Lab/replay.log'
    today = datetime.now(timezone.utc).date().isoformat()
    return log.exists() and any(line.startswith(f'REPLAY END {today}') and 'exit=0' in line for line in log.read_text().splitlines())


def door() -> F.Door:
    return F.Door(Config(CAMPAIGN), CAMPAIGN / 'data/multi_strategy/quota_state.json', OUT, replay_done_today=replay_done_today,
                  campaign_latch=CAMPAIGN / 'data/vike_expanded/refused.json')


def load(name: str):
    return json.loads((OUT / name).read_text())


def save(name: str, obj) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, indent=1, sort_keys=True) + '\n')


def sample() -> None:
    if (OUT / 'sample.json').exists():
        raise SystemExit('the sample is already drawn; it is not drawn twice')
    registry = ProtectedRegistry.from_json(json.loads((CAMPAIGN / 'data/protected/identity_registry.json').read_text()))
    d, pages = door(), {}
    for topic in F.TOPICS:
        pages[topic] = d.get(f'listing {topic}', '/v1/polymarket/markets', {'active': 'true', 'limit': 100, 'query': topic})['body']
    now_s = time.time()
    markets, refused = F.select(pages, registry, now_s)
    dropped = 0
    for m in list(markets):
        if not m['checked']:
            continue
        rows = d.get(f'metadata {m["topic"]}', f'/v1/polymarket/markets/{m["cid"]}')['body']
        event = (rows[0].get('event_id') if rows else None)
        sport = not F.apply_category(m, rows)
        held = event is not None and str(event) in registry.events
        if sport or held:
            markets.remove(m)
            dropped += 1
    for m in markets:
        m['bin'] = F.time_bin(m['end_s'] - now_s)
    save('sample.json', {'drawn_s': now_s, 'markets': markets, 'screened_out': refused, 'dropped_after_metadata': dropped,
                         'listed': {k: len(v) for k, v in pages.items()}})
    print(json.dumps({'markets': len(markets), 'screened_out': refused, 'dropped_after_metadata': dropped,
                      'listed': {k: len(v) for k, v in pages.items()}, 'requests_used': d.used()}))


def one_round() -> None:
    markets = load('sample.json')['markets']
    rounds = load('rounds.json') if (OUT / 'rounds.json').exists() else []
    if len(rounds) >= 5:
        raise SystemExit('five rounds are done')
    tokens = ','.join(t for m in markets for t in m['tokens'])
    d = door()
    to_ms = int(time.time() * 1000)
    params = {'token_ids': tokens, 'from_ms': to_ms - F.LOOKBACK_MS, 'to_ms': to_ms, 'limit': 50_000}
    first = d.get(f'window {len(rounds) + 1}', '/v1/polymarket/events', params)
    complete = not first['body'].get('has_more')
    time.sleep(F.RECHECK_WAIT_S)
    second = d.get(f'recheck {len(rounds) + 1}', '/v1/polymarket/events', params | {'from_ms': to_ms - F.RECHECK_MS})
    rounds.append(F.measure_round(markets, first, second, complete))
    save('rounds.json', rounds)
    r = rounds[-1]
    print(json.dumps({'round': len(rounds), 'rows': r['rows'], 'complete': complete, 'delay_upper_bound_s': r['delay_upper_bound_s'],
                      'request_seconds': r['request_seconds'], 'recheck': r['recheck'], 'requests_used': d.used()}))


def books() -> None:
    markets, rounds = load('sample.json')['markets'], load('rounds.json')
    if (OUT / 'books.json').exists():
        raise SystemExit('the order book requests are done')
    last = rounds[-1]['tokens']
    ranked = sorted((t for m in markets for t in m['tokens']), key=lambda t: (last[t]['rows'], t))
    picks = [('quiet', t) for t in ranked[:2]] + [('busy', t) for t in ranked[-2:]]
    d, out = door(), []
    for kind, token in picks:
        ts = int(time.time() * 1000)
        answer = d.get(f'orderbook {kind}', '/v1/polymarket/orderbook', {'token_id': token, 'ts': ts})
        stamps = [int(r['as_of_ts']) for r in answer['body']]
        out.append({'kind': kind, 'rows_in_last_window': last[token]['rows'], 'levels_returned': len(stamps),
                    'as_of_age_s': None if not stamps else (answer['recv_ms'] - max(stamps)) / 1000,
                    'request_seconds': (answer['recv_ms'] - answer['send_ms']) / 1000})
    save('books.json', out)
    print(json.dumps({'books': out, 'requests_used': d.used()}))


def report() -> None:
    s, rounds = load('sample.json'), load('rounds.json')
    summary = F.summarise(s['markets'], rounds)
    ledger = [json.loads(x) for x in (OUT / 'requests.jsonl').read_text().splitlines()]
    answered = [r for r in ledger if r['state'] == 'answered']
    summary |= {
        'id': 'FRESHNESS-PILOT-2', 'generated_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'sample_drawn_utc': datetime.fromtimestamp(s['drawn_s'], timezone.utc).isoformat(timespec='seconds'),
        'listed_rows_by_topic': s['listed'], 'screened_out': s['screened_out'], 'dropped_after_metadata': s['dropped_after_metadata'],
        'orderbook_probes': load('books.json') if (OUT / 'books.json').exists() else None,
        'requests': {'sent': sum(r['state'] == 'sent' for r in ledger), 'cap': F.CAP,
                     'statuses': sorted({r['status'] for r in answered}), 'bytes': sum(r['bytes'] for r in answered),
                     'quota_remaining_first': answered[0]['quota_remaining'], 'quota_remaining_last': answered[-1]['quota_remaining']},
        'plan_file': 'reports/continuous_2/freshness_plan.yaml', 'data_credit': '(c) Vike (vike.io); aggregates only'}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(summary, indent=1, sort_keys=True) + '\n')
    o = summary['overall']
    print(json.dumps({k: o[k] for k in o}, indent=1))
    print(json.dumps({'integrity': summary['integrity'], 'silent': summary['silent_token_observations'], 'requests': summary['requests']}))


if __name__ == '__main__':
    {'sample': sample, 'round': one_round, 'books': books, 'report': report}[sys.argv[1]]()
