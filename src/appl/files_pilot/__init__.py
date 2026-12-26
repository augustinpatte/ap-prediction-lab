"""CONTINUOUS-5: historical order-book feasibility pilot on Vike daily files. Read-only, offline after download, no outcome.

Registration: config/preregistration_continuous_5.yaml. The campaign folders (MAIN, CONTINUOUS) are read, never written.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MAIN = ROOT.parent / 'ap-prediction-lab'                       # the VIKE-REPLAY-1 campaign folder
CONTINUOUS = ROOT.parent / 'ap-prediction-lab-continuous'      # the CONTINUOUS-4 folder
STATE = ROOT / 'data/files_pilot'                              # everything this pilot writes (git-ignored)
REGISTRATION = ROOT / 'config/preregistration_continuous_5.yaml'
REPORTS = ROOT / 'reports/continuous_5'
