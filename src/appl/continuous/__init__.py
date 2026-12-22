"""CONTINUOUS-1: a research-only continuous scanner. Independent of VIKE-REPLAY-1: own configuration, data folder, journals,
accounts, registration and logs. Paper only: no order, wallet or deposit exists anywhere.

It is DISABLED. No request can be made until every gate in gates.py is open.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / 'config/continuous_scanner.yaml'
REGISTRATION = ROOT / 'config/preregistration_continuous_1.yaml'
STATE = ROOT / 'data/continuous'
