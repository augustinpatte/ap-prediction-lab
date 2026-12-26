"""CONTINUOUS-5: the historical file pilot. Read-only public data, no outcome, no order, no purchase.

    python scripts/files_pilot.py <command>

  manifest                        fetch the public file index (no allowance used)
  plan DATE                       sizes of the registered files of a date, no request
  fetch DATE STREAM CATEGORY      one link request, then the registered byte ranges of that file
  analyze DATE                    offline: extract, replay, judge (twice, in two processes, to prove the result repeats)
  cross-route                     amendment A2: date A's rows from the file against the REST route (REST answers kept)
  report                          write reports/continuous_5/ from the local result files (offline)
  status                          what is on disk and what has been requested
"""
from __future__ import annotations

import hashlib
import json
import os
import resource
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / 'src'))

import appl  # noqa: E402

if not Path(appl.__file__).resolve().is_relative_to(HERE / 'src'):     # the venv also points at the campaign folder
    raise SystemExit(f'wrong code would run: {appl.__file__}')


def secrets() -> None:
    """Only the free data key, from the campaign's .env, for this process. Never printed, copied or written."""
    from appl.files_pilot import MAIN
    for line in (MAIN / '.env').read_text().splitlines():
        name, sep, value = line.partition('=')
        if sep and name.strip() == 'VIKE_API_KEY' and not os.environ.get('VIKE_API_KEY'):
            os.environ['VIKE_API_KEY'] = value.strip().strip('"').strip("'")


def analysis(date: str) -> dict:
    from appl.files_pilot import analyze
    started = time.monotonic()
    out = analyze.run(date)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak = peak if sys.platform == 'darwin' else peak * 1024
    body = json.dumps(out, sort_keys=True)
    return {'result': out, 'sha256': hashlib.sha256(body.encode()).hexdigest(), 'seconds': round(time.monotonic() - started, 1),
            'peak_memory_bytes': peak}


def main(argv: list) -> int:
    os.chdir(HERE)
    from appl.files_pilot import STATE, acquire, analyze
    command = argv[0] if argv else 'help'
    if command == 'manifest':
        secrets()
        from appl.ingestion.http import ReadOnlyClient
        from appl.ingestion.vike import BASE
        client = ReadOnlyClient(requests_per_second=1, max_retries=1, max_download_bytes=20_000_000,
                                max_response_bytes=20_000_000)
        doc = client.get_json(f'{BASE}/archive/manifest.json')
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / 'manifest.json').write_text(json.dumps(doc))
        print(json.dumps({'generated_at': doc['generated_at'], 'bytes': client.bytes_downloaded}))
    elif command == 'plan':
        date, doc, reg = argv[1], acquire.manifest(), acquire.registration()
        which = 'A' if date == reg['dates']['A'] else 'B'
        for stream in (s.split()[0] for s in reg['requests'][which]):
            for category in reg['requests']['categories']:
                e = acquire.manifest_entry(doc, date, stream, category)
                print(f'{stream:12s} {category:12s} file {e["bytes"] / 1e6:9.1f} MB  {e["rows"]:>12,} rows  '
                      f'downloads at most {min(e["bytes"], reg["budgets"]["per_file_download_bytes"]) / 1e6:.0f} MB')
        print(json.dumps(acquire.budget().permit(0)))
    elif command == 'fetch':
        secrets()
        record = acquire.fetch(argv[1], argv[2], argv[3])
        show = {k: record[k] for k in ('file_bytes', 'file_rows', 'row_groups', 'planned_bytes', 'transferred_bytes', 'seconds')}
        print(json.dumps(show | {'row_groups_read': len(record['row_groups_read']), 'markets_available': record['markets_available'],
                                 'markets_taken': len(record['markets_taken'])}))
    elif command == 'analyze-once':
        print(json.dumps(analysis(argv[1])))
    elif command == 'analyze':
        date = argv[1]
        runs = []
        for _ in range(2):                                      # two separate processes: same bytes in, same numbers out
            got = subprocess.run([sys.executable, '-B', __file__, 'analyze-once', date], capture_output=True, text=True, cwd=HERE)
            if got.returncode:
                print(got.stderr, file=sys.stderr)
                return 1
            runs.append(json.loads(got.stdout.splitlines()[-1]))
        limit = acquire.registration()['technical_criteria']['T11_reproducible']['peak_memory_bytes_max']
        t11 = {'second_offline_run_identical': runs[0]['sha256'] == runs[1]['sha256'], 'result_sha256': runs[0]['sha256'],
               'peak_memory_bytes': max(r['peak_memory_bytes'] for r in runs), 'seconds': [r['seconds'] for r in runs]}
        t11['pass'] = t11['second_offline_run_identical'] and t11['peak_memory_bytes'] <= limit
        result = runs[0]['result']
        result['criteria']['T11_reproducible'] = t11
        result['verdicts'] = analyze.verdicts(result['criteria'], t11['pass'])
        from appl.files_pilot import remote
        remote.save_json(STATE / 'results' / f'{date}.json', result)
        print(json.dumps({'criteria': result['criteria'], 'verdicts': result['verdicts']}, indent=1))
    elif command == 'cross-route':
        secrets()
        from appl.files_pilot import crossroute
        print(json.dumps(crossroute.run(), indent=1))
    elif command == 'report':
        from appl.files_pilot import report
        report.write()
        print('written: reports/continuous_5/README.md and results.json')
    elif command == 'status':
        for record in sorted(STATE.glob('files/*/record.json')):
            r = json.loads(record.read_text())
            print(f'{record.parent.name}: {r["transferred_bytes"] / 1e6:.1f} MB transferred of a {r["file_bytes"] / 1e6:.1f} MB file')
        print(acquire.LOG.read_text() if acquire.LOG.exists() else '(no file requested)')
        print('refusal on record: ' + acquire.LATCH.read_text() if acquire.LATCH.exists() else 'no refusal on record')
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
