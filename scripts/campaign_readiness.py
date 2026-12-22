"""Read-only readiness check of the daily VIKE-REPLAY-1 campaign. It writes nothing in the campaign folder and makes no request.

    python scripts/campaign_readiness.py --campaign ../ap-prediction-lab
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import os
import plistlib
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports/continuous_1'
LABEL = 'com.ap.predictionlab.replay'

# Runs with the campaign's own code; bytecode writing is off so that nothing appears in its folder.
INSIDE = r'''
import json, sys
from appl.vike_research import binding, preflight, store, sample, replay
out = {}
try:
    out['fingerprint'] = binding.check()
    out['binding_ok'] = True
except binding.Incompatible as exc:
    out['binding_ok'], out['binding_error'] = False, str(exc)
out['bound_files'] = len(binding.BOUND_FILES)
try:
    record = preflight.require(out.get('fingerprint', ''))
    out['preflight_passes_under_binding'] = True
    out['preflight_books'] = record['books']
except preflight.Blocked as exc:
    out['preflight_passes_under_binding'], out['preflight_error'] = False, str(exc)
directory = replay.DIRECTORY if hasattr(replay, 'DIRECTORY') else replay.snapshot_path(0).parent
try:
    records = store.journals(directory)
    binding.check_journals(records)
    out['journals'] = len(records)
    out['journal_chain_and_universe_hashes_ok'] = True
    out['record_fields'] = sorted(records[-1])
except Exception as exc:
    out['journal_chain_and_universe_hashes_ok'], out['journal_error'] = False, f'{type(exc).__name__}: {exc}'
snapshots = {}
for path in sorted(directory.glob('universe_*.json')):
    s = json.loads(path.read_text())
    snapshots[path.stem.split('_')[1]] = {'rows': len(s.get('rows', [])), 'bracket_grammar': s.get('bracket_grammar'),
                                          'excluded': s.get('excluded', {})}
out['universe_snapshots'] = snapshots
listing = sorted((directory.parent / 'diagnostics').glob('*'))
out['diagnostic_files'] = [p.name for p in listing]
print(json.dumps(out))
'''


def campaign_checks(campaign: Path) -> dict:
    env = os.environ | {'PYTHONPATH': str(campaign / 'src'), 'PYTHONDONTWRITEBYTECODE': '1'}
    got = subprocess.run([sys.executable, '-c', INSIDE], cwd=campaign, env=env, capture_output=True, text=True, check=True)
    return json.loads(got.stdout.splitlines()[-1])


def agent_checks(campaign: Path) -> dict:
    path = Path.home() / f'Library/LaunchAgents/{LABEL}.plist'
    if not path.exists():
        return {'plist_present': False}
    plist = plistlib.loads(path.read_bytes())
    shown = subprocess.run(['launchctl', 'print', f'gui/{os.getuid()}/{LABEL}'], capture_output=True, text=True)
    fields = dict(line.strip().split(' = ', 1) for line in shown.stdout.splitlines() if ' = ' in line)
    logs = Path(plist.get('StandardOutPath', ''))
    return {'plist_present': True, 'loaded': shown.returncode == 0, 'state': fields.get('state'), 'runs_since_load': fields.get('runs'),
            'arguments': plist.get('ProgramArguments'), 'schedule': plist.get('StartCalendarInterval'),
            'keep_alive': plist.get('KeepAlive', False), 'working_directory_is_the_campaign':
                Path(plist.get('WorkingDirectory', '')).resolve() == campaign.resolve(),
            'log_last_written': datetime.fromtimestamp(logs.stat().st_mtime).isoformat(timespec='seconds') if logs.is_file() else None}


def quota(campaign: Path) -> dict:
    """The last quota headers on record, without the rest of the request log."""
    last, by_day = {}, collections.Counter()
    with (campaign / 'data/vike_expanded/requests.jsonl').open() as f:
        for line in f:
            r = json.loads(line)
            stamp = str(r.get('utc') or r.get('at_utc') or r.get('time_utc') or '')
            by_day[stamp[:10]] += 1
            last = r
    return {'requests_by_utc_day_last_7': dict(sorted(by_day.items())[-7:]), 'last_status': last.get('status'),
            'last_quota_headers': last.get('quota'), 'last_utc': last.get('utc')}


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument('--campaign', type=Path, default=ROOT.parent / 'ap-prediction-lab')
    a = args.parse_args()
    campaign = a.campaign.resolve()
    git = lambda *x: subprocess.run(['git', '-C', str(campaign), *x], capture_output=True, text=True, check=True).stdout.strip()
    out = {'generated_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
           'branch': git('rev-parse', '--abbrev-ref', 'HEAD'), 'commit': git('rev-parse', 'HEAD'),
           'uncommitted': git('status', '--short').splitlines(), **campaign_checks(campaign), 'launch_agent': agent_checks(campaign),
           'requests': quota(campaign), 'disk_free_gb': round(shutil.disk_usage(campaign).free / 1e9, 1)}
    errors = Path.home() / 'Library/Logs/AP-Prediction-Lab/errors.log'
    out['error_log_bytes'] = errors.stat().st_size if errors.exists() else None
    out['ready'] = all((out['binding_ok'], out['preflight_passes_under_binding'], out['journal_chain_and_universe_hashes_ok'],
                        out['launch_agent'].get('loaded')))
    OUT.mkdir(parents=True, exist_ok=True)
    text = json.dumps(out, indent=1, sort_keys=True).replace(str(Path.home()), '~')     # no home path in a committed file
    (OUT / 'campaign_readiness.json').write_text(text + '\n')
    print(text if len(text) < 4000 else json.dumps({'ready': out['ready']}))
    for name, s in out['universe_snapshots'].items():
        print(name, s['rows'], s['bracket_grammar'], 'metadata_allocation_spent', s['excluded'].get('metadata_allocation_spent', 0))


if __name__ == '__main__':
    main()
