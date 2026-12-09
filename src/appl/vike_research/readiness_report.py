"""Writes reports/vike_replay_readiness/ from result files. No request. Run:
    .venv/bin/python -m pytest -q --junitxml=reports/tests.xml && .venv/bin/python scripts/vike_research.py readiness-report
"""
from __future__ import annotations

import collections
import json
import xml.etree.ElementTree as ET

import yaml

from ..em1_paper.engine import RATES
from ..ingestion.rpc import CONTRACT_READS, BINARY_MODULE, NEGRISK_MODULE, POSITION_MANAGER
from . import ROOT

OUT = ROOT / 'reports/vike_replay_readiness'
NAMES = {POSITION_MANAGER: 'PositionManager', BINARY_MODULE: 'BinaryModule', NEGRISK_MODULE: 'NegRiskModule'}
NEW_TEST_FILES = ('test_settlement_v2', 'test_vike_replay', 'test_vike_replay_acceptance', 'test_vike_replay_final', 'test_vike_listing', 'test_rpc_client')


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
    if pre is None or pre.get('schema') is None:
        return ['**NOT RUN.** The Vike account was at its daily reserve (resets 00:00 UTC on 2026-12-09). Until it runs, nothing is known '
                'about the two books or the rule text of Protocol V2 temperature markets.']
    b, r = pre['books'], pre['rules']
    share = lambda k: f"{b[k]['true']} of {b[k]['checked']}"
    return [f"Run {pre['run_utc']}, passed: **{pre['passed']}**",
            *[f'* Failed: {why}' for why in pre['failures']],
            f"* {b['contracts']} of {b['required_contracts']} required V2 contracts. Decision quote: first outcome {share('quote_a')}, "
            f"second {share('quote_b')}, both {share('paired_decision')}.",
            f"* Execution book: first {share('execution_a')}, second {share('execution_b')}, both {share('paired_execution')}.",
            f"* Mirror relation (reported, not required): quotes {share('quotes_mirror')}, execution prices {share('execution_mirror')}, "
            f"sizes {share('execution_sizes_mirror')}.",
            f"* Rule text confirmed for {r['confirmed']} of {r['cities']} cities."]


