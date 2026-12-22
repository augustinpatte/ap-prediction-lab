"""CONTINUOUS-1 command line (src/appl/continuous/cli.py). Foreground only. Disabled until every gate is open.

    PYTHONPATH=src python scripts/continuous_scanner.py status | demo | report <journal> | run
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from appl.continuous.cli import main  # noqa: E402

if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
