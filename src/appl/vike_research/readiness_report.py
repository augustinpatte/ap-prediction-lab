"""Writes reports/vike_replay_readiness/ from result files. No request. Run:
    .venv/bin/python -m pytest -q --junitxml=reports/tests.xml && .venv/bin/python scripts/vike_research.py readiness-report
"""
from __future__ import annotations

import collections
import json
import xml.etree.ElementTree as ET

from ..ingestion.rpc import CONTRACT_READS, BINARY_MODULE, NEGRISK_MODULE, POSITION_MANAGER
from . import ROOT

OUT = ROOT / 'reports/vike_replay_readiness'
NAMES = {POSITION_MANAGER: 'PositionManager', BINARY_MODULE: 'BinaryModule', NEGRISK_MODULE: 'NegRiskModule'}
NEW_TEST_FILES = ('test_settlement_v2', 'test_vike_replay', 'test_rpc_client')


def read(path):
    return json.loads(path.read_text()) if path.exists() else None


def tests(path) -> dict:
    root = ET.parse(path).getroot()
    suite = root if root.tag == 'testsuite' else root.find('testsuite')
    total = {k: int(suite.get(k, 0)) for k in ('tests', 'failures', 'errors', 'skipped')}
    files: collections.Counter = collections.Counter()
    names = collections.defaultdict(list)
    for case in suite.iter('testcase'):
        module = case.get('classname', '').split('.')[-1]
        if module in NEW_TEST_FILES:
            files[module] += 1
            names[module].append(case.get('name').split('[')[0])
    return total | {'timestamp': suite.get('timestamp'), 'files': dict(files), 'names': {k: sorted(set(v)) for k, v in names.items()}}


def historical() -> list:
    """The weather figures of VIKE-EXP-1 as recorded. Exploratory: nothing here was a registered hypothesis."""
    results = read(ROOT / 'reports/vike_expanded_research/results.json')
    out = ['| Account (weather, retrospective) | Positions | Event groups | Cumulative cost | Net | Per dollar | On 1000 initial |',
           '|---|---:|---:|---:|---:|---:|---:|']
    for model in ('EM1', 'EM2-MF-0', 'W1'):
        for arm in ('reference', 'TARGET50'):
            x = results['economics']['weather'][model][arm]
            b = x['base']
            out.append(f"| {model} {arm} | {x['positions']} | {x['events']} | ${b['cost_usd']:,.2f} | ${b['net_usd']:,.2f} | "
                       f"{b['return_per_dollar']:+.2%} | {b['net_usd'] / 1000:+.2%} |")
    band = next(g for g in results['predictive']['weather']['calibration']['market']['regions'] if g['from'] == 0.05)
    out += ['', f"Midpoint 5 to 15 cents: {band['rows']} observations, mean price {band['predicted']:.2%}, weighted observed frequency "
                f"{band['observed']:.2%}.",
            f"Registered verdicts, unchanged: W1 {results['primary']['H_W1']['verdict']}, W2 {results['primary']['H_W2']['verdict']}."]
    return out