def fees(doc: dict) -> str:
    older = yaml.safe_load((ROOT / 'config/execution.yaml').read_text())['fee_rates']
    lines = ['# Fee assumptions of the replay (Protocol V2 included)', '',
             f"**Economic results are conditional on assumed fees.** Documentation read {doc['read_utc_date']}.", '',
             '| Category | Assumed in the frozen rule | Documented now | Recorded in config/execution.yaml on 2026-11-26 |', '|---|---:|---:|---:|']
    for ours, theirs in (('weather', 'weather'), ('pop-culture', 'culture')):
        lines.append(f"| {ours} | {RATES[ours]} | {doc['documented_taker_rate'][ours]} | {older[theirs]} |")
    lines += ['', f"* Formula: {doc['formula']}.", f"* Category mapping: {doc['category_row_for_pop_culture']}.",
              f"* An effective date is stated: {doc['effective_date_stated']}. A statement about Protocol V2 fees: {doc['protocol_v2_statement']}.",
              f"* Per market: {doc['per_market_fields']}.",
              f"* The older record of {older['weather']} is not explained. If the real rate were that one, the registered 2x stress "
              f"({2 * RATES['weather']}) would not cover it, and a positive R_W would not be a demonstrated net return.",
              '* Unchanged: the acquisition rule and its rates. Kept: 0x and 2x fees, one and two ticks worse.',
              '', 'Pages read:', '', *[f'* {u}' for u in doc['urls']]]
    return '\n'.join(lines) + '\n'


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
        ('The daily command started without any preflight', 'It makes no request without a passed preflight of the current binding', 'test_without_a_passed_compatible_preflight...'),
        ('Preflight passed with a single confirmed city and a single second book', 'All 20 cities, 40 contracts, complete windows, paired books at decision and execution', 'test_all_twenty_cities..., test_preflight_fails_without...'),
        ('A new condition of a protected event could be admitted', 'Parent event id checked after metadata, before admission', 'test_a_new_condition_of_a_protected_culture_event..., test_a_temperature_market_of_a_protected_event...'),
        ('No limit of four culture markets per event', 'Registered hash order and limit, over the whole campaign', 'test_four_markets_of_an_event..., test_the_limit_per_event_holds...'),
        ('A truncated quote window left an instant journaled like a complete one', 'Up to 20 resumable pages; otherwise journaled as partial with the markets not observed', 'test_a_window_that_cannot_be_completed..., test_a_paginated_window_resumes...'),
        ('Positions opened but not settled left R_W waiting for ever', 'Dated settlement deadline, then a result or a shortfall', 'test_a_settlement_shortfall_ends..., test_an_incomplete_settlement_pass...'),
        ('Nothing tied the replay to the frozen files', 'Committed binding checked before any request', 'test_an_incompatible_change_stops..., test_the_committed_binding_matches...'),
        ('Chain reads were uncounted, and the evaluation asked a refused endpoint again', 'One budget per run, day and campaign; a refusal is latched', 'test_a_refused_endpoint..., test_chain_reads_are_capped...'),
        ('The daily temperature listing overwrote the cached listing of VIKE-EXP-1, so its sample and the preflight sample would have vanished', 'A recorded response is never replaced', 'test_a_fresh_request_never_replaces...'),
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
        'dates, which keeps same-day correlation inside one block. Beside it, and without a p-value, the final result shows the '
        'return with blocks of 3 and 7 consecutive days. With 60 instants there are at most 9 blocks of 7 days: read them as rough.',
        '',
        '## Historical findings, preserved (exploratory, not independently demonstrated)',
        '',
        *historical(),
        '',
        '## Limits that remain',
        '',
        '* Delayed replay: no order could have been placed; fills are the first recorded book 10 minutes after the decision.',
        '* Fees are assumed; see `fee_assumption_audit.md`.',
        '* NOT FIXED, owner decision: culture discovery reads only the first 100 active listing rows of each word. Listing pages come '
        'newest end date first (observed on closed listings, assumed for active ones), so a word with more than 100 active markets '
        'can hide those ending tomorrow or in 7 days. R_C could fall short for that reason alone.',
        '* A resumed paginated window assumes the provider cursor stays valid between runs (not verified). If not, the day is missed.',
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
        'After the registration amendment REPLAY-1-A17 (any time; the quota reset of 2026-12-09 has passed):',
        '', '```', '.venv/bin/python scripts/vike_research.py preflight', '```',
        '',
        'About 25 Vike requests. It looks at both books and the rule text of new-system temperature markets from days that are not part '
        'of the study. It reads no result. You want `"passed": true` and an empty `"failures"` list. If not, the daily command refuses '
        'to start: paste the answer to Claude. A rule change needs a dated amendment before any day is collected.',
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
        '| `REPLAY BLOCKED` | no passed preflight, or a frozen file or setting differs; nothing was requested | run preflight; if it persists, tell Claude |',
        '| `"verdict": "replay"` | yesterday was processed | nothing |',
        '| `"partial": true` | some quotes of that day could not be read in full; the day is kept and marked | tell Claude if it repeats |',
        '| `RPC ... cap reached` | the blockchain reading budget of the run or day is used up | run again later |',
        '| `Polygon endpoint refused` | the blockchain endpoint said no; it is not asked again | tell Claude |',
        '| `missed_...` | that day has no usable market list (normal for 2026-12-08) | nothing |',
        '| `"stopped": ... quota` | the 400 daily requests are used up | run again after 00:00 UTC |',
        '| `"stopped": ... refused` or `BLOCKED` | a data provider said no | do not retry; tell Claude |',
        '| `"errors"` | something broke in one step | paste it to Claude; the other steps still ran |',
        '| `NOT written: no temperature market is listed yet` | run too early for that day | run again later, before 13:45 UTC |',
        '| `Temperature series left out` | a contract rule changed, or the market has no parent event yet (`parent_identity_missing`), or its list could not be shown complete (`listing_incomplete`) | nothing if only a few; tell Claude if many cities, day after day |',
        '| `NOT shown complete` (listing discovery) | for some culture words the list could not be read to the 24-hour and 7-day dates within the request budget; the day is kept and the gap is recorded | tell Claude if it repeats |',
        '| `active storage ceiling` | the data folder is within 64 MB of the 10 GB limit; nothing more is requested and nothing is deleted | tell Claude; you decide what may be freed |',
        '| `changed or removed` / `differs from the snapshot` | a frozen file was altered | stop and tell Claude |',
        '',
        '## Looking without any request',
        '', '```', '.venv/bin/python scripts/vike_research.py replay-status', '```',
        '',
        '## When the tests happen',
        '',
        'By themselves, inside the daily command, once each: R_W when the weather EM1 account has 200 positions over 30 days and they are '
        'settled; R_C when 100 new culture events are collected and resolved. That run can take up to an hour because every scored market '
        'is checked on chain, and it can take two runs. Results go to `reports/vike_replay_results/`. The money shown before then is not '
        'a result. After 5 February 2027 no new day is added; a count that was not reached is reported as a shortfall. **Run the command '
        'once on or after 7 March 2027** to close whatever is still waiting for settlements (21 March at the latest if the blockchain '
        'could not be read).',
        '',
        '## Rebuilding these reports (no request)',
        '', '```', '.venv/bin/python -m pytest -q --junitxml=reports/tests.xml', '.venv/bin/python scripts/vike_research.py readiness-report', '```',
    ]) + '\n'


