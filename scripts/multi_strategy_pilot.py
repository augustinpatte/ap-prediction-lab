"""Multi-strategy recorded-market evaluation driver (registration config/preregistration_multi_strategy.yaml, hash-checked).

Run by hand, in the foreground. Nothing here trades, signs or spends. Every stage is resumable and stops safely on an external limit.

  check      baseline and integrity checks (resource profile, hashes, registration, quota state); add --run-tests for the suite
  freeze     recover the historical leads and freeze strategy parameters (once, before registration)
  register   write the hash-bound registration (once)
  register-amendment  write amendment A1 (TARGET50 + accounting replay) once, before the first replay
  verify     verify registration, amendment A1, frozen parameters and strategy hashes
  lookup     Vike market metadata, one request per condition, checkpointed and quota-aware
  manifest   outcome-blind candidate manifest (only when the lookup is complete)
  replay     run every registered strategy over the shared observations and FREEZE the journals (no outcome is read)
  settle     shared on-chain settlement evidence, once per condition, then applied to every portfolio
  ledger     accounting replay with historical capital recycling (reads the proof cache; no request; frozen decisions copied, never re-decided)
  compare    financial and statistical comparison (outcomes are read here, after the journals are frozen)
  dashboard  regenerate only dashboard.html from local files (no provider or chain request)
  report     regenerate every report file and the dashboard from the result files
  run        the whole controlled workflow in one foreground command; stops on quota exhaustion and resumes where it stopped
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.multi_strategy import pipeline as P   # noqa: E402


def show(obj):
    print(json.dumps(obj, indent=1, sort_keys=True, default=str))


def cmd_check(args):
    from appl.config import Config
    from appl.multi_strategy import registration
    cfg = Config()
    out = {'git_head': subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip(),
           'git_dirty': bool(subprocess.run(['git', 'status', '--porcelain'], cwd=ROOT, capture_output=True, text=True).stdout.strip()),
           'resource_profile': {'name': cfg.resource_profile_name, **{k: cfg.resource_profile.get(k) for k in
                                ('max_download_gb', 'max_storage_gb', 'temporary_raw_retention_days', 'daily_download_cap_gb', 'session_download_cap_gb', 'additional_usd')}},
           'lookup': P.lookup_status()}
    try:
        out['registration'] = P.stage_verify()
    except SystemExit as exc:
        out['registration'] = f'NOT VERIFIED: {exc}'
    from appl.multi_strategy.quota import QuotaState
    out['quota'] = QuotaState(P.STATE / 'quota_state.json').permit(P.RESERVE)[1]
    if args.run_tests:
        r = subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=ROOT, capture_output=True, text=True)
        out['tests'] = r.stdout.strip().splitlines()[-1]
    show(out)


def cmd_report(args):
    from appl.multi_strategy import reporting
    show(reporting.generate(P.ROOT, run_tests=args.run_tests))


def cmd_dashboard(args):
    from appl.multi_strategy import dashboard
    print(dashboard.write(P.ROOT))


def cmd_run(args):
    steps = []

    def step(name, fn, **kw):
        print(f'--- {name}', flush=True)
        res = fn(**kw)
        steps.append(name)
        show(res)
        return res
    step('verify', P.stage_verify)
    look = step('lookup', P.stage_lookup, max_requests=args.max_requests)
    if look.get('remaining'):
        print(f"\nSTOPPED SAFELY: {look['remaining']} market lookups remain ({look.get('stopped')}).\n"
              'Nothing was replayed and no outcome was read. Run the same command again after the provider quota reset; it resumes from the checkpoint.')
        step('report', __import__('appl.multi_strategy.reporting', fromlist=['generate']).generate, root=P.ROOT, run_tests=False)
        return
    step('manifest', P.stage_manifest)
    step('replay', P.stage_replay)
    st = step('settle', P.stage_settle, max_requests=args.max_requests)
    step('ledger', P.stage_ledger)
    step('compare', P.stage_compare)
    step('report', __import__('appl.multi_strategy.reporting', fromlist=['generate']).generate, root=P.ROOT, run_tests=False)
    if st.get('stopped'):
        print(f"\nSettlement stopped safely ({st['stopped']}). Pending positions are preserved; run the same command again to continue.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('check'); c.add_argument('--run-tests', action='store_true'); c.set_defaults(fn=cmd_check)
    for name, fn in (('freeze', P.stage_freeze), ('register', P.stage_register), ('register-amendment', P.stage_register_amendment), ('verify', P.stage_verify),
                     ('manifest', P.stage_manifest), ('replay', P.stage_replay), ('ledger', P.stage_ledger), ('compare', P.stage_compare)):
        s = sub.add_parser(name); s.set_defaults(fn=lambda a, f=fn: show(f()))
    for name, fn in (('lookup', P.stage_lookup), ('settle', P.stage_settle)):
        s = sub.add_parser(name); s.add_argument('--max-requests', type=int, default=None); s.set_defaults(fn=lambda a, f=fn: show(f(max_requests=a.max_requests)))
    r = sub.add_parser('report'); r.add_argument('--run-tests', action='store_true'); r.set_defaults(fn=cmd_report)
    r = sub.add_parser('dashboard'); r.set_defaults(fn=cmd_dashboard)
    r = sub.add_parser('run'); r.add_argument('--max-requests', type=int, default=None); r.set_defaults(fn=cmd_run)
    args = ap.parse_args()
    args.fn(args)


if __name__ == '__main__':
    main()
