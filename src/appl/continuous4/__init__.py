"""CONTINUOUS-4: prospective daily comparative paper research (config/preregistration_continuous_4.yaml).

Simulated only. The original campaign (VIKE-REPLAY-1) is read, never written: see campaign.py. No order, wallet or key that can
move money exists anywhere in this package.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STATE = ROOT / 'data' / 'continuous4'                 # local only, gitignored: per-market rows
REPORTS = ROOT / 'reports' / 'continuous_4'
REGISTRATION = ROOT / 'config' / 'preregistration_continuous_4.yaml'
BINDING = ROOT / 'config' / 'continuous4_binding.json'
CAMPAIGN_ROOT = ROOT.parent / 'ap-prediction-lab'      # the folder the 13:00 LaunchAgent runs from
CAMPAIGN_LOG = Path.home() / 'Library/Logs/AP-Prediction-Lab/replay.log'

STUDIES = ('weather', 'culture')
# predictive models of each study; CT-E is predictive only (CONTINUOUS-3 registration), EM1-SPREAD1 has EM1's predictions
PREDICTIVE = {'weather': ('S0', 'EM1', 'EM2-MF-0', 'W1', 'CT-A', 'CT-B', 'CT-C', 'CT-D', 'CT-E'),
              'culture': ('S0', 'EM1', 'EM2-MF-0', 'C1', 'CT-A', 'CT-B', 'CT-C', 'CT-D', 'CT-E')}
ACCOUNTS = {'weather': ('B0', 'S0', 'EM1', 'EM2-MF-0', 'EM1-SPREAD1', 'W1', 'CT-A', 'CT-B', 'CT-C', 'CT-D', 'FAV-90-99'),
            'culture': ('B0', 'S0', 'EM1', 'EM2-MF-0', 'EM1-SPREAD1', 'C1', 'CT-A', 'CT-B', 'CT-C', 'CT-D', 'FAV-90-99')}
ARMS = ('reference', 'TARGET50')
SAMPLES = ('full', 'matched')
BAND = (0.90, 0.99)                                    # consensus = max(p, 1 - p) of the decision midpoint
