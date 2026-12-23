"""CONTINUOUS-4: the prospective paper comparison. Read-only public data, simulated accounts, no order of any kind.

    python scripts/continuous4.py <command>

  run            the daily run (what the 14:00 LaunchAgent starts)
  status         print the current accounts, coverage and inputs
  check          offline checks: binding, frozen models, campaign readable, settings; no request
  audit-inputs   historical context: data availability and midpoint against last trade, no request
  schedule       state of the LaunchAgent          install | pause | resume | run-now | uninstall
  logs           the last lines of the run log and the error log
  snapshot F     hash the campaign's files into F   verify F   compare them again (proof nothing was touched)
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / 'src'))

import appl  # noqa: E402

if not Path(appl.__file__).resolve().is_relative_to(HERE / 'src'):        # the venv also points at the campaign folder
    raise SystemExit(f'wrong code would run: {appl.__file__}')


def utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def run_daily() -> int:
    from appl.continuous4 import STATE, gates, runner
    from appl.vike_research import store
    print(f'CONTINUOUS4 START {utc()}', flush=True)
    status, code, problems = 'INTERRUPTED', 130, []
    try:
        out = runner.run()
        print(Path(out['report']).read_text())
        print(json.dumps({k: v for k, v in out.items() if k != 'report'}, indent=1, default=str))
        code, status = runner.exit_code(out)
        problems = [f'{k}: {v}' for part in ('errors', 'stopped') for k, v in out.get(part, {}).items()]
        problems += [out['deferred']] if out.get('deferred') else []
    except (gates.Blocked, store.Busy, store.Corrupted) as exc:
        status, code, problems = 'BLOCKED', 3, [str(exc)]
    except Exception as exc:
        status, code, problems = 'ERROR', 1, [f'{type(exc).__name__}: {exc}']
        traceback.print_exc()
    finally:
        lines = [f'ATTENTION: {p}' for p in problems] + [f'CONTINUOUS4 END {utc()} status={status} exit={code}']
        print('\n'.join(lines), flush=True)
        if code:
            print('\n'.join(lines), file=sys.stderr, flush=True)
        runner.registry(STATE, {'stage': 'run', 'status': status, 'exit': code})     # every run, failed ones included
    return code


def check() -> int:
    from appl.continuous4 import CAMPAIGN_ROOT, artifacts, gates, history, schedule
    from appl.continuous4.campaign import Campaign
    from appl.continuous4.runner import guard_for, journals
    from appl.continuous4 import STATE
    campaign, out = Campaign(), {}
    gates.load_secrets(CAMPAIGN_ROOT)
    out['binding'] = gates.check_binding()
    out['frozen_models'] = sorted(artifacts.Models().meta['models']) + ['CT-E']
    records = campaign.journals()
    out['campaign'] = {'journals': len(records), 'chain_and_universe_hashes': 'verified', 'last': records[-1]['date'],
                       'latches': campaign.latches(), 'running_now': campaign.running()}
    now = datetime.now(timezone.utc).timestamp()
    own = 0
    out['requests'] = {'campaign_today': campaign.requests_today(now), 'own_budget_now': history.budget_left(now, campaign, own)}
    out['settings_present'] = {k: bool(os.environ.get(k)) for k in ('VIKE_API_KEY', 'POLYGON_RPC_URL')}
    out['storage'] = guard_for(campaign).report()
    out['own_journals'] = len(journals(STATE))
    out['first_instant_utc'] = gates.registration()['first_instant_utc']
    out['schedule'] = schedule.state()
    ok = all(out['settings_present'].values()) and not out['campaign']['latches'] and not out['storage']['at_ceiling']
    out['passed'] = ok
    print(json.dumps(out, indent=1))
    return 0 if ok else 1


def main(argv: list) -> int:
    os.chdir(HERE)
    command = argv[0] if argv else 'help'
    if command == 'run':
        return run_daily()
    if command == 'check':
        return check()
    from appl.continuous4 import CAMPAIGN_ROOT, STATE, schedule
    if command == 'status':
        from appl.continuous4 import status
        from appl.continuous4.campaign import Campaign
        print(status.build(Campaign()))
    elif command == 'audit-inputs':
        from appl.continuous4 import audit_inputs
        print(json.dumps(audit_inputs.run(), indent=1))
    elif command == 'schedule':
        print(json.dumps(schedule.state(), indent=1))
    elif command in ('install', 'pause', 'resume', 'run-now', 'uninstall'):
        if command in ('install', 'resume') and check():
            print('checks did not pass: the job is not loaded')
            return 1
        getattr(schedule, command.replace('-', '_'))()
        print(json.dumps(schedule.state(), indent=1))
    elif command == 'logs':
        for name in ('run.log', 'errors.log'):
            path = schedule.LOGS / name
            print(f'==== {path}')
            print('\n'.join(path.read_text(errors='replace').splitlines()[-60:]) if path.exists() else '(nothing yet)')
    elif command in ('snapshot', 'verify'):
        from appl.continuous4 import integrity
        path = Path(argv[1]) if len(argv) > 1 else STATE / 'campaign_snapshot.json'
        if command == 'snapshot':
            integrity.save(CAMPAIGN_ROOT, path)
            print(f'campaign snapshot written to {path}')
        else:
            got = integrity.compare(json.loads(path.read_text()), CAMPAIGN_ROOT)
            got['new_files'] = len(got['new_files'])
            print(json.dumps(got, indent=1))
            return 0 if got['intact'] else 1
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