def acceptance(chain: dict, t: dict, pre) -> str:
    passed = bool(pre and pre.get('schema') and pre['passed'])
    n = chain['negrisk_temperature']
    return '\n'.join([
        '# Acceptance: is the daily paper-research system ready?',
        '',
        ('**Preflight passed: ready for its first authorised daily run.**' if passed else
         '**Yes, preflight can be run now (amendment REPLAY-1-A17 is in place and the quota has reset). The daily replay may start only if it '
         'passes; the command enforces this.** See `final_listing_correction.md`.'),
        '',
        '## Verified',
        '',
        f"* Offline behaviour: {t['tests'] - t['failures'] - t['errors'] - t['skipped']} tests pass, {t['failures'] + t['errors']} fail.",
        '* Historical VIKE-EXP-1 decision table and signals reproduce their frozen hashes (network blocked).',
        '* The cached listings hold a V2 temperature market for all 20 cities on both preflight dates.',
        '* The stored quota state releases the next request once 00:00 UTC has passed.',
        f"* Protocol V2 settlement against the real chain (earlier work): {n.get('verified', 0)} neg-risk and "
        f"{chain['binary_module']['counts']['verified']} binary conditions.",
        '',
        '## Not known until preflight runs',
        '',
        '* Whether the rule text of V2 temperature markets equals the pinned legacy text. If it does not, preflight fails and a dated '
        'amendment is needed before any day is collected.',
        '* Whether both books of V2 markets are observed often enough.',
        '',
        '## Assumed',
        '',
        '* Everything listed under assumptions in `protocol_v2_verification.md`, limits in `replay_defect_audit.md` and fees in '
        '`fee_assumption_audit.md`.',
        '* The daily request need fits the 300 a day cap of the replay phase (raised from 200 by A17 because listing pages are counted). Estimated, not measured.',
        '',
        '## Not done',
        '',
        f'* No preflight, no replay, no reserved quote or outcome requested. The only requests since the registration amendments were the {(read(OUT / "listing_pagination_check.json") or {}).get("requests", 0)} of the listing check (A17).',
        '* The full daily command has NOT run on live data.',
        '* Combinatorial (module 3) markets are not supported and not admitted.',
        '* Nothing was pushed or merged. No money was spent.',
    ]) + '\n'


