"""Offline: summarises the bounded pagination check of 2026-12-09 from the cached pages and the request log. No request is made.

    .venv/bin/python scripts/listing_check_report.py

Writes reports/vike_replay_readiness/listing_pagination_check.json. Aggregates only: no market row, slug or identifier is written.
"""
from __future__ import annotations

import collections
import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.vike_research import STATE  # noqa: E402

LABEL = 'tech-verify'
OUT = ROOT / 'reports/vike_replay_readiness/listing_pagination_check.json'


def requests() -> list:
    out = []
    for line in (STATE / 'requests.jsonl').read_text().splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get('label', '').startswith(LABEL):
            out.append(e)
    return out


def pages() -> dict:
    """(query, offset or None) -> rows, for the active listing pages the check asked for."""
    wanted = {e['params'].get('query') for e in requests()}
    found = {}
    for path in sorted((STATE / 'cache').glob('markets__*.json.gz')):
        d = json.load(gzip.open(path, 'rt'))
        p = d['params']
        if p.get('active') == 'true' and p.get('query') in wanted and p.get('limit') == '100' and d['utc'] >= '2026-12-09':
            found[(p['query'], int(p['offset']) if 'offset' in p else None)] = d['body']
    return found


def tie_order(rows: list) -> dict:
    groups = collections.defaultdict(list)
    for r in rows:
        groups[r['end_date']].append(r['condition_id'])
    multi = [v for v in groups.values() if len(v) > 1]
    return {'tie_groups': len(multi), 'in_condition_id_order': sum(v == sorted(v) for v in multi)}


def main() -> None:
    log, found = requests(), pages()
    out = {'check': 'listing pagination, bounded technical verification', 'utc_date': '2026-12-09',
           'requests': len(log), 'statuses': dict(collections.Counter(str(e['status']) for e in log)),
           'phase': sorted({e['phase'] for e in log}), 'routes': sorted({e['path'] for e in log}),
           'reads_quotes_or_outcomes': False}
    desc = lambda rows: all(a['end_date'] >= b['end_date'] for a, b in zip(rows, rows[1:]))
    out['order_by_end_date_newest_first_on_every_page'] = all(desc(rows) for rows in found.values())
    queries = collections.defaultdict(dict)
    for (q, off), rows in found.items():
        queries[q][off] = rows
    per = {}
    for q, by in sorted(queries.items()):
        first = by.get(None) or by.get(0)
        entry = {'pages_read': sorted(-1 if o is None else o for o in by), 'rows_by_page': {str(o): len(r) for o, r in sorted(by.items(), key=lambda x: -1 if x[0] is None else x[0])}}
        if first:
            entry['first_page_ties'] = tie_order(first)
        later = [rows for o, rows in by.items() if o]
        if later:
            entry['offset_above_0_ties'] = {k: sum(tie_order(r)[k] for r in later) for k in ('tie_groups', 'in_condition_id_order')}
        if 0 in by and None in by:
            a, b = by[None], by[0]
            entry['offset_0_vs_no_offset'] = {'same_rows_same_order': [r['condition_id'] for r in a] == [r['condition_id'] for r in b],
                                              'same_row_set': {r['condition_id'] for r in a} == {r['condition_id'] for r in b}}
        if 0 in by and 100 in by:
            ids = [r['condition_id'] for r in by[0] + by[100]]
            entry['adjacent_pages_0_and_100'] = {'rows': len(ids), 'unique': len(set(ids)), 'identity_seen_twice': len(ids) - len(set(ids))}
        per[q] = entry
    out['by_query'] = per
    # depth of the culture words' first page: did one page reach the 24-hour and 7-day end dates of a 2026-12-09 snapshot?
    from datetime import datetime, timezone
    lower = int(datetime(2026, 12, 10, tzinfo=timezone.utc).timestamp() * 1000)
    words = {q: rows for (q, off), rows in found.items() if off is None and not q.startswith('highest')}
    out['first_page_only_culture_words'] = {
        'words': len(words), 'full_page_of_100': sum(len(r) == 100 for r in words.values()),
        'full_page_not_reaching_the_24h_end_date': sorted(q for q, r in words.items() if len(r) == 100 and min(x['end_date'] for x in r) >= lower)}
    OUT.write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    print(OUT.read_text())


if __name__ == '__main__':
    main()
