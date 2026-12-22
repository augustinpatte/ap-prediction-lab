"""CONTINUOUS-3: continuous-horizon probability models (offline research). No network, no order, no campaign or protected data.

Registration: config/preregistration_continuous_3.yaml. Every number is DEVELOPMENTAL: the data were read by earlier studies.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'reports/continuous_3'
STATE = ROOT / 'data/horizon'                       # gitignored: per-market rows
