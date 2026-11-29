"""Outcome-blind, local reproducibility metadata for EM1 diagnostics."""
from __future__ import annotations

import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import platform
import subprocess
import sys

from appl.em1_paper.readiness import check_readiness, verify_frozen_model
from appl.ingestion.storage import DownloadLedger

# Explicit protocol inputs only. This list never includes .env, credentials,
# raw market payloads or any protected outcome file.
PROTOCOL_FILES=(
    'experiments/manifests/frozen_v3_candidates.json',
    'config/preregistration_v2.yaml',
    'reports/em1_operational/preregistration.yaml',
    'reports/em1_operational/access_policy_audit.json',
    'reports/em1_operational/reference_price_audit.json',
    'reports/em1_operational/independence_audit.json',
    'reports/em1_operational/statistical_design.json',
)


def _sha256(path):
    digest=hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024),b''):
            digest.update(chunk)
    return digest.hexdigest()


def build_snapshot(root):
    """Return hashes and local state only; this does not read market outcomes."""
    root=Path(root).resolve()
    def git(*args):
        try:
            result=subprocess.run(['git',*args],cwd=root,capture_output=True,text=True,timeout=10,check=False)
            return result.stdout.strip() if result.returncode==0 else None
        except (OSError,subprocess.SubprocessError):
            return None
    files={}
    for rel in PROTOCOL_FILES:
        path=root/rel
        files[rel]=_sha256(path) if path.is_file() else None
    source_root=root/'src/appl'
    code={str(path.relative_to(root)):_sha256(path) for path in sorted(source_root.rglob('*.py'))} if source_root.is_dir() else {}
    packages={}
    for package in ('numpy','scipy','polars','httpx','PyYAML','websockets'):
        try: packages[package]=version(package)
        except PackageNotFoundError: packages[package]='unavailable'
    ledger_path=root/'data/download_ledger.json'
    ledger_bytes=DownloadLedger(ledger_path).total() if ledger_path.is_file() else None
    status=git('status','--porcelain')
    readiness=check_readiness(root)
    return {'scope':'diagnostic reproducibility metadata; no outcomes or raw market payloads',
            'git':{'head':git('rev-parse','HEAD'),'origin_master_tracking_ref':git('rev-parse','refs/remotes/origin/master'),
                   'working_tree_dirty':None if status is None else bool(status),
                   'remote_note':'tracking reference is local; it is not a live remote query'},
            'runtime':{'python':sys.version.split()[0],'platform':platform.system(),'machine':platform.machine(),'packages':packages},
            'protocol_file_sha256':files,'runtime_source_sha256':code,
            'frozen_model':verify_frozen_model(root),
            'download_ledger_bytes':ledger_bytes,'confirmatory_ready':readiness['ready'],
            'confirmatory_blockers':readiness['blockers']}
