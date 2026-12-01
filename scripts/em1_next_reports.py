"""Generate the em1_next machine-readable evidence summaries from local files."""
from __future__ import annotations

import json
from pathlib import Path

from appl.em1_paper.settlement_planning import scan_plan

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports/em1_next'
HORIZONS = {'1h': 3600, '6h': 21600, '24h': 86400, '7d': 604800, '30d': 2592000}


def settlement():
    payload = {
        'scanner': {'blocks_per_window': 10, 'windows_per_poll': 4,
                    'assumed_polygon_block_seconds': 2.1},
        'plans_for_ten_open_conditions': {name: scan_plan(horizon_seconds=seconds, open_conditions=10)
                                          for name, seconds in HORIZONS.items()},
        'conclusion': ('Lifetime scanning from admission does not scale for long horizons. '
                       'A targeted scan near the scheduled end reduces blocks by the horizon-to-lead ratio.'),
        'required_engineering': [
            'Start each condition scan near the scheduled end, not at admission.',
            'Use verified Gamma/UMA resolution status to narrow the window where permitted.',
            'Keep the ordinary binary CTF verifier and leave unsupported structures pending.',
            'Measure real RPC throughput and backlog before a long observation period.',
        ],
    }
    (OUT / 'settlement_scalability.json').write_text(json.dumps(payload, indent=2) + '\n')


def archive():
    manifest = json.loads((ROOT / 'data/v4_em1/vike_manifest.json').read_text())
    prior = json.loads((ROOT / 'reports/em1_operational/archive_review.json').read_text())
    dates = manifest['dates']
    latest = dates[0]
    payload = {
        'reviewed_on': '2026-11-29',
        'prior_review': prior,
        'vike': {
            'license': manifest['license'],
            'coverage_note': manifest['note'],
            'partitioning': manifest['partitioning'],
            'auth': manifest['auth'],
            'free_sample': manifest['free_sample'],
            'latest_partition': {'date': latest['date'], 'streams': latest['streams']},
            'full_book_events_day_bytes': latest['streams']['book_events']['bytes'],
            'free_sample_local_bytes': (ROOT / 'data/v4_em1/vike_book_events.parquet').stat().st_size,
            'free_sample_conditions': 1,
            'assessment': ('Promising L3 recorded-depth archive. Full-day book events exceed the 10 GB '
                           'active-storage profile; a single family/day partition is small enough for a pilot. '
                           'Requires an owner-requested API key and explicit research-profile activation.'),
        },
        'pmxt': {'status': 'metadata incomplete; prior direct page timed out; no download'},
        'huggingface': {'status': 'prior review found pre-cutoff or pre-freeze archives; no new download'},
        'bigquery': {'status': 'not evaluated in this campaign; public Polygon datasets do not by themselves '
                               'provide Polymarket order-book depth or outcome semantics'},
        'decision': ('Do not download a full archive. The next bounded action is a Vike family/day pilot after '
                     'the owner obtains a key and activates the research profile.'),
    }
    (OUT / 'archive_assessment.json').write_text(json.dumps(payload, indent=2) + '\n')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    settlement()
    archive()
    print('wrote settlement_scalability.json and archive_assessment.json')


if __name__ == '__main__':
    main()
