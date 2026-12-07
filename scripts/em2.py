"""EM2-MF driver. Local files only: no network, no order, no wallet. Run from the repository root.

  .venv/bin/python scripts/em2.py <stage> [<stage> ...]
  stages: features rejections walkforward evaluate l2 freeze replay settle probes reports dashboard
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from appl.em2 import cli  # noqa: E402

if __name__ == '__main__':
    cli.main(sys.argv[1:])