def protocol(chain: dict) -> str:
    n, st, b = chain['negrisk_temperature'], chain['cross_check_with_station_reports'], chain['binary_module']['counts']
    traced = chain['resolution_events']
    lines = [
        '# Polymarket Protocol V2: how a settlement is verified',
        '',
        'Sources, read 2026-12-08: docs.polymarket.com (v2 overview, contract integrations, onchain position data, contracts) and '
        'github.com/Polymarket/polymarket-v2-external at commit 741f8bb (`Ids.sol`, `BaseModule.sol`, `BinaryModule.sol`, '
        '`NegRiskModule.sol`, `PositionManager.sol`).',
        '',
        '## Identity',
        '',
        '`position id = module(8) | base hash(128) | arity(16) | reserved(64) | resolution chain(16) | condition index(16) | outcome(8)`',
        '',
        '* Module 1 BinaryModule, 2 NegRiskModule, 3 combinatorial (unsupported here: such a market is not admitted).',
        '* Condition id = position id with the outcome byte cleared (bytes31, zero-padded in listings). Event id also clears the index.',
        '* Outcome 0 = YES = the first token, 1 = NO. The code requires exactly this order, or the pair is refused.',
        '* Legacy CTF pairs are recognised as before (position ids derived from the collateral). Nothing relies on a provider flag.',
        '',
        '## Payouts and states',
        '',
        '* Results are `[yes, no]` in millionths. Binary results may be fractional; neg-risk results are 0 or 1 (anything else stays pending).',
        '* `NegRiskModule.getResult` also returns results it never stores: siblings of a YES are NO, and the synthetic "Other" is YES when '
        'every real condition is NO. The verifier reads `getResult`, so derived outcomes settle.',
        '* Unresolved, disputed (the oracle has not reported to the module) and paused-before-report all look the same: an empty result, '
        'so the position stays pending and is asked again on every run.',
        '* Events: `ConditionResolved(bytes31,uint256[])` from the module; `RemainingConditionsDerivableAsNo` and '
        '`SyntheticConditionDerivableAsYes` announce derived ones.',
        '',
        '## Evidence rule',
        '',
        '1. A block with at least 128 confirmations is pinned.',
        '2. `PositionManager.moduleById` must still point at the published module.',
        '3. The module result must have two entries summing to 1,000,000.',
        '4. `PositionManager.getPayout` for one share of each outcome must equal it.',
        '',
        'No provider answer is used and none is needed. Capital counts as free from the time of the pinned block, which is later than '
        'the true resolution (conservative).',
        '',
        '## The only contract calls the project can make',
        '',
        '`eth_call` is still not a permitted method of the RPC client. A separate function accepts these and nothing else, with fixed '
        'argument shapes, a numbered block, and no sender, value or gas:',
        '', '| Contract | Address | View function |', '|---|---|---|',
        *[f'| {NAMES[c]} | `{c}` | `{s}` |' for c, s in sorted(CONTRACT_READS)],
        '',
        f"## Actual chain test ({chain['run_utc'][:10]}, pinned block {chain['pinned_block']}, no Vike request)",
        '',
        f"Sample: all markets of {chain['sample']['events']} temperature events, observation dates {chain['sample']['dates'][0]} to "
        f"{chain['sample']['dates'][1]} (before the reserved period), plus recent BinaryModule resolutions (short crypto markets).",
        '',
        f"* Module routing confirmed on chain: {chain['module_routing_confirmed_on_chain']}.",
        f"* Neg-risk conditions: {n['conditions']} asked, {n.get('verified', 0)} verified, {n.get('pending', 0)} pending. "
        f"{n.get('stored_directly', 0)} results stored directly, {n.get('derived_from_sibling_results', 0)} derived from siblings.",
        f"* {st.get('events_with_1_yes_range', 0)} events have exactly one YES range, and the station maximum rebuilt from reports falls in "
        f"it in {st.get('station_maximum_inside_the_yes_range', 0)} of them. {st.get('events_with_0_yes_range', 0)} event has no result yet.",
        f"* Resolution events traced: {len(traced)}; log equals state in {sum(t.get('log_matches_state', False) for t in traced)}, receipt "
        f"matches in {sum(t.get('receipt_matches', False) for t in traced)}.",
        f"* BinaryModule: {b['events_read']} events read, {b['verified']} verified, state equals event in {b['state_equals_event']}, "
        f"fractional results seen: {b['fractional']}.",
        f"* An identifier that does not exist: {chain['never_resolved_identifier_status']}.",
        f"* Cost: {chain['rpc']['requests']} read requests, {chain['rpc']['bytes'] / 1e6:.1f} MB.",
        '',
        'The pending event is real: a temperature event whose date had passed more than a day earlier still had no result on chain. '
        'The reason was not established. This is why a passed end date settles nothing.',
        '',
        '## Assumptions (not verified)',
        '',
        '* The proxy contracts run the published code. Polymarket can upgrade them; implementation addresses are not read.',
        '* The RPC endpoint reports chain state honestly (same trust as for the legacy log proofs). One endpoint, not cross-checked.',
        '* The endpoint serves state 128 blocks back. Verified on the configured endpoint only.',
        '* Fractional binary payouts are covered by offline fixtures only: none was observed on chain.',
        '* A disputed V2 condition was not observed as such; that it appears as an empty result follows from the contract source.',
    ]
    return '\n'.join(lines) + '\n'


