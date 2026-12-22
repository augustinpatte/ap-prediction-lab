"""CONTINUOUS-3 research steps, offline. Run from the research folder:

    PYTHONPATH=src ../ap-prediction-lab/.venv/bin/python scripts/continuous3.py <audit|walkforward|evaluate|economics|apply|report>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.config import Config  # noqa: E402


def main() -> None:
    step = sys.argv[1]
    cfg = Config()
    assert Path(cfg.path()).resolve() == ROOT, 'run against the research folder only, never the campaign folder'
    import importlib
    module = {'audit': 'audit', 'walkforward': 'walkforward', 'evaluate': 'evaluate', 'economics': 'economics',
              'apply': 'applicability', 'report': 'report'}[step]
    out = importlib.import_module(f'appl.horizon.{module}').run(cfg)
    print(json.dumps(out, indent=1, default=str)[:6000])


if __name__ == '__main__':
    main()
