"""Bounded L3 engineering pilot on the already-downloaded Vike free sample.

ENGINEERING DEMONSTRATION ONLY. The decision below is a hardcoded constant (p_hat 0.6, se 0.1, side A, ceiling
0.9), so the recorded loss is not an EM1 financial result; the genuine frozen-model replay is
src/appl/em1_paper/genuine.py. The sample is one post-cutoff 5-minute crypto market,
so it cannot cover EM1 horizons. The purpose is to prove that recorded depth is
parsed, validated and replayed without assuming a price.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import polars as pl

from appl.em1_paper.replay import replay

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports/em1_economic'
PARQUET = ROOT / 'data/v4_em1/vike_book_events.parquet'
METADATA = ROOT / 'data/v4_em1/vike_metadata.json'


def ladders(text):
    rows = json.loads(text)
    return [[float(price), float(size)] for price, size in rows if float(size) > 0]


def main():
    frame = pl.read_parquet(PARQUET).filter(
        (pl.col('event_type') == 'book') & (pl.col('is_snapshot') == 1) & (pl.col('is_synthetic') == 0)
    ).sort('local_ts')
    import hashlib
    digest = hashlib.sha256(PARQUET.read_bytes()).hexdigest()
    meta = json.loads(METADATA.read_text())[0]
    tokens = json.loads(meta['clobTokenIds'])
    outcomes = json.loads(meta['outcomes'])
    prices = [float(value) for value in json.loads(meta['outcomePrices'])]
    end = datetime.fromisoformat(meta['endDate'].replace('Z', '+00:00')).timestamp()
    winning = tokens[prices.index(max(prices))]
    rows = frame.to_dicts()
    if not rows:
        raise SystemExit('no recorded snapshots')
    first = rows[0]
    due = first['ts'] / 1000.
    earliest = due + 300
    chosen = next((row for row in rows if row['token_id'] == tokens[0]
                   and earliest <= row['local_ts'] / 1000. <= earliest + 60), None)
    if chosen is None:
        raise SystemExit('no snapshot in the post-latency window')
    events = [
        {'type': 'market', 'ts': due - 1,
         'market': {'id': meta['conditionId'], 'event_id': meta['conditionId'], 'end': end,
                    'category': 'crypto', 'tokens': tokens, 'outcomes': outcomes}},
        {'type': 'decision', 'ts': due, 'market_id': meta['conditionId'], 'horizon': '1h', 'due': due,
         'decision': {'p_hat': .6, 'se': .1, 'accepted': True, 'reason': 'pilot_admission',
                      'side': 'A', 'token_id': tokens[0], 'ceiling': .9, 'rate': .05}},
        {'type': 'book', 'ts': chosen['local_ts'] / 1000., 'market_id': meta['conditionId'], 'side': 'A',
         'book': {'verified': True, 'protocol': 'RECORDED-DEPTH',
                  'received_at': chosen['local_ts'] / 1000.,
                  'condition_id': meta['conditionId'], 'token_id': tokens[0],
                  'source': {'dataset_id': 'vike free sample book_events (BTC 5m)', 'sha256': digest,
                             'schema': frame.columns, 'provider': 'Vike'},
                  'ts_ms': chosen['ts'], 'local_ts_ms': chosen['local_ts'],
                  'receipt_semantics': 'recorder_receipt_time', 'depth_provenance': 'archive_book_reconstruction',
                  'reconstruction_status': 'derived_by_provider', 'gap_status': 'no_gap_detected',
                  'acceptance_evidence': {'basis': 'recorded book snapshot', 'inference': True},
                  'bids': ladders(chosen['bids']), 'asks': ladders(chosen['asks'])}},
        {'type': 'settlement', 'ts': end + 60, 'market_id': meta['conditionId'], 'winning_token': winning},
    ]
    result = replay(events, arms=('S1-P0-T300',), evidence='L3')
    report = result['reports']['S1-P0-T300']
    payload = {
        'evidence_level': 'engineering demonstration with hardcoded decision constants; NOT an EM1 result',
        'model_invoked': result['model_invoked'],
        'source': 'data/v4_em1/vike_book_events.parquet (already local free sample)',
        'market': {'condition_id': meta['conditionId'], 'question': meta['question'],
                   'outcomes': outcomes, 'winning_token': winning,
                   'end_utc': meta['endDate'], 'restricted_flag': meta.get('restricted')},
        'snapshots_available': len(rows),
        'decision_utc': datetime.fromtimestamp(due, tz=__import__('datetime').timezone.utc).isoformat(),
        'chosen_snapshot_receipt_utc': datetime.fromtimestamp(chosen['local_ts'] / 1000.,
                                                              tz=__import__('datetime').timezone.utc).isoformat(),
        'chosen_best_bid': float(chosen['best_bid']),
        'chosen_best_ask': float(chosen['best_ask']),
        'replay': {'executions': result['executions'], 'settled_positions': report['settled_positions'],
                   'realized_pnl': report['realized_pnl'],
                   'acquisition_cost': report['acquisition_cost'],
                   'capital_utilization': report['capital_utilization']},
        'limitations': [
            'One 5-minute crypto market does not cover EM1 horizons.',
            'The market is post-cutoff and was not used for training, but one market is not a sample.',
            'The restricted flag is not treated as research permission.',
            'This proves the replay path, not an economic advantage.',
        ],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'vike_l3_pilot.json').write_text(json.dumps(payload, indent=2, allow_nan=False) + '\n')
    print(json.dumps(payload, indent=2))


if __name__ == '__main__':
    main()
