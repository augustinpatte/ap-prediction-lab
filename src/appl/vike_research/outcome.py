"""How one invocation of the daily replay ended (amendment REPLAY-1-A18). Reporting only: it decides nothing about markets, signals,
accounts or tests, retries nothing and asks no provider anything.

Every invocation prints its UTC start and end. The end line names one status and its exit code. A non-zero code means a person has to
look: the run was blocked, incomplete or failed.
"""
from __future__ import annotations

import json
import sys
import traceback
from datetime import datetime, timezone

from . import binding, preflight, replay, store

SUCCESS, SETTLEMENT_ONLY, NO_OP = 'SUCCESSFUL_REPLAY', 'SETTLEMENT_ONLY', 'NOTHING_TO_DO'
BLOCKED, QUOTA, REFUSAL, STORAGE, INCOMPLETE, ERROR = ('BLOCKED', 'QUOTA_STOP', 'PROVIDER_REFUSAL', 'STORAGE_STOP', 'INCOMPLETE',
                                                       'UNEXPECTED_ERROR')
EXIT = {SUCCESS: 0, SETTLEMENT_ONLY: 0, NO_OP: 0, ERROR: 1, BLOCKED: 3, QUOTA: 4, REFUSAL: 5, STORAGE: 6, INCOMPLETE: 7}
WORST_FIRST = (ERROR, REFUSAL, STORAGE, QUOTA, INCOMPLETE)
# What the refusal paths of client.py and chain.py actually say. A network "connection refused" is not a provider refusal.
REFUSAL_PHRASES = (': refused (', 'refusal is on record', 'rpc refused:')
QUOTA_PHRASES = ('quota', 'cap reached', 'budgetexceeded', 'download budget', 'download cap')


def utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def latches() -> list[str]:
    """Refusals on record. Each stays until the owner decides, and every run says so."""
    return [name for name, path in (('Vike refused: no more requests', replay.STATE / 'refused.json'),
                                    ('weather data refused: W1 off', replay.weather_latch()),
                                    ('Polygon endpoint refused: no settlement', replay.DIR / 'rpc_refused.json')) if path.exists()]


def stop_kind(message: str) -> str:
    """The status of one stop message. The order matters: a refusal outranks everything a message may also mention."""
    text = message.lower()
    if any(x in text for x in REFUSAL_PHRASES):
        return REFUSAL
    if 'storage ceiling' in text:
        return STORAGE
    if any(x in text for x in QUOTA_PHRASES):
        return QUOTA
    return INCOMPLETE


def classify(out: dict, blocks: list | None = None) -> tuple[str, list[str], list[str]]:
    """(status, why it needs attention, notes that do not) from what replay.run returned."""
    problems: list = [(REFUSAL, b) for b in (latches() if blocks is None else blocks)]
    notes: list = []
    problems += [(QUOTA if m.startswith('BudgetExceeded') else ERROR, f'{step}: {m}') for step, m in out.get('errors', {}).items()]
    problems += [(stop_kind(m), f'{step}: {m}') for step, m in out.get('stopped', {}).items()]
    settlement, snapshot, instants = out.get('settlement') or {}, out.get('next_snapshot') or {}, out.get('instants') or {}
    if settlement.get('stopped'):
        problems.append((stop_kind(settlement['stopped']), f"settlement: {settlement['stopped']}"))
    elif settlement.get('complete') is False:
        notes.append('more settlements are due than one run reads; they stay pending for the next run')
    if snapshot.get('incomplete'):
        problems.append((stop_kind(snapshot['incomplete']), f"snapshot incomplete: {snapshot['incomplete']}"))
    status = str(snapshot.get('status', ''))
    if status.startswith(('NOT written', 'TOO LATE')):
        problems.append((INCOMPLETE, f'snapshot {status}'))
    if snapshot.get('rejected_brackets'):
        problems.append((INCOMPLETE, f"{snapshot['rejected_brackets']} temperature brackets could not be read (see rejected_brackets "
                                     'in the universe file)'))
    if snapshot.get('series_rules_refused'):
        notes.append(f"temperature rules not confirmed for: {', '.join(snapshot['series_rules_refused'])}")
    if snapshot.get('listing_incomplete'):
        notes.append(f"listing not shown complete for: {', '.join(snapshot['listing_incomplete'])}")
    for date, got in instants.items():
        if got.get('partial'):
            problems.append((INCOMPLETE, f'instant {date} is partial: some quote windows were not read in full'))
        if str(got.get('verdict', '')).startswith('missed'):
            notes.append(f"instant {date}: {got['verdict']}")
        if got.get('forecast_failures'):
            notes.append(f"instant {date}: W1 data failed for {', '.join(sorted(got['forecast_failures']))}")
    notes += [f'{name}: {v}' for name, v in (out.get('evaluation') or {}).items() if str(v).startswith('waiting')]
    if out.get('storage', {}).get('warning'):
        notes.append('active storage is near its ceiling')
    if problems:
        kind = next(k for k in WORST_FIRST if any(p == k for p, _ in problems))
        return kind, [text for _, text in problems], notes
    if any(g.get('verdict') == 'replay' for g in instants.values()) or status == 'taken':
        return SUCCESS, [], notes
    evaluated = any(v in ('evaluated', 'shortfall reported') for v in (out.get('evaluation') or {}).values())
    return (SETTLEMENT_ONLY if settlement.get('due') or evaluated else NO_OP), [], notes


def run_replay() -> int:
    """The `replay` command: start line, the run, the report, one end line. The exit code is EXIT[status]."""
    print(f'REPLAY START {utc()}', flush=True)
    status, problems, notes = 'INTERRUPTED', [], []
    try:
        out = replay.run()
        print(open(out['report']).read())
        print(json.dumps({k: v for k, v in out.items() if k != 'report'}, indent=1, default=str))
        status, problems, notes = classify(out)
    except (preflight.Blocked, binding.Incompatible) as exc:
        status, problems = BLOCKED, [str(exc)]
        print(f'REPLAY BLOCKED, nothing was requested: {exc}')
    except (store.Busy, store.Corrupted) as exc:
        status, problems = BLOCKED, [str(exc)]
        print(f'REPLAY BLOCKED: {exc}')
    except Exception as exc:
        status, problems = ERROR, [f'{type(exc).__name__}: {exc}']
        traceback.print_exc()
    finally:
        code = EXIT.get(status, 130)
        lines = [f'ATTENTION: {p}' for p in problems] + [f'note: {n}' for n in notes] + [f'REPLAY END {utc()} status={status} exit={code}']
        print('\n'.join(lines), flush=True)
        if code:                                       # the scheduled run's error log gets the same dated verdict
            print('\n'.join(lines), file=sys.stderr, flush=True)
    return code
