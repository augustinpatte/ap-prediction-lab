#!/usr/bin/env bash
# Creates a private Python environment in .venv and installs the project. Run from the project folder.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11 or newer is required")'
"$PY" -m venv .venv
./.venv/bin/python -m pip install --quiet --upgrade pip
./.venv/bin/python -m pip install --quiet -c requirements-lock.txt -e '.[dev]'
./.venv/bin/python -m appl doctor
