"""Independent proof that the campaign was not touched: hashes of its files before, compared after. Reads only.

Three kinds of file. FROZEN ones (journals, universes, cached pages, code, configuration, registrations, the schedule file) must be
byte for byte the same. APPEND-ONLY logs may have grown, with the old content as their beginning. COUNTERS the campaign rewrites
on each run are listed when they changed.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

PLIST = Path.home() / 'Library/LaunchAgents/com.ap.predictionlab.replay.plist'
FOLDERS = ('data/vike_expanded', 'data/protected', 'data/multi_strategy', 'data/prospective', 'experiments', 'config', 'src',
           'scripts', 'reports/vike_replay_readiness', 'reports/vike_expanded_research', 'reports/vike_replay_results')
SINGLE = ('data/download_ledger.json', 'data/resource_profile.json', 'CLAUDE.md', '.env')
APPEND_ONLY = ('requests.jsonl', 'windows.jsonl', 'proofs.jsonl', 'registry.jsonl', 'sealed_outcomes.jsonl', 'rpc_usage.jsonl')
COUNTERS = ('quota_state.json', 'download_ledger.json', 'download_ledger.json.lock', 'status.md', 'lock', 'state.json')


def files(root: Path) -> list[Path]:
    out = [p for f in FOLDERS for p in (root / f).rglob('*') if p.is_file() and '__pycache__' not in p.parts]
    out += [root / f for f in SINGLE if (root / f).is_file()]
    if PLIST.is_file():
        out.append(PLIST)
    return sorted(set(out))


def snapshot(root: Path) -> dict:
    got = {}
    for path in files(root):
        raw = path.read_bytes()
        got[str(path)] = [len(raw), hashlib.sha256(raw).hexdigest()]
    git = lambda *a: subprocess.run(['git', '--no-optional-locks', '-C', str(root), *a], capture_output=True, text=True).stdout.strip()
    return {'utc': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'files': got, 'head': git('rev-parse', 'HEAD'),
            'branch': git('branch', '--show-current')}


def compare(before: dict, root: Path) -> dict:
    after = snapshot(root)
    changed, grown, counters, removed = [], [], [], []
    for name, (size, sha) in before['files'].items():
        now = after['files'].get(name)
        if now is None:
            (counters if Path(name).name in COUNTERS else removed).append(name)
        elif now[1] != sha:
            path = Path(name)
            if path.name in APPEND_ONLY and hashlib.sha256(path.read_bytes()[:size]).hexdigest() == sha:
                grown.append(name)
            elif path.name in COUNTERS:
                counters.append(name)
            else:
                changed.append(name)
    return {'compared': len(before['files']), 'before_utc': before['utc'], 'after_utc': after['utc'],
            'frozen_files_changed': changed, 'files_removed': removed, 'append_only_grown': grown, 'counters_rewritten': counters,
            'new_files': sorted(set(after['files']) - set(before['files'])),
            'same_commit_and_branch': (before['head'], before['branch']) == (after['head'], after['branch']),
            'intact': not changed and not removed and (before['head'], before['branch']) == (after['head'], after['branch'])}


def save(root: Path, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot(root), indent=1, sort_keys=True) + '\n')
