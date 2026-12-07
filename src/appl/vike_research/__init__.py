"""Vike expanded research (owner brief 2026-12-07): weather forecasts, culture recalibration and order-book features.

Registration: reports/vike_expanded_research/sampling_registration.yaml. Read-only, simulated, no order of any kind.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STATE = ROOT / 'data' / 'vike_expanded'          # local only: provider rows are never committed
REPORTS = ROOT / 'reports' / 'vike_expanded_research'
