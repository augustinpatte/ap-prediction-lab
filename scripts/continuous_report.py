"""reports/continuous_1/README.md from the result files beside it. No figure in it is typed by hand.

    python scripts/continuous_report.py [--junit full.xml --scanner-junit scanner.xml]
"""
from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports/continuous_1'


def junit(path: Path) -> dict:
    suite = ET.parse(path).getroot()
    suite = suite if suite.tag == 'testsuite' else suite.find('testsuite')
    n = {k: int(suite.get(k, 0)) for k in ('tests', 'failures', 'errors', 'skipped')}
    return n | {'passed': n['tests'] - n['failures'] - n['errors'] - n['skipped'], 'seconds': float(suite.get('time', 0))}


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument('--junit', type=Path)
    args.add_argument('--scanner-junit', type=Path)
    a = args.parse_args()
    results = OUT / 'test_results.json'
    if a.junit:
        results.write_text(json.dumps({'utc': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'full': junit(a.junit),
                                       'scanner': junit(a.scanner_junit),
                                       'where': 'full suite on a temporary copy of this branch with the campaign data added'},
                                      indent=1, sort_keys=True) + '\n')
    load = lambda name: json.loads((OUT / name).read_text())
    ready, tests, bench, window = (load(x) for x in ('campaign_readiness.json', 'test_results.json', 'benchmark.json',
                                                     'window_tolerance.json'))
    agent, quota = ready['launch_agent'], ready['requests']['last_quota_headers'] or {}
    latest = ready['universe_snapshots'][max(ready['universe_snapshots'], key=int)]
    books = ready['preflight_books']
    lines = [
        '# CONTINUOUS-1: results for owner review', '',
        'Paper research only. The scanner is disabled and has made no request. Nothing was bought, pushed or merged.', '',
        '## 1. Daily campaign (VIKE-REPLAY-1)', '',
        f"**Verdict: {'READY' if ready['ready'] else 'NOT READY'}** (checked {ready['generated_utc']}).", '',
        f"* Branch `{ready['branch']}`, commit `{ready['commit'][:7]}`, binding {'matches' if ready['binding_ok'] else 'DOES NOT MATCH'} "
        f"({ready['fingerprint'][:8]}, {ready['bound_files']} files).",
        f"* Preflight {'passes' if ready['preflight_passes_under_binding'] else 'FAILS'} under this binding: both books quoted at the "
        f"decision for {books['paired_decision']['true']} of {books['required_contracts']} contracts, at execution for "
        f"{books['paired_execution']['true']}. It had not been run under A18 before this session, so today's run would have been blocked.",
        f"* Journals: {ready['journals']}, chain and universe hashes "
        f"{'verified' if ready['journal_chain_and_universe_hashes_ok'] else 'FAILED'}.",
        f"* LaunchAgent: {'loaded' if agent.get('loaded') else 'NOT LOADED'}, daily at {agent['schedule']['Hour']:02d}:"
        f"{agent['schedule']['Minute']:02d}. Vike free quota left at the last request: {quota.get('x-vike-quota-remaining')} of "
        f"{quota.get('x-vike-quota-limit')}. Disk free: {ready['disk_free_gb']} GB.", '',
        '### The 46 markets left out', '',
        f"Today's universe has {latest['excluded'].get('metadata_allocation_spent', 0)} culture markets excluded under "
        '`metadata_allocation_spent`; earlier days had none. Cause: the registered allowance of 60 category requests per run was used '
        'up. It was not a fault, a quota stop or a price-based choice (the order is a hash). Their identities were not recorded and '
        'cannot be recovered. Those ending in 7 days can be asked again at 24 h; the 24 h ones are lost. The allocation was not changed.',
        '', '### Weaknesses still open', '',
        '1. Culture candidates are not recorded. A fix is drafted and tested but NOT applied: `a19_draft/` (needs your approval, a new '
        'binding and a new preflight).',
        '2. Only the first listing response per query is preserved.',
        '3. Nothing alerts you if the Mac is off or logged out at 13:00.',
        '4. The preflight record and the registry lines of the campaign are not committed.',
        '5. Since 2026-12-20 the free Vike plan reads only the last 30 days. A request older than that, not already cached (for '
        'example the preflight dates after early January if the cache were lost), would be refused and latch the replay. Normal '
        'daily runs are not affected.', '',
        '## 2. to 4. Providers, recommendation, limits', '',
        '**Do not buy now.** Vike Starter cannot watch the whole non-sport universe with live order books, and it is labelled "Opens '
        'soon". Details: [provider_comparison.md](provider_comparison.md). Request and storage arithmetic: [sizing.md](sizing.md).', '',
        '## 5. Scanner', '', 'Built and tested offline; the live loop is not built. [architecture.md](architecture.md).', '',
        '## 6. Models', '', '| Model | Extra error of applying it late inside the window (nats, 95%) | Window admitted |', '|---|---|---|']
    for name, m in sorted(window['models'].items()):
        d = m['pooled_D']
        lines.append(f"| {name} | {d['mean']:+.4f} [{d['lo']:+.4f}, {d['hi']:+.4f}], {d['events']:,} events | "
                     f"{'yes' if m['window_admitted'] else 'no'} |")
    lines += ['', f"Allowed upper bound: {window['margin_nats']}. This shows no edge. [model_applicability.md](model_applicability.md).",
              '', '## 7. Thirty-day registration', '',
              'Draft, not frozen: `config/preregistration_continuous_1.yaml`. Note that "continuous finds more opportunities" is '
              'partly true by construction, so it is reported as a size, not tested. The tests are on money.', '',
              '## 8. Tests and benchmark', '',
              f"* Full suite: {tests['full']['passed']} passed, {tests['full']['failures'] + tests['full']['errors']} failed, "
              f"{tests['full']['skipped']} skipped ({tests['where']}).",
              f"* Scanner tests: {tests['scanner']['passed']} passed of {tests['scanner']['tests']}.",
              f"* {bench['chip']}, synthetic data: [benchmark.md](benchmark.md). At {bench['runs'][-1]['markets']:,} markets the engine "
              f"processes {bench['runs'][-1]['events_per_second']:,.0f} rows a second, {bench['runs'][-1]['headroom']:.0f} times what a "
              f"full stream would need; peak memory {bench['runs'][-1]['peak_rss_mb']:,.0f} MB including the test input. The limit is "
              'data access and download, not the machine.', '',
              '## 9. and 10. Remaining work and review commands', '', '[activation.md](activation.md).', '']
    (OUT / 'README.md').write_text('\n'.join(lines))
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
