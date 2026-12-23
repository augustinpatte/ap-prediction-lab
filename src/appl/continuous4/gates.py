"""What must hold before anything is decided: the registration, the binding of code and frozen artifacts, the environment."""
from __future__ import annotations

import hashlib
import json
import os

import yaml

from ..vike_research import binding as campaign_binding
from . import BINDING, REGISTRATION, ROOT

OWN_FILES = tuple(f'src/appl/continuous4/{n}.py' for n in
                  ('__init__', 'artifacts', 'campaign', 'history', 'decide', 'accounts', 'gates', 'runner', 'status', 'evaluate'))
BOUND_FILES = tuple(dict.fromkeys(
    ('config/preregistration_continuous_4.yaml', 'experiments/manifests/continuous4_frozen.json',
     'experiments/manifests/continuous4_ct_e.txt', 'scripts/continuous4.py', 'src/appl/horizon/__init__.py', 'src/appl/horizon/model.py',
     'src/appl/horizon/data.py') + OWN_FILES + campaign_binding.BOUND_FILES))


class Blocked(RuntimeError):
    pass


def registration() -> dict:
    return yaml.safe_load(REGISTRATION.read_text())


def current() -> dict:
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() if (ROOT / name).exists() else None for name in BOUND_FILES}


def fingerprint(files: dict | None = None) -> str:
    return hashlib.sha256(json.dumps(files or current(), sort_keys=True).encode()).hexdigest()


def write_binding(date: str, superseded: list | None = None) -> dict:
    """Used only with a dated amendment of the registration, never by the daily run."""
    files = current()
    missing = [n for n, sha in files.items() if sha is None]
    if missing:
        raise Blocked(f'cannot bind missing files: {missing}')
    out = {'registration': 'CONTINUOUS-4', 'bound_utc': date, 'superseded': superseded or [], 'files': files}
    BINDING.write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    return out


def check_binding() -> str:
    if not BINDING.exists():
        raise Blocked('config/continuous4_binding.json is missing')
    pinned, now = json.loads(BINDING.read_text())['files'], current()
    changed = sorted(n for n in set(pinned) | set(now) if pinned.get(n) != now.get(n) or now.get(n) is None)
    if changed:
        raise Blocked('differs from the CONTINUOUS-4 binding: ' + ', '.join(changed))
    return fingerprint(now)


def load_secrets(campaign_root) -> None:
    """The two values the campaign keeps in its .env (read-only endpoint and free data key), for this process only. Never
    printed, copied or written."""
    path = campaign_root / '.env'
    for line in path.read_text().splitlines() if path.exists() else []:
        name, sep, value = line.partition('=')
        name = name.strip()
        if sep and name in ('POLYGON_RPC_URL', 'VIKE_API_KEY') and not os.environ.get(name):
            os.environ[name] = value.strip().strip('"').strip("'")