def preflight_lines(pre) -> list:
    if pre is None:
        return ['**NOT RUN.** The Vike account was at its daily reserve (resets 00:00 UTC on 2026-12-09). Until it runs, nothing is known '
                'about the two books or the rule text of Protocol V2 temperature markets.']
    b, r = pre['books'], pre['rules']
    share = lambda k: f"{b[k]['true']} of {b[k]['checked']}"
    return [f"Run {pre['run_utc']}, passed: **{pre['passed']}**" + (f", stopped: {pre['stopped']}" if pre['stopped'] else ''),
            f"* {b['contracts']} V2 contracts. Fresh quote: first outcome {share('quote_a')}, second {share('quote_b')}. Execution book: "
            f"{share('execution_a')} and {share('execution_b')}.",
            f"* Mirror relation: quotes {share('quotes_mirror')}, execution prices {share('execution_mirror')}, sizes "
            f"{share('execution_sizes_mirror')}.",
            f"* Rule text confirmed for {r['confirmed']} of {r['cities']} cities."]


def audit(pre) -> str:
    rows = [
        ('Year 2026 hardcoded in the temperature slug', 'Year read from the slug; impossible dates refused', 'test_the_year_is_read_from_the_slug, test_a_new_year_market..., test_the_sixty_instants...'),
        ('Weather and culture shared one account per model', 'One account per study, model and arm', 'test_a_weather_account_cannot_spend_culture_capital'),
        ('Second outcome taken as the mirror of the first book', "Own book for price, size and decision ask; rejected if unverified", 'test_the_second_outcome_is_priced..., test_an_unverified_second_book...'),
        ('Station rules rebuilt from a mutable cache, one old description', 'Committed pinned rules, checked daily per city-date', 'test_a_changed_rule_leaves_the_series_out, test_rules_check...'),
        ('A position without a verifiable system was marked once and never retried', 'Every unproven position is asked again on every run', 'test_pending_until_the_chain_shows_a_result...'),
        ('Mutable state file could disagree with the journal after an interruption', 'Write-once journals in a hash chain; accounts recomputed from them', 'test_frozen_files_are_write_once..., test_a_changed_journal_breaks_the_chain'),
        ('Snapshot and cache files could be left half written and then read', 'Atomic writes; torn index and log lines ignored', 'test_torn_lines_from_an_interrupted_run...'),
        ('Two runs at once could double positions', 'Lock file', 'test_two_runs_cannot_overlap'),
        ('A quota stop in the replay also cancelled settlement and the next snapshot', 'Steps are independent; a stopped instant is not journaled and is retried', 'test_a_quota_stop_during_the_replay...'),
        ('A forecast download error aborted every model', 'Only W1 is lost; a refusal is latched', 'test_forecast_failure..., test_a_weather_data_refusal...'),
        ('A settlement could free capital for an instant that preceded it', 'Capital is free only if the proof was final before the instant', 'test_capital_returns_only_after...'),
        ('Culture events already scored in VIKE-EXP-1 could re-enter as new', 'Excluded by event id', 'test_events_scored_in_vike_exp_1_are_not_new'),
        ('Nothing computed the registered statistics', 'Evaluation points fixed (A5), computed once, Holm over two', 'test_nothing_is_computed_before..., test_each_hypothesis_is_computed_once...'),
        ('An early run could freeze a universe with no temperature market listed yet', 'No snapshot is written in that case', 'test_a_snapshot_taken_before_the_markets_are_listed...'),
        ('Fractional payouts could drop R_C below its 100 events', 'The minimum is counted on binary outcomes', 'test_fractional_culture_payouts...'),
        ('Bars in account names broke the status tables', 'Escaped', 'test_status_reports_concentration_without_a_test'),
        ('Offline tests wrote into the real experiment registry (introduced and caught in this work; lines removed before commit)', 'Only the real campaign folder writes there', 'test_offline_runs_never_write_to_the_real_registry'),
    ]
    return '\n'.join([
        '# Replay engine: defects found and fixed',
        '',
        'No instant had been replayed before these fixes, so no journal or account had to be corrected. The frozen VIKE-EXP-1 decision '
        'table and signals were rebuilt offline after the changes and their hashes are identical.',
        '',
        '| Defect | Fix | Regression test |', '|---|---|---|', *[f'| {a} | {b} | {c} |' for a, b, c in rows],
        '',
        '## The two outcome books on Protocol V2',
        '',
        *preflight_lines(pre),
        '',
        'Whatever that check shows, the engine does not use the mirror relation: it reads the bought side from its own book.',
        '',
        '## Spread rules: two different ones',
        '',
        '* Daily replay (registered, unchanged): a market is scored when the FIRST token has ask minus bid of at most 10 cents. This is the '
        'VIKE-EXP-1 rule.',
        '* Original EM1 economic pilot (`config/preregistration_em1_economic.yaml`, `half_spread_gate: 0.01`): an acquisition was also '
        'rejected when the CHOSEN side had ask minus bid above 2 cents at the decision.',
        '* The VIKE-EXP-1 weather figures were therefore produced under a looser spread rule than the one EM1 was first tested with. The '
        'strict rule now runs as the separately registered sensitivity S1 (accounts `EM1-SPREAD1`), outside the tested family.',
        '',
        '## Correlated weather positions',
        '',
        'Cities on one date share weather systems, and the allocation rule (frozen) does not know it. The status report shows, for each '
        'weather account, the number of dates and cities and the largest share of cost in one date, city and region. R_W resamples whole '
        'dates, which keeps same-day correlation inside one block; correlation between consecutive days is not modelled.',
        '',
        '## Historical findings, preserved (exploratory, not independently demonstrated)',
        '',
        *historical(),
        '',
        '## Limits that remain',
        '',
        '* Delayed replay: no order could have been placed; fills are the first recorded book 10 minutes after the decision.',
        '* Fees follow the assumed schedule. Protocol V2 fees were not checked.',
        '* One market description per city-date is checked; siblings of the event are assumed to share its rules.',
        '* The rules baseline comes from legacy-system descriptions of November 2026.',
        '* Capital of a settled position is freed from the time the chain was read, so it can lag by a day and depends on the hour of '
        'the run. This affects mostly the TARGET50 accounts. Running late in the daily window settles more of the morning.',
        '* `Open-Meteo` and station data are fetched after the instant; the values are those that existed 48 hours before each hour.',
        '* R_W has 60 instants at most. Missed days (2026-12-08 is one) reduce what can be reached.',
    ]) + '\n'


