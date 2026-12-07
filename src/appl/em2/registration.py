"""The EM2-MF registration is read from one file; its body hash is recorded in experiments/manifests/em2_registration.json.
A stage refuses to run if the registered body changed. Amendments are appended to the `amendments` list and re-recorded with
their own hash; the original hash is kept."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import yaml

from .common import ROOT

FILE = 'config/preregistration_em2.yaml'
RECORD = 'experiments/manifests/em2_registration.json'


def load(root=ROOT) -> dict:
    return yaml.safe_load((root / FILE).read_text())


def body_hash(doc: dict) -> str:
    body = {k: v for k, v in doc.items() if k != 'amendments'}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def record(root=ROOT) -> dict:
    doc = load(root)
    path = root / RECORD
    old = json.loads(path.read_text()) if path.exists() else None
    if old is not None:
        if old['body_sha256'] != body_hash(doc):
            raise SystemExit('the registered body changed; append an amendment instead of editing it')
        return old
    out = {'id': doc['id'], 'body_sha256': body_hash(doc), 'recorded_utc': datetime.now(timezone.utc).isoformat()}
    path.write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    return out


def verify(root=ROOT) -> dict:
    doc = load(root)
    path = root / RECORD
    if not path.exists():
        raise SystemExit('EM2-MF has no registration record')
    if json.loads(path.read_text())['body_sha256'] != body_hash(doc):
        raise SystemExit('config/preregistration_em2.yaml body differs from the recorded hash')
    return doc