def final_correction(t: dict) -> str:
    """The A17 report: every number comes from a result file, the manifest or the test results."""
    check = read(OUT / 'listing_pagination_check.json')
    manifest = read(ROOT / 'config/vike_replay_binding.json')
    pre = read(OUT / 'v2_preflight.json')
    previous = manifest['superseded'][-1]
    cut = check['first_page_only_culture_words']
    live = read(OUT / 'listing_reader_live_check.json')
    edges = live['edge_group_confirmation']
    confirmed = [w for w, e in edges.items() if e.get('independent_page_same_members') or e.get('size_matches_positions')]
    biggest = max(edges.values(), key=lambda e: e['edge_group_rows'])
    return '\n'.join([
        '# Final listing correction (amendment REPLAY-1-A17)',
        '',
        f"Written {manifest['bound_utc']}, before preflight, before any replay instant and before any reserved quote or outcome was read.",
        '',
        '## What was wrong',
        '',
        f"The daily snapshot read one page of 100 listing rows per culture word. In the technical check ({check['requests']} requests, "
        f"markets route only, {check['utc_date']}) {cut['full_page_of_100']} of {cut['words']} words filled the page, and "
        f"{len(cut['full_page_not_reaching_the_24h_end_date'])} of them ({', '.join(cut['full_page_not_reaching_the_24h_end_date'])}) ended "
        'the page long before the 24-hour end date: markets that qualify were never seen.',
        '',
        'The provider documents offset pagination, but the check showed that the first page does not follow the documented tie-break among '
        'equal end dates, so a plain offset loop sees a market twice and misses another. A group of equal end dates is therefore accepted only '
        'when one page shows it between a later and an earlier end date (or at the top, or in the short page that ends the list). '
        f"Order by end date held on every page: {check['order_by_end_date_newest_first_on_every_page']}.",
        '',
        'Live check of the reader itself (`listing_reader_live_check.json`): '
        f"{len(confirmed)} of {len(edges)} groups cut by the first page's edge were read whole and confirmed by an independent page or by "
        f"the count of end-date positions; the largest was {biggest['edge_group_rows']} rows of one end date (the first page alone showed "
        f"{biggest['first_page_alone_showed']}). Complete: {sum(bool(e['complete']) for e in edges.values())} of {len(edges)}.",
        '',
        '## What changed',
        '',
        '* `listing.py`: bounded gallop and bisect to the zone, forward reading with one-row overlap, faults recorded, a request budget '
        '(60 listing requests for the culture words and 12 per word; 30 and 3 for weather), no page read twice. A group of 99 rows or more is '
        'read by the documented condition-id order and accepted only if the ids come out strictly ascending.',
        '* Weather: the same reader, zone of the target date. Not a confirmed loss today (the date sat inside the first page), but the old '
        'read could not have told.',
        '* Weather events without a parent event id are rejected; no alternative is registered.',
        '* The binding now covers every selection, dataset, model, evaluation and settlement module and its runtime dependencies, and the policy '
        f"constants of this amendment ({len(manifest['files'])} bound files). Previous fingerprint retained: `{previous['fingerprint']}`.",
        '* The 10 GB active-storage ceiling is checked by every request; nothing is deleted.',
        '* Fee stress at 5% (five times the assumed 1%) on the same acquisitions, descriptive only.',
        '* The replay daily request cap goes from 200 to 300 because listing pages are counted.',
        '',
        '## Unchanged',
        '',
        'Model coefficients, primary hypotheses, acquisition thresholds, portfolio allocation, the 14 paper accounts, the campaign dates and the '
        'evaluation requirements. The four-per-event limit, the identity exclusions and the hash orders.',
        '',
        '## Verified offline',
        '',
        f"* {t['tests'] - t['failures'] - t['errors'] - t['skipped']} tests pass, {t['failures'] + t['errors']} fail, {t['skipped']} skipped.",
        f"* New tests: {t['files'].get('test_vike_listing', 0)} for the reader against a provider that reproduces the observed quirk, "
        f"{t['files'].get('test_vike_replay_final', 0)} for discovery in the snapshot, parent identity, storage, fee stress, binding and the "
        'historical hash.',
        '* The frozen VIKE-EXP-1 decision table (hash 4d602b16...529bc) and its four signal hashes reproduce offline with the network blocked.',
        '',
        '## Not done',
        '',
        f"* Preflight: {'passed' if pre and pre.get('passed') else 'not run yet'}. No replay. No reserved quote or outcome requested.",
        '* The new reader has run against the real provider only in the technical check, not yet as part of a daily snapshot.',
    ]) + '\n'


def build() -> list:
    chain = read(OUT / 'actual_chain_verification_results.json')
    pre = read(OUT / 'v2_preflight.json')
    t = tests(ROOT / 'reports/tests.xml')
    files = {'protocol_v2_verification.md': protocol(chain), 'replay_defect_audit.md': audit(pre),
             'regression_test_results.md': test_report(t), 'daily_operational_commands.md': commands(),
             'acceptance_report.md': acceptance(chain, t, pre),
             'fee_assumption_audit.md': fees(read(OUT / 'fee_documentation_read.json')),
             'final_listing_correction.md': final_correction(t)}
    for name, text in files.items():
        assert chr(0x2014) not in text, f'long dash in {name}'
        (OUT / name).write_text(text)
    return sorted(files)