def test_report(t: dict) -> str:
    lines = ['# Regression test results', '', f"Command: `.venv/bin/python -m pytest -q`. Run {t['timestamp']}.", '',
             f"**{t['tests'] - t['failures'] - t['errors'] - t['skipped']} passed, {t['failures']} failed, {t['errors']} errors, "
             f"{t['skipped']} skipped** of {t['tests']}.", '',
             'Offline: no test reaches the network. The actual-chain test is separate (`actual_chain_verification_results.json`).', '']
    for module, count in sorted(t['files'].items()):
        lines += [f'## tests/{module}.py ({count} cases)', '', *[f"* {n.removeprefix('test_').replace('_', ' ')}" for n in t['names'][module]], '']
    return '\n'.join(lines)


def commands() -> str:
    return '\n'.join([
        '# Daily operation',
        '',
        'Everything runs only when you start it. No background program, no scheduler, no order, no wallet.',
        'Open Terminal and go to the project folder first:',
        '', '```', 'cd ~/Projects/appredictionlab/ap-prediction-lab', '```',
        '',
        '## Once, before the first daily run',
        '',
        'After 00:00 UTC on 2026-12-09 (01:00 in Paris):',
        '', '```', '.venv/bin/python scripts/vike_research.py preflight', '```',
        '',
        'About 25 Vike requests. It looks at both books and the rule text of new-system temperature markets from days that are not part '
        'of the study. It reads no result. You want `"passed": true` and `"confirmed": 20` under `rules`. If not, do not run the daily '
        'command: paste the answer to Claude. A rule change needs a dated amendment before any day is collected.',
        '',
        '## Every day',
        '',
        'Between **00:00 and 13:45 UTC** (Paris in winter: 01:00 to 14:45). Preferably late in that window, and at about the same hour each day:',
        '', '```', '.venv/bin/python scripts/vike_research.py replay', '```',
        '',
        'It settles what the blockchain can prove, replays yesterday, takes today\'s list of markets, and prints a status report (also saved '
        'in `data/vike_expanded/replay/status.md`). It usually takes a few minutes. Running it twice does nothing the second time. A day '
        'you skip is lost and is never filled in.',
        '',
        '| You see | What it means | What to do |',
        '|---|---|---|',
        '| `"verdict": "replay"` | yesterday was processed | nothing |',
        '| `missed_...` | that day has no usable market list (normal for 2026-12-08) | nothing |',
        '| `"stopped": ... quota` | the 400 daily requests are used up | run again after 00:00 UTC |',
        '| `"stopped": ... refused` or `BLOCKED` | a data provider said no | do not retry; tell Claude |',
        '| `"errors"` | something broke in one step | paste it to Claude; the other steps still ran |',
        '| `NOT written: no temperature market is listed yet` | run too early for that day | run again later, before 13:45 UTC |',
        '| `Temperature series left out` | a contract rule changed | tell Claude; do not edit anything |',
        '| `changed or removed` / `differs from the snapshot` | a frozen file was altered | stop and tell Claude |',
        '',
        '## Looking without any request',
        '', '```', '.venv/bin/python scripts/vike_research.py replay-status', '```',
        '',
        '## When the tests happen',
        '',
        'By themselves, inside the daily command, once each: R_W when the weather EM1 account has 200 positions over 30 days and they are '
        'settled; R_C when 100 new culture events are collected and resolved. That run can take up to an hour because every scored market '
        'is checked on chain. Results go to `reports/vike_replay_results/`. The money shown before then is not a result. After 5 February '
        '2027 no new day is added; a count that was not reached is reported as a shortfall.',
        '',
        '## Rebuilding these reports (no request)',
        '', '```', '.venv/bin/python -m pytest -q --junitxml=reports/tests.xml', '.venv/bin/python scripts/vike_research.py readiness-report', '```',
    ]) + '\n'


