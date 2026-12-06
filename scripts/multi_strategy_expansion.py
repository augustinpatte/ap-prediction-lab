"""Experiment 2 driver (registration config/preregistration_multi_strategy_2.yaml, hash-checked). Foreground, by hand.

  register  write the registration once (refused if data or journals already exist)
  amend     append amendment A1 (the served day) once, before any data
  verify    check the registration, amendment and what they inherit
  download  acquire the registered partitions (stops at the byte cap, the quota reserve or the first refusal)
  metadata  outcome-blind market metadata, checkpointed and quota-aware
  universe  build the universe, the reduced quote table and the candidate manifest
  replay    run every registered strategy and FREEZE the journals (no outcome is read)
  settle    bulk settlement pointers, then on-chain proofs applied to every portfolio
  results   accounting replay, comparison, statistics and dashboard
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.multi_strategy import dashboard, expansion as X   # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('stage', choices=['register', 'amend', 'verify', 'download', 'metadata', 'universe', 'replay', 'settle', 'results'])
    ap.add_argument('--max-requests', type=int, default=None)
    args = ap.parse_args()
    if args.stage == 'verify':
        out = {'registration_hash': X.verify()['registration_hash']}
    elif args.stage == 'metadata':
        out = X.metadata(max_requests=args.max_requests)
    else:
        out = getattr(X, args.stage)()
    print(json.dumps(out, indent=1, sort_keys=True, default=str))
    if args.stage == 'results':
        print(dashboard.write(ROOT))


if __name__ == '__main__':
    main()
