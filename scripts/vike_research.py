"""Command line of the Vike expanded research (reports/vike_expanded_research/). Foreground, started by hand, read-only.

    .venv/bin/python scripts/vike_research.py <step>      steps are listed in reports/vike_expanded_research/operational_commands.md
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from appl.vike_research.cli import main  # noqa: E402

if __name__ == '__main__':
    os.chdir(Path(__file__).resolve().parents[1])          # .env (RPC endpoint, Vike key) is read from the project folder
    raise SystemExit(main(sys.argv[1:]))