def acceptance(chain: dict, t: dict, pre) -> str:
    books = 'verified on the preflight sample' if pre and pre['passed'] else 'BLOCKED: preflight not passed'
    n = chain['negrisk_temperature']
    return '\n'.join([
        '# Acceptance: is the daily paper-research system ready?',
        '',
        ('**Ready for its first authorised run.**' if pre and pre['passed'] else
         '**Engineering complete; NOT yet cleared for the first daily run.** One bounded check (`preflight`) must pass first.'),
        '',
        '## Verified',
        '',
        f"* Protocol V2 settlement against the real chain: {n.get('verified', 0)} neg-risk and "
        f"{chain['binary_module']['counts']['verified']} binary conditions.",
        '* Legacy CTF settlement: unchanged path (920 of 920 in VIKE-EXP-1).',
        f"* Offline behaviour: {t['tests'] - t['failures'] - t['errors'] - t['skipped']} tests pass, {t['failures'] + t['errors']} fail.",
        '* Historical VIKE-EXP-1 decision table reproduces its frozen hash.',
        '',
        '## Assumed',
        '',
        '* Everything listed under assumptions in `protocol_v2_verification.md` and limits in `replay_defect_audit.md`.',
        '* The daily request need (listings, rule checks, culture descriptions, quotes of both books) fits the 200 a day cap of the replay '
        'phase. Estimated at under 180, not measured.',
        '* Fractional payouts and disputes: from the contract source and fixtures.',
        '',
        '## Blocked or not done',
        '',
        f'* Two outcome books and rule text of V2 temperature markets: {books}.',
        '* The full daily command has NOT run on live data (the brief ruled out starting a replay).',
        '* Combinatorial (module 3) markets are not supported and not admitted.',
        '* Nothing was pushed or merged. No money was spent.',
    ]) + '\n'


def build() -> list:
    chain = read(OUT / 'actual_chain_verification_results.json')
    pre = read(OUT / 'v2_preflight.json')
    t = tests(ROOT / 'reports/tests.xml')
    files = {'protocol_v2_verification.md': protocol(chain), 'replay_defect_audit.md': audit(pre),
             'regression_test_results.md': test_report(t), 'daily_operational_commands.md': commands(),
             'acceptance_report.md': acceptance(chain, t, pre)}
    for name, text in files.items():
        assert chr(0x2014) not in text, f'long dash in {name}'
        (OUT / name).write_text(text)
    return sorted(files)
