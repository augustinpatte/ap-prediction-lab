"""The second LaunchAgent: its own label, its own logs, 14:00 local, after the campaign's 13:00. No KeepAlive, no retry loop."""
from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path

from . import CAMPAIGN_ROOT, ROOT

LABEL = 'com.ap.predictionlab.continuous4'
CAMPAIGN_LABEL = 'com.ap.predictionlab.replay'
HOUR, MINUTE = 14, 0
PLIST = Path.home() / f'Library/LaunchAgents/{LABEL}.plist'
LOGS = Path.home() / 'Library/Logs/AP-Prediction-Lab-Continuous4'


def definition(root: Path = ROOT, python: Path = CAMPAIGN_ROOT / '.venv/bin/python') -> dict:
    return {'Label': LABEL,
            'ProgramArguments': ['/usr/bin/caffeinate', '-is', str(python), 'scripts/continuous4.py', 'run'],
            'WorkingDirectory': str(root),
            'EnvironmentVariables': {'PYTHONDONTWRITEBYTECODE': '1'},
            'StartCalendarInterval': {'Hour': HOUR, 'Minute': MINUTE},
            'StandardOutPath': str(LOGS / 'run.log'),
            'StandardErrorPath': str(LOGS / 'errors.log')}


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(['/bin/launchctl', *args], capture_output=True, text=True)


def _domain() -> str:
    return f'gui/{os.getuid()}'


def loaded() -> bool:
    return _launchctl('print', f'{_domain()}/{LABEL}').returncode == 0


def install() -> str:
    LOGS.mkdir(parents=True, exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(definition(), sort_keys=False))
    if loaded():
        _launchctl('bootout', f'{_domain()}/{LABEL}')
    _launchctl('enable', f'{_domain()}/{LABEL}')
    got = _launchctl('bootstrap', _domain(), str(PLIST))
    if got.returncode or not loaded():
        raise RuntimeError(f'launchctl could not load the job: {got.stderr.strip()}')
    return str(PLIST)


def pause() -> None:
    """Stays paused across logins and restarts until resume."""
    _launchctl('disable', f'{_domain()}/{LABEL}')
    _launchctl('bootout', f'{_domain()}/{LABEL}')


def resume() -> None:
    install()


def run_now() -> None:
    got = _launchctl('kickstart', f'{_domain()}/{LABEL}')
    if got.returncode:
        raise RuntimeError(got.stderr.strip() or 'the job is not loaded')


def uninstall() -> None:
    _launchctl('bootout', f'{_domain()}/{LABEL}')
    PLIST.unlink(missing_ok=True)


def state() -> dict:
    out = {'label': LABEL, 'installed': PLIST.exists(), 'loaded': loaded(), 'time_local': f'{HOUR:02d}:{MINUTE:02d}',
           'logs': str(LOGS)}
    got = _launchctl('print', f'{_domain()}/{LABEL}')
    for line in got.stdout.splitlines():
        line = line.strip()
        if line.startswith(('state =', 'runs =', 'last exit code =')):
            key, _, value = line.partition('=')
            out[key.strip()] = value.strip()
    campaign = _launchctl('print', f'{_domain()}/{CAMPAIGN_LABEL}')
    out['campaign_job_loaded'] = campaign.returncode == 0
    return out
