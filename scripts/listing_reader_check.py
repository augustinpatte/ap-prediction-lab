"""Bounded live check of the listing reader (amendment REPLAY-1-A17): at most 60 requests, markets route only, no quote, no outcome.

    .venv/bin/python scripts/listing_reader_check.py

Reads, for the words the first-page check found truncated, the rows that end on the 24-hour and 7-day dates of a snapshot of 2026-12-09,
and records per word: complete or not, requests, pages, rows. For `box office` the rows are also compared with the union of the
pages cached by the earlier check (their edge group is the only one that page 0 cannot be trusted on, and it is outside the zones).
Second pass: for each word whose first page is full, the zone is the end date at the very edge of that first page (the group a page edge
cuts), and one more page, placed so that the same group is in its interior, must show exactly the same members.
Writes reports/vike_replay_readiness/listing_reader_live_check.json. Aggregates only.
"""
from __future__ import annotations

import gzip
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
os.chdir(ROOT)

from appl.vike_research import STATE, listing  # noqa: E402
from appl.vike_research.client import Vike, day_ms  # noqa: E402

DAY, WORDS, CAP = date(2026, 12, 9), ('box office', 'song', 'tweets', 'album', 'grammy', 'nominated', 'golden globe'), 60
EDGE_WORDS = ('box office', 'song', 'tweets', 'album', 'grammy')
OUT = ROOT / 'reports/vike_replay_readiness/listing_reader_live_check.json'


def cached_truth(word: str, zones: list) -> set:
    found: set = set()
    for path in (STATE / 'cache').glob('markets__*.json.gz'):
        d = json.load(gzip.open(path, 'rt'))
        p = d['params']
        if p.get('query') == word and p.get('active') == 'true' and d['utc'] >= '2026-12-09':
            found |= {r['condition_id'] for r in d['body'] if any(lo <= r['end_date'] < hi for lo, hi in zones)}
    return found


def edge_confirmation(vike, budget, word: str) -> dict:
    """The group at the edge of the first page: read by the reader, then compared with a page that shows it in its interior."""
    first = vike.get(f'tech-verify edge first page {word}', listing.PATH, {'query': word, 'active': 'true', 'limit': 100}, fresh=False)
    edge = first[-1]['end_date']
    zone = [(edge, edge + 1)]
    reader = listing.Reader(vike, f'tech-verify edge {word}', word, {'active': 'true'}, budget=budget, max_requests=12)
    seen = reader.collect(zone)
    ids = {r['condition_id'] for r in seen.rows}
    out = {'edge_group_rows': len(ids), 'complete': seen.complete, 'requests': reader.requests, 'faults': seen.faults,
           'first_page_alone_showed': sum(r['end_date'] == edge for r in first), 'large_group': len(ids) > 98}
    try:        # size from the positions of the end dates alone, which do not depend on any tie order
        out['size_from_end_date_positions'] = reader.locate(edge) - reader.locate(edge + 1)
        out['size_matches_positions'] = out['size_from_end_date_positions'] == len(ids)
    except listing._Fault as fault:
        out['size_from_end_date_positions'] = str(fault)
    if len(ids) <= 98:         # a page that shows the group between other rows, or that ends the listing, must give the same members
        start = min(i for i, e in reader.ends.items() if e == edge)
        independent_offset = max(0, start - 40)
        other = reader.fetch(independent_offset)
        lows = [i for i, r in enumerate(other) if r['end_date'] == edge]
        interior = bool(lows) and (min(lows) > 0 or independent_offset == 0) and (max(lows) < len(other) - 1 or len(other) < reader.limit)
        out |= {'independent_page_shows_the_group_whole': interior,
                'independent_page_same_members': interior and {r['condition_id'] for r in other if r['end_date'] == edge} == ids}
    return out


def main() -> None:
    zones = [(day_ms(d), day_ms(d + timedelta(days=1))) for d in (DAY + timedelta(days=7), DAY + timedelta(days=1))]
    vike, budget, out = Vike('campaign'), listing.Budget(CAP), {}
    before = json.loads(OUT.read_text()) if OUT.exists() else {}
    for word in () if before.get('by_word') else WORDS:            # the first pass is not repeated when its record exists
        seen = listing.read(vike, f'tech-verify reader {word}', word, zones, budget=budget, max_requests=12, params={'active': 'true'})
        ids = {r['condition_id'] for r in seen.rows}
        out[word] = seen.summary() | {'rows_in_zones': len(ids), 'rows_per_zone': [sum(lo <= r['end_date'] < hi for r in seen.rows) for lo, hi in zones]}
        if word == 'box office':
            truth = cached_truth(word, zones)
            out[word]['equals_union_of_cached_pages'] = ids == truth
            out[word]['cached_union_rows_in_zones'] = len(truth)
    edges = before.get('edge_group_confirmation', {})
    for word in sys.argv[1:] or EDGE_WORDS:                        # words named on the command line are read again, the others kept
        try:
            edges[word] = edge_confirmation(vike, budget, word)
        except listing._Fault as fault:
            edges[word] = {'fault': str(fault)}
    if before.get('by_word'):
        out, budget.spent = before['by_word'], budget.spent + before['requests']
    OUT.write_text(json.dumps({'check': 'listing reader, bounded live check', 'snapshot_day': str(DAY), 'zones_utc_dates': [str(DAY + timedelta(days=7)), str(DAY + timedelta(days=1))],
                               'budget': CAP, 'requests': budget.spent, 'by_word': out, 'edge_group_confirmation': edges}, indent=1, sort_keys=True) + '\n')
    print(OUT.read_text())


if __name__ == '__main__':
    main()
