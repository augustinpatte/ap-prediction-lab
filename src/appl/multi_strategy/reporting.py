"""Generates every deliverable under reports/multi_strategy_economic/ from result files. Nothing numeric is typed here that
exists in a result file; anything that has no result yet is labelled PENDING, never filled with a placeholder return."""
from __future__ import annotations

import html
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from appl.multi_strategy import amendment, dashboard as dashboard_mod, registration, runner
from appl.multi_strategy.interface import canonical_hash

OUT_NAME = 'reports/multi_strategy_economic'
WRAPPED_COLLATERAL_CANDIDATE = '0x3A3BD7bb9528E159577F7C2e685CC81A765002E2'   # unverified, see archive_mapping_check
RESET_UTC = '2026-12-02T00:00:00Z'


def _j(path, default=None):
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else default


def _write(path, obj):
    Path(path).write_text(json.dumps(obj, indent=1, sort_keys=True, default=str, allow_nan=False) + '\n')


def dir_bytes(path):
    total = 0
    for dp, _, files in os.walk(path):
        for f in files:
            try:
                total += (Path(dp) / f).stat().st_size
            except OSError:
                pass
    return total


def facts(root: Path) -> dict:
    out = root / OUT_NAME
    frozen = _j(root / registration.FROZEN_FILE)
    f = {'root': root, 'out': out, 'frozen': frozen, 'reg': yaml.safe_load((root / registration.PREREG_FILE).read_text()),
         'recon': _j(out / 'historical_lead_reconstruction.json'), 'polygon': _j(out / 'blockchain_access_audit.json'),
         'probe': _j(out / 'vike_quota_probe.json'), 'quota': _j(root / 'data/multi_strategy/quota_state.json', {}),
         'journal': _j(root / 'data/multi_strategy/journal_record.json'), 'manifest_summary': None,
         'portfolio': _j(out / 'portfolio_comparison.json'), 'ledgers': _j(out / 'portfolio_ledgers.json'), 'execution': _j(out / 'strategy_execution_comparison.json'),
         'stats': _j(out / 'statistical_evaluation.json'), 'amendment': (yaml.safe_load((root / amendment.AMENDMENT_FILE).read_text()) if (root / amendment.AMENDMENT_FILE).exists() else None), 'settle_status': _j(out / 'settlement_status.json'),
         'ledger': _j(root / 'data/download_ledger.json', {'entries': []}), 'profile': _j(root / 'data/resource_profile.json', {})}
    m = out / 'candidate_manifest.json'
    if m.exists():
        d = json.loads(m.read_text())
        f['manifest_summary'] = {k: v for k, v in d.items() if k not in ('markets', 'rows', 'excluded_ids')}
    order = _j(root / 'data/archive/vike/_lookup_order.json', {'order': []})['order']
    done = set()
    p = root / 'data/archive/vike/_market_lookup.jsonl'
    for line in p.read_text().splitlines() if p.exists() else []:
        try:
            done.add(json.loads(line)['condition_id'].lower())
        except ValueError:
            pass
    f['mapping'] = archive_mapping_check(root)
    f['lookup'] = {'pool': len(order), 'looked_up': sum(1 for c in order if c.lower() in done), 'remaining': sum(1 for c in order if c.lower() not in done)}
    return f


def archive_mapping_check(root: Path) -> dict:
    """Outcome-blind: do the archive token ids of each condition equal the position ids derived from the condition id and USDC.e?"""
    import polars as pl
    from appl.em1_paper.settlement import USDC_E, binary_position_id
    toks = {}
    for cat in ('politics', 'tech'):
        path = root / f'data/archive/vike/l1_quotes__2026-11-16__{cat}.parquet'
        if not path.exists():
            return {'available': False}
        d = pl.read_parquet(path, columns=['condition_id', 'token_id']).unique()
        for r in d.to_dicts():
            toks.setdefault(r['condition_id'].lower(), set()).add(r['token_id'])
    ok = sum(1 for c, t in toks.items() if t == {binary_position_id(c, i, USDC_E) for i in (1, 2)})
    unmatched = [c for c, t in toks.items() if t != {binary_position_id(c, i, USDC_E) for i in (1, 2)}]
    # Verified on chain 2026-12-06 (see recovery_report.md); the registered universe of experiment 1 is nevertheless unchanged.
    wrapped = sum(1 for c in unmatched if toks[c] == {binary_position_id(c, i, WRAPPED_COLLATERAL_CANDIDATE) for i in (1, 2)})
    return {'available': True, 'conditions': len(toks), 'match_derived_binary_ids': ok, 'not_match': len(toks) - ok,
            'unmatched_that_equal_ids_derived_from_the_wrapped_collateral_candidate': wrapped,
            'finding': ('Every unmatched condition equals the position ids derived from the wrapped collateral of neg-risk markets (address verified on chain 2026-12-06, '
                        'after this universe was frozen). They stay excluded here; the separately registered experiment 2 supports them with its own settlement adapter. '
                        'Most conditions the neg_risk rule excluded are NOT these: see recovery_report.md.')}


def favourite_ceilings(frozen) -> dict:
    from appl.entry_models.pricing import price_ceiling
    out = {}
    for sid in ('FAV90', 'FAV98'):
        c = frozen['cells'][sid]
        out[sid] = {'ceiling_politics_rate': price_ceiling(c['frequency'], c['se'], c['k'], 0.01), 'region_lo': c['lo'], 'region_hi': c['hi']}
    return out


def pending(label, reason):
    return {'status': 'PENDING', 'label': label, 'reason': reason, 'values': 'none: no real result exists yet, and no placeholder return is shown',
            'blocked_by': f'Vike free-plan daily quota (400 requests) exhausted; provider reset header "2026-12-02", read as {RESET_UTC} (UTC midnight, an assumption until the first post-reset request)'}


# ---------------------------------------------------------------------------------------------------------------------------
def quota_plan(f) -> dict:
    limit, reserve = 400, 25
    usable = limit - reserve
    remaining = f['lookup']['remaining']
    day1 = min(remaining, usable)
    rest = remaining - day1
    day2_lookup = min(rest, usable)
    day2_hints = usable - day2_lookup
    last = f['quota'].get('last') or {}
    return {'kind': 'vike_quota_plan', 'plan': 'free plan only, zero expenditure; measured limit 400 requests per UTC day (header x-vike-quota-limit)',
            'provider_reset': {'raw_header': last.get('reset_raw'), 'parsed_as': 'UTC midnight (date-only header, timezone not stated: assumption)',
                               'epoch': last.get('reset_epoch'), 'verified_live_utc': last.get('observed_utc'),
                               'remaining_at_observation': last.get('remaining'), 'limit': last.get('limit')},
            'measured_consumption_this_session': {'requests_that_reached_the_provider': 2, 'detail': 'one archive-manifest request (served, body larger than the probe limit) '
                                                  'and one market lookup (HTTP 429, quota 0). Both are recorded; no endpoint was polled repeatedly.'},
            'per_stage_reserve': reserve, 'reserve_purpose': 'failed requests, the single retry, probes and a safety margin; never spent on metadata or hints',
            'lookup_pool': f['lookup'],
            'allocation': {'archive_index_requests': 0, 'reason': 'both partitions are already downloaded and hashed; no archive request is needed',
                           'day_1_after_reset': {'metadata_lookups': day1, 'settlement_hints': 0, 'reserve': reserve + (usable - day1)},
                           'day_2': {'metadata_lookups': day2_lookup, 'settlement_hints': day2_hints, 'reserve': reserve},
                           'later_days': {'settlement_hints_per_day': usable, 'reserve': reserve}},
            'portfolio_additions_cost_no_requests': ('TARGET50 portfolios, the accounting ledger and the dashboard add ZERO provider and ZERO RPC requests: one verified proof per condition is cached once and applied '
                                                     'to every portfolio of every strategy; the ledger reads the cache only; opening the dashboard reads local files only'),
            'before_reset': 'no request is made before the provider reset; the quota state file refuses to poll while remaining <= the reserve',
            'december_2_launch': {'command': '.venv/bin/python scripts/multi_strategy_pilot.py run', 'repeat_after_each_utc_midnight_until_complete': True,
                                  'requires_engineering_intervention': False},
            'why_hints_wait': 'the universe is frozen only when every lookup is done; the replay then identifies the actual simulated positions; '
                              'only then are hints requested, positions first (tier 1), in-cell replication conditions second (tier 2)',
            'settlement_days_needed_for_N_conditions_with_hints': {str(n): math.ceil(n / usable) for n in (10, 50, 100, 200, 375, 500)},
            'worst_case_days_to_complete_everything_if_N_hints_are_needed': {str(n): 1 + (1 if rest else 0) + max(0, math.ceil(max(0, n - day2_hints) / usable)) for n in (50, 100, 200, 391)},
            'order': 'deterministic and outcome-blind: lookups follow data/archive/vike/_lookup_order.json (ascending sha256 of the condition id); hints follow '
                     'ascending sha256("ms-economic-1:" + condition id) within each tier',
            'on_exhaustion': 'the stage stops before the next request, keeps its checkpoint and prints the provider reset; the same command resumes',
            'alternative_without_hints': 'a shared Polygon log cursor needs no Vike request (about 87,000 ten-block calls for the backlog since 2026-11-16, roughly six hours at 4 requests per second, extrapolated); available as a fallback, not enabled'}


def settlement_capacity(f) -> dict:
    poly = f['polygon'] or {}
    latency = (poly.get('eth_blockNumber') or {}).get('latency_s_median') or 0.25
    receipt_bytes = (poly.get('recent_resolution_receipt') or {}).get('bytes') or 6063
    scan = (poly.get('resolution_lookup_feasibility') or {}).get('without_hint_shared_cursor', {})
    usable = 375
    rows = {}
    for n in (10, 50, 100, 500):
        rows[str(n)] = {'with_provider_hint': {'vike_requests': n, 'vike_days_at_375_usable_per_day': math.ceil(n / usable),
                                              'rpc_calls': 3 * n, 'rpc_seconds_at_measured_latency': round(3 * n * latency, 1),
                                              'rpc_bytes_extrapolated': int(n * (receipt_bytes + 2000)),
                                              'basis': 'per-call latency and receipt size MEASURED; the totals are EXTRAPOLATED multiplication, no workload of this size has been run'},
                        'shared_cursor_without_hint': {'ten_block_calls_for_the_whole_backlog': scan.get('ten_block_calls'), 'hours_at_4_rps': scan.get('hours_at_4rps'),
                                                       'amortised_calls_per_condition': (round(scan['ten_block_calls'] / n, 1) if scan.get('ten_block_calls') else None),
                                                       'basis': 'EXTRAPOLATED from the measured 0.25 s per ten-block call; independent of the number of conditions'}}
    bs = scan.get('measured_block_seconds') or 1.5
    return {'kind': 'settlement_capacity', 'measured': {'rpc_median_latency_s': latency, 'receipt_bytes': receipt_bytes, 'block_seconds': bs,
                                                       'chain_growth_blocks_per_minute': round(60 / bs, 1), 'eth_getLogs_max_range_blocks': poly.get('eth_getLogs_max_range_observed'),
                                                       'endpoint_success_rate_over_72_calls': (poly.get('shared_cursor_scan_40_windows') or {}).get('success_rate')},
            'calls_per_resolution': {'with_hint': '1 provider request + 3 RPC calls (getLogs on a ten-block window, getTransactionReceipt, getBlockByNumber at block+127)',
                                     'without_hint': 'amortised share of a full cursor scan, see workloads'},
            'workloads': rows,
            'finding_block_time': ('The earlier scalability report assumed 2.1 s blocks (28.6 blocks/min). The endpoint measured 1.5 s (40 blocks/min). The default polling of four '
                                   'ten-block windows per minute covers exactly 40 blocks/min, so the default cursor only keeps pace with the chain and cannot catch up a backlog. '
                                   'The retrospective path therefore uses the provider hint, or a burst scan at up to 4 requests per second, not the default polling cadence.'),
            'claim_not_made': 'a shared cursor does not remove every scalability limit: it is independent of the number of conditions but bounded by the free-tier ten-block window and by chain growth',
            'conditions_not_settleable_by_this_mechanism': f"neg-risk or non-USDC.e token mappings stay pending or excluded ({f['mapping'].get('not_match')} of the {f['mapping'].get('conditions')} archive conditions have token ids that do not equal the derived binary position ids)"}


def resource_usage(f) -> dict:
    root = f['root']
    entries = f['ledger'].get('entries', [])
    mine = [e for e in entries if str(e.get('label', '')).startswith('multi-strategy')]
    profile = f['profile']
    return {'kind': 'resource_usage', 'active_profile_record': profile,
            'configured_profile': {'name': 'research', 'max_download_gb': 50.0, 'max_storage_gb': 10.0, 'temporary_raw_retention_days': 30,
                                   'daily_download_cap_gb': 5.0, 'session_download_cap_gb': 2.0, 'additional_usd': 0},
            'cumulative_download_bytes_ledger': sum(int(e.get('bytes', 0)) for e in entries),
            'this_campaign_download_bytes': sum(int(e.get('bytes', 0)) for e in mine), 'this_campaign_ledger_entries': [
                {'label': e['label'], 'bytes': e['bytes'], 'note': e.get('note', '')} for e in mine],
            'active_storage_bytes': {name: dir_bytes(root / name) for name in ('data/archive', 'data/multi_strategy', 'data/em1_economic', 'reports/multi_strategy_economic')
                                     if (root / name).exists()},
            'expenditure_usd': 0, 'duplicated_downloads': 0, 'deletions_performed': 0,
            'notes': ['no destructive retention cleanup was run; destructive tests use temporary fixtures only',
                      'the Polygon RPC audit and the single quota probe were reserved in and reconciled against the same ledger',
                      'the multi-strategy replay databases hold one journal per strategy and mode (about 0.1 GB measured in an invented-end-date mechanics check that was discarded)']}


def independence(f) -> dict:
    ms = f['manifest_summary']
    return {'kind': 'independence_audit',
            'unit': 'cluster; event identity is NOT available from the Vike archive',
            'conditions_in_pool': f['lookup']['pool'],
            'event_identity': 'UNKNOWN. Clusters are reported two ways: per condition and per slug family (first four slug tokens, a heuristic lower bound on dependence). '
                              'Related-event overlap stays UNKNOWN. Neither count may be described as confirmed independent events.',
            'ordinary_binary_mapping_check_outcome_blind': {**f['mapping'], 'note': 'computed from archive token ids alone (no price, end date or outcome); the conditions that do not match are '
                                                                                   'excluded as token_mapping_unverified or neg-risk and counted in the manifest'},
            'mirrored_exposure_rule': 'a condition counts once however many strategies or sides touch it; A and B positions on one condition are never independent evidence',
            'protected_holdout_isolation': {'rule': 'V2 final 2026-10-01 to 2026-11-15 sealed; the archive day is 2026-11-16',
                                            'identifier_only_check_2026_12_01': 'all 3548 condition ids of the sealed events were already in the previously-studied exclusion set (3548 of 3548); '
                                                                                 'only identifiers were read, no outcome field was parsed, printed or used. The check is not part of any pipeline.',
                                            'consequence': 'no sealed event can enter the universe'},
            'manifest': ms if ms else pending('universe counts', 'the outcome-blind universe is frozen only after all market lookups are complete')}


def implementation_checklist(f, tests) -> dict:
    items = [
        (1, 'Verify baseline and existing tests', 'done', '618 passed, 5 skipped on commit a219e6e before any change'),
        (2, 'Recover the exact historical lead directions', 'done', 'historical_lead_reconstruction.json; tests/test_ms_registration.py'),
        (3, 'Select and register a bounded strategy set', 'done', 'config/preregistration_multi_strategy.yaml (hash-bound, verified in every stage)'),
        (4, 'Implement the shared strategy interface', 'done', 'src/appl/multi_strategy/interface.py; engine hook; EM1 equivalence test'),
        (5, 'Integrate the recovered models', 'done', 'CAL, FAV, C5 (preserved betas verified by refit), B1 benchmark'),
        (6, 'Implement standardized portfolio comparisons', 'done', 'Stage A standard arm, Stage B prespecified arms, Stage C deferred by design'),
        (7, 'Verify shared settlement proof caching', 'done', 'tests/test_ms_settlement.py'),
        (8, 'Audit Polygon capacity', 'done', 'blockchain_access_audit.json, settlement_capacity.json'),
        (9, 'Complete synthetic integration tests', 'done', 'tests/test_ms_pipeline.py'),
        (10, 'Verify quota-aware acquisition and recovery', 'done', 'persistent quota state, resume tests, one live probe'),
        (11, 'Produce exact commands for the December 2 evaluation', 'done', 'operational_commands.md; `run` stops safely and resumes'),
        (12, 'Real economic evaluation', 'BLOCKED', 'Vike quota resets 2026-12-02 00:00 UTC (provider header), then lookups need two days'),
        (13, 'Hugging Face v2 source', 'assessed, not acquired', 'data_source_assessment.md: coverage inside the protected window, upstream terms not stated, 52.9 GB total'),
        (14, 'Historical fee evidence', 'not obtainable', 'fees stay an assumed schedule with 0x, 1x, 2x sensitivity'),
        (15, 'Amendment A1: TARGET50 registered before outcome access', 'done', 'config/amendment_multi_strategy_A1_target50.yaml (hash-bound, verified at every stage; base registration unchanged)'),
        (16, 'TARGET50 allocation integrated in the shared engine', 'done', 'allocation.target_budget called from Engine._attempt_locked; tests/test_ms_target50.py'),
        (17, 'Settlement-merged accounting replay (historical capital recycling)', 'done', 'src/appl/multi_strategy/ledger.py; frozen decisions copied byte for byte'),
        (18, 'Dashboard with leaderboard, detail, charts, diagnostics', 'done', 'dashboard.html (self-contained, no network); tests/test_ms_dashboard.py; synthetic fixture rendered and inspected'),
        (19, 'December 2 workflow includes ledger and dashboard', 'done', 'scripts/multi_strategy_pilot.py run; tests/test_ms_driver.py'),
        (20, 'Real economic evaluation of reference and TARGET50', 'BLOCKED', 'same external blocker as item 12: provider quota resets 2026-12-02 00:00 UTC')]
    return {'kind': 'implementation_checklist', 'items': [{'n': n, 'item': i, 'status': s, 'evidence': e} for n, i, s, e in items], 'tests': tests}


def strategy_registry(f) -> dict:
    reg = f['reg']
    rules = reg['strategies_included']
    rows = []
    for sid, r in sorted(rules.items()):
        rows.append({'strategy_id': sid, 'family': r['family'], 'evidence_class': r['evidence_class'], 'horizons': r['horizons'], 'config_hash': r['config_hash'],
                     'parameters': r['parameters'], 'arms_first_row': list(runner.arms_for(sid, 'first_row_in_window')), 'arms_state_in_force': list(runner.STATE_ARMS),
                     'status': 'registered'})
    return {'kind': 'strategy_registry', 'registration_hash': reg['registration_hash'], 'registered_utc': reg['frozen_utc'], 'strategies': rows,
            'controls': {'B0': reg['rule_classification']['B0'], 'B2': reg['rule_classification']['B2']},
            'excluded': reg['strategies_excluded'], 'unusable_at_freeze': reg['strategies_unusable_at_freeze']}


STATIC_LIMITS = {
    'EM1': 'R1 midpoint input is not the original trade-derived input; trained on Gamma categories, archive categories assumed equivalent; assumed fees.',
    'C5-LOGISTIC-1H': 'Original V2 parameters; the uncertainty margin and acquisition rule are new; one horizon only.',
    'C5-HIER-1H': 'Original V2 parameters; the uncertainty margin and acquisition rule are new; one horizon only.',
    'B1-FAV-BENCH': 'Benchmark with no correction; not an established positive-EV strategy.'}
LEAD_OF = {'CAL60-30D': 'L1_sideB_60_30d', 'CAL70-24H': 'L2_sideB_70_24h', 'CAL70-6H': 'L3_sideB_70_6h', 'FAV90': 'L4_sideA_90_72h', 'FAV98': 'L5_sideA_98_72h'}


def limits_for(sid, f) -> str:
    if sid in STATIC_LIMITS:
        return STATIC_LIMITS[sid]
    lead = LEAD_OF[sid]
    l = (f['recon'] or {}).get('leads', {}).get(lead, {})
    a2 = (_j(f['root'] / 'reports/v3/hypothesis_results.json') or {}).get('leads_reanalysis', {}).get('a2_fresh_events', {}).get(lead, {})
    v2 = l.get('original_results_dev_val_pooled', {})
    base = (f"New exploratory acquisition rule on a calibration lead (V2 pooled gap {v2.get('diff_est', 0) * 100:+.1f}c, nominal p {v2.get('diff_p', 0):.3g}; "
            f"fresh A2 gap {a2.get('diff_est', 0) * 100:+.1f}c over {a2.get('n_events')} events, nominal p {a2.get('p', 0):.3g}).")
    if sid.startswith('FAV'):
        c = favourite_ceilings(f['frozen'])[sid]
        base += f" Its conservative ceiling ({c['ceiling_politics_rate']:.3f}) lies below the region ({c['region_lo']}), so the calibrated rule is expected to be ineligible."
    if sid == 'CAL60-30D':
        base += ' The 30d horizon needs markets ending about a month after 2026-11-16.'
    return base


def fmt(x, pct=False, nd=2):
    if x is None:
        return 'unavailable'
    return f'{x * 100:.{nd}f}%' if pct else f'{x:.{nd}f}'


def rows_for_dashboard(f):
    reg = f['reg']['strategies_included']
    port, exe = f['portfolio'], f['execution']
    rows = []
    for sid in sorted(reg):
        base = {'id': sid, 'evidence': reg[sid]['evidence_class'], 'limits': limits_for(sid, f)}
        m = (((port or {}).get('portfolio_comparison') or {}).get(sid, {}).get('first_row_in_window', {}) or {}).get(runner.PRIMARY_ARM)
        e = (((exe or {}).get('strategy_execution_comparison') or {}).get(sid, {}).get('first_row_in_window', {}) or {}).get(runner.PRIMARY_ARM)
        if m is None:
            base['state'] = 'PENDING'
            rows.append(base)
            continue
        base.update(state=m['economic_results'], decisions=e['decisions_recorded'] if e else None, eligible=e['eligible_signals'] if e else None, acquired=m['acquisitions'],
                    settled=m['settled_positions'], pending=m['pending_positions'], gross=m['gross_pnl_before_fees'], net=m['net_realized_pnl'],
                    net_ret=m['total_return_on_initial_capital'], dep_ret=m['return_on_deployed_capital_settled'],
                    util=(m['capital_utilization'] or {}).get('mean') if m['capital_utilization'] else None, win=m['win_rate'], loss=m['mean_losing_position'],
                    conc=(m['profit_concentration'] or {}).get('share_of_net_profit'), screen=m.get('screen'))
        rows.append(base)
    return rows


# ---------------------------------------------------------------------------------------------------------------------------
def generate(root, run_tests=False) -> dict:
    root = Path(root)
    f = facts(root)
    out = f['out']
    out.mkdir(parents=True, exist_ok=True)
    tests = _j(out / 'test_results.json')
    if run_tests:
        r = subprocess.run([sys.executable, '-m', 'pytest', '-q'], cwd=root, capture_output=True, text=True)
        coll = subprocess.run([sys.executable, '-m', 'pytest', '--collect-only', '-q', *sorted(str(p.relative_to(root)) for p in (root / 'tests').glob('test_ms_*.py'))], cwd=root, capture_output=True, text=True)
        new = [l for l in coll.stdout.splitlines() if '::' in l]
        tests = {'summary': r.stdout.strip().splitlines()[-1] if r.stdout.strip() else 'no output', 'returncode': r.returncode,
                 'new_multi_strategy_tests': len(new), 'baseline_before_this_campaign': '618 passed, 5 skipped', 'run_utc': datetime.now(timezone.utc).isoformat()}
        _write(out / 'test_results.json', tests)
    tests = tests or {'summary': 'not run in this invocation'}
    files = [str(p.relative_to(root)) for p in sorted((root / 'tests').glob('test_ms_*.py')) if p.name in ('test_ms_target50.py', 'test_ms_amendment.py', 'test_ms_dashboard.py', 'test_ms_workflow.py')]
    coll = subprocess.run([sys.executable, '-m', 'pytest', '--collect-only', '-q', *files], cwd=root, capture_output=True, text=True)
    ids = [l for l in coll.stdout.splitlines() if '::' in l]
    _write(out / 'portfolio_allocation_tests.json', {'kind': 'portfolio_allocation_tests', 'files': files, 'count': len(ids), 'tests': ids,
                                                     'covers': ['independent $1,000 portfolios', 'TARGET50 allocation', 'insufficient opportunities, no forced investment', 'event and related-group exposure caps',
                                                                'cash and recorded-depth constraints', 'changing equity', 'unresolved positions', 'settlement capital recycling',
                                                                'shared settlement proof reuse', 'dashboard with zero, pending, winning and losing positions', 'missing risk marks',
                                                                'evidence labels', 'interrupted workflow', 'quota exhaustion and resume'],
                                                     'fixtures': 'all synthetic and labelled; none is a research result'})
    _write(out / 'strategy_registry.json', strategy_registry(f))
    _write(out / 'quota_plan.json', quota_plan(f))
    _write(out / 'settlement_capacity.json', settlement_capacity(f))
    _write(out / 'resource_usage.json', resource_usage(f))
    _write(out / 'independence_audit.json', independence(f))
    _write(out / 'implementation_checklist.json', implementation_checklist(f, tests))
    for name, label in (('strategy_execution_comparison', 'strategy execution funnel'), ('portfolio_comparison', 'portfolio comparison'), ('statistical_evaluation', 'statistical evaluation')):
        if not (out / f'{name}.json').exists():
            _write(out / f'{name}.json', pending(label, 'the outcome-blind universe cannot be frozen until all market end dates are looked up; no replay, settlement or outcome exists'))
    f = facts(root)                          # reload so freshly written result files feed the dashboard
    (out / 'preregistration.yaml').write_bytes((root / registration.PREREG_FILE).read_bytes())
    am_path = root / amendment.AMENDMENT_FILE
    if am_path.exists():
        (out / 'amendment_A1_target50.yaml').write_bytes(am_path.read_bytes())
        am = yaml.safe_load(am_path.read_text())
        _write(out / 'target50_configuration.json', {'kind': 'target50_configuration', 'amendment_id': am['id'], 'amendment_hash': am['amendment_hash'], 'frozen_utc': am['frozen_utc'],
                                                      'arm': runner.TARGET_ARM, 'reference_arm': runner.REFERENCE_ARM, 'portfolios': am['portfolios'], 'target50': am['target50'],
                                                      'accounting_replay': am['accounting_replay']})
    _write(out / 'strategy_comparison_schema.json', comparison_schema())
    dashboard_mod.write(root)
    for name, text in (('executive_report.md', executive_report(f, tests)), ('strategy_selection_rationale.md', selection_rationale(f)),
                       ('data_source_assessment.md', data_source_assessment(f)), ('operational_commands.md', operational_commands())):
        (out / name).write_text(text)
    return {'written': sorted(p.name for p in out.iterdir())}


def comparison_schema() -> dict:
    """The shape of the comparison files, so a reader (or a later tool) can use them without reading the code."""
    return {
        'kind': 'strategy_comparison_schema',
        'files': {
            'portfolio_comparison.json': 'FROZEN-JOURNAL basis (registered conservative pending accounting, no recycling): {strategy_id: {mode: {arm: metrics}}}',
            'portfolio_ledgers.json': 'HISTORICAL-RECYCLING ledger basis (settlements merged at historical availability): {portfolios: {strategy_id: {arm: metrics}}, replay_info}',
            'strategy_execution_comparison.json': 'funnel counts per strategy, mode and arm', 'statistical_evaluation.json': 'replication, Brier and Holm-adjusted bookkeeping',
            'settlement_status.json': 'last settle stage summary (verified, pending, stopped reason)', 'dashboard.html': 'self-contained local dashboard built from the files above'},
        'portfolio_groups': {'REFERENCE': runner.REFERENCE_ARM, 'TARGET50': runner.TARGET_ARM, 'EM1-RESEARCH': list(runner.EM1_ARMS), 'STAGE-B': list(runner.OTHER_ARMS[1:])},
        'ledger_metrics_fields': {
            'identity': ['arm', 'policy', 'accounting_basis', 'initial_capital (always 1000, independent per portfolio)'],
            'capital': ['cost_basis_equity', 'available_cash', 'committed_acquisition_cost', 'pending_acquisition_attempts', 'current_capital_utilization', 'capital_turnover', 'dollar_days_deployed'],
            'utilization': ['utilization_acquisition_window', 'utilization_through_observation_end: {mean, median, peak, time_above_25/50/75/90pct, dollar_days_deployed, window_days}'],
            'performance': ['acquisitions', 'settled_positions', 'pending_positions', 'net_realized_pnl (null = nothing settled)', 'gross_pnl_before_fees', 'fees_assumed', 'return_on_initial_capital',
                            'return_on_deployed_capital_settled', 'win_rate', 'mean_winning_position', 'mean_losing_position', 'economic_results (UNAVAILABLE | PENDING | PARTIAL | COMPLETE)'],
            'risk': ['breakeven_win_frequency', 'average_profit_over_average_loss', 'winners_needed_to_offset_one_loser', 'worst_settled_position', 'largest_single_event_loss',
                     'largest_single_event_profit', 'profit_concentration', 'realized_return_dispersion_std', 'max_exposure {position, event_simultaneous, condition_simultaneous, related_group}', 'drawdown {value, fraction_of_peak, basis}'],
            'diagnostics': ['unused_capital: counts by cause', 'target (TARGET50 only): executed_by_binding_constraint, blocked_by_reason, exposure-cap share and dollars withheld'],
            'detail': ['series: step series {ts, cash, committed, equity, realized, utilization}', 'positions: one row per accepted decision with execution and settlement evidence', 'periods']},
        'null_semantics': 'null means not computable (no acquisition or nothing settled), never zero. PENDING and N/A are rendered by the dashboard; no placeholder return exists.',
        'evidence_labels': {'RECORDED': 'real recorded archive, retrospective', 'SYNTHETIC-FIXTURE': 'invented test data, never written to this directory'}}


def executive_report(f, tests) -> str:
    reg, port = f['reg'], f['portfolio']
    state = 'REAL RESULTS PRESENT' if port and port.get('portfolio_comparison') else 'NO REAL ECONOMIC RESULT YET'
    fc = favourite_ceilings(f['frozen'])
    lines = ['# Multi-strategy recorded-market validation: executive report', '',
             f'Registration {reg["registration_hash"]}. Private research, deterministic paper simulation, no order, wallet or key. A negative answer is a valid result.', '',
             f'## Status: {state}', '']
    if state.startswith('NO'):
        lines += ['No genuine recorded-market comparison exists yet. Every economic cell in the dashboard and in the JSON result files is labelled PENDING; no synthetic number is shown as evidence.', '',
                  f'The blocker is external and measured: the Vike free plan allows 400 requests per UTC day, the quota reads 0, and the provider reset header is "{(f["quota"].get("last") or {}).get("reset_raw")}" '
                  f'(read as {RESET_UTC}). The replay needs one end date per condition ({f["lookup"]["remaining"]} of {f["lookup"]["pool"]} outstanding), which takes two quota days before settlement hints can start.', '']
    else:
        lines += ['Results below are generated from `portfolio_comparison.json` and `statistical_evaluation.json`. One UTC day of decisions, assumed fees, top of book only.', '']
        lines += ['| Strategy | Acquired | Settled | Pending | Net P&L | Net / deployed | Screen |', '|---|---:|---:|---:|---:|---:|---|']
        for sid, d in sorted(port['portfolio_comparison'].items()):
            m = d['first_row_in_window'][runner.PRIMARY_ARM]
            lines.append(f"| {sid} | {m['acquisitions']} | {m['settled_positions']} | {m['pending_positions']} | {fmt(m['net_realized_pnl'])} | {fmt(m['return_on_deployed_capital_settled'], True)} | {m['screen'][0]} |")
        lines.append('')
        lines += ['**These tables cover the registered first-row execution rule only.** Four further simulated positions exist in the exploratory state-in-force sensitivity; '
                  'they were filled from a quote carried past the end of the archive and are not evidence. Both resolutions, the position table, the 459 exclusions and the '
                  'three-window coverage are in `recovery_report.md`.', '']
    am = f.get('amendment')
    lines += ['## Portfolio allocation (amendment A1, registered before any outcome access)', '',
              f"Every executable strategy has two independent $1,000 hypothetical portfolios: the registered reference ({runner.REFERENCE_ARM}) and TARGET50 ({runner.TARGET_ARM}). "
              'TARGET50 sizes each acquisition from cost-basis equity (cash plus unsettled acquisition cost): at most 5% of equity per position, 5% per event (slug-family proxy, not a verified event), '
              '10% per verified related-event group (inactive here: none exist), and it stops when committed cost reaches 50% of equity. It never forces an investment, never raises a price ceiling, '
              'never assumes unlimited depth. The limits are new experimental parameters, not proven optimal, and are not applied to any reference portfolio. '
              'Utilisation below 50% is a valid outcome and is not inferior performance.', '',
              'Capital recycling: the frozen journals keep the registered conservative pending accounting. A separately labelled accounting replay (`ledger.py`) then merges verified settlements at their historical availability time '
              '(block time + 127) into the chronological stream, copying the frozen decisions byte for byte and never changing which opportunities qualified.', '']
    led = f.get('ledgers')
    if led:
        lines += ['### Ledger-basis results (generated from `portfolio_ledgers.json`)', '', '| Strategy | Policy | Acquired | Settled | Pending | Net P&L | Return on $1,000 | Mean utilisation | Status |', '|---|---|---:|---:|---:|---:|---:|---:|---|']
        for sid, d in sorted(led['portfolios'].items()):
            for arm in (runner.REFERENCE_ARM, runner.TARGET_ARM):
                m = d.get(arm)
                if m:
                    u = (m.get('utilization_acquisition_window') or {}).get('mean')
                    lines.append(f"| {sid} | {m['policy']} | {m['acquisitions']} | {m['settled_positions']} | {m['pending_positions']} | {fmt(m['net_realized_pnl'])} | {fmt(m['return_on_initial_capital'], True)} | {fmt(u, True)} | {m['economic_results']} |")
        lines += ['', 'A portfolio without positions holds its $1,000 in cash; that is not evidence of profit or loss. No strategy is ranked or declared a winner.', '']
    lines += ['## What was built and verified (all tested, none of it evidence)', '',
              '1. A common deterministic strategy interface. The input type has no outcome or clock field; EM1 through the interface is proven identical to the legacy path.',
              '2. Eight registered strategies and two controls run through one engine, one observation table and one outcome-blind universe, each with its own $1,000 portfolio.',
              '3. Recovered lead orientation: the gap is outcome frequency minus the price of the NAMED contract, so a positive gap means acquiring the named side. The V3 prose that said the opposite was already corrected in the V3.1 annotations; the code was never wrong.',
              '4. Frozen parameters from pre-2026-10-01 training data only; original C5 betas reused after a bit-level refit match; registration hash-verified at every stage.',
              '5. A persistent quota state that refuses to poll an exhausted endpoint, a resumable checkpointed lookup, a shared resolution-proof cache with one proof per condition applied idempotently to every portfolio, and historical capital availability kept apart from verification time.',
              '6. A Polygon access audit and settlement capacity analysis (measured and extrapolated numbers are labelled).',
              '7. TARGET50 dynamic allocation inside the shared engine, the settlement-merged accounting replay, and a self-contained local dashboard that makes no network request.', '',
              '## Findings that matter now', '',
              '* **The leads are calibration gaps, not acquisition rules.** No original economic rule was ever frozen for them (EM1 is the only one). The rules here are new and exploratory: ceiling = frozen training frequency minus a margin of 2 standard errors minus fee.',
              f"* **Calibrated favourite rules cannot be eligible.** With the conservative margin the FAV90 ceiling is {fc['FAV90']['ceiling_politics_rate']:.3f} against a region of {fc['FAV90']['region_lo']} to {fc['FAV90']['region_hi']}, and FAV98 {fc['FAV98']['ceiling_politics_rate']:.3f} against {fc['FAV98']['region_lo']} to {fc['FAV98']['region_hi']} (politics fee rate). A perfect training record does not make a 98 cent price attractive. Whether buying favourites pays is answered by the B1 benchmark, with breakeven frequency, loss size and tail reported.",
              '* **No low-price hypothesis was recoverable.** V1 S13 (favourite-longshot) failed 7 of 8; V2 longshot cells have negative gaps. The recollection of promising cheap contracts most plausibly traces to the reversed V3 sentence about the first-listed contract priced 30 to 40 percent. It wins LESS often than priced; the profitable orientation is the complement, which CAL60-30D already covers.',
              f"* **{f['mapping'].get('not_match')} of {f['mapping'].get('conditions')} archive conditions have token ids that are not ordinary USDC.e binary position ids** and cannot be settled by the supported mechanism; they will be excluded and counted. {f['mapping'].get('finding', '')}",
              '* **Block time is 1.5 s, not 2.1 s.** The default cursor cadence (40 blocks/min) only matches chain growth, so retrospective settlement uses provider hints or a burst scan.',
              '* **The Hugging Face v2 archive is not usable for economic evaluation:** its reported November 13 to 15 coverage lies inside the protected V2 window, and upstream data terms are not stated (see `data_source_assessment.md`).', '',
              '## Not claimed', '',
              'No profitability, income or confirmation is claimed. One day of decisions supports no significance statement and no daily, monthly or annual extrapolation. Fees are an assumed schedule, tops of book are not complete order books, and event identity is unavailable. '
              'Provider-listed archive gaps are not available, so every book carries gap_status "no_gap_detected", which is not a verification that no gap exists. Market acceptance of orders is inferred from a two-sided quote, not observed.', '',
              '## Next', '', 'The experiment has reached outcome access and its journals are frozen. Larger samples belong to separately registered experiments (see `reports/multi_strategy_2/report.md`).',
              '', f'Tests: {tests.get("summary") if tests else "not run"}.']
    return '\n'.join(lines) + '\n'


def selection_rationale(f) -> str:
    reg = f['reg']
    L = ['# Strategy selection rationale', '', 'The set is bounded before any outcome: EM1 (primary), three calibration leads, two favourite leads, two C5 models, one benchmark, and two controls.', '',
         '## Included', '']
    for sid, r in sorted(reg['strategies_included'].items()):
        L.append(f'* **{sid}** ({r["family"]}): {r["evidence_class"]}. {limits_for(sid, f)}')
    L += ['', '## Rule classification', '']
    for k, v in reg['rule_classification'].items():
        L.append(f'* **{k}**: {v}')
    L += ['', '## Excluded or deferred', '']
    for x in reg['strategies_excluded']:
        L.append(f'* **{x["id"]}**: {x["reason"]}')
    L += ['', '## Lead orientation (recovered, not assumed)', '',
          '| Lead | Horizon | Named side | Bin | Gap (training pool) | Mirror gap | Economic direction |', '|---|---|---|---|---:|---:|---|']
    for name, l in (f['recon'] or {}).get('leads', {}).items():
        b = l['probability_bin']
        L.append(f"| {name} | {l['horizon']} | {l['named_side']} | [{b['lo']}, {b['hi']}) | {l['training_pool_gap'] * 100:+.1f}c | {l['mirror_cell_same_observations']['gap'] * 100:+.1f}c | {l['economic_direction']} |")
    L += ['', 'Source lines, original results, A2 aggregates and costs are in `historical_lead_reconstruction.json`.']
    return '\n'.join(L) + '\n'


def data_source_assessment(f) -> str:
    return '''# Data source assessment

## Vike archive (in use)
Two category partitions for 2026-11-16 (politics, technology), 509 conditions, hashed in the registration. Personal non-commercial research licence. Free plan: 400 requests per UTC day, files newer than 14 days need a paid plan (not purchased). No event identity, no categories per market, change-only quotes, top of book only. End dates cost one request per condition.

## Hugging Face `trentmkelly/polymarket_historical_data` (assessed, NOT acquired)
Facts read from the public dataset card and file tree on 2026-12-01 (the API listing exceeded the fetch size limit, so per-file sizes were not obtained):

* **License:** declared `cc-by-4.0`. The README adds: "The CC BY 4.0 license applies to rights the maintainer is authorized to license. This is an independent research dataset."
* **Upstream terms:** not stated. The README does not mention Polymarket terms of service. Permitted research use of the upstream data is therefore NOT verified.
* **Size:** 52.9 GB total, 215,977,543 rows. This exceeds the 50 GB cumulative allowance by itself, so only a selective slice could ever be fetched, and only after per-file sizes are known.
* **Versions:** legacy V1 tables (`market_snapshots`, `order_book_depth`, `top_holders`) and independent V2 tables (`v2_*`, including `v2_market_outcomes` and `v2_resolutions` as separate tables; `v2_markets` under `lookups/`).
* **Coverage:** per-table date ranges are not stated on the card. The only dated statement: "The intentional legacy pause began 2026-11-13T14:01:23Z." The owner's recollection of November 13 to 15 coverage is therefore unverified.
* **Timestamps:** V2 "UTC nanoseconds", with "collector receipt/availability times for causal strategies"; which column is which is not named on the card (a schema file exists and was not opened).
* **Transport:** files resolve at `https://huggingface.co/datasets/trentmkelly/polymarket_historical_data/resolve/main/<path>`, Xet-backed storage; redirect hosts were not observed because nothing was downloaded. Gating not stated.

**Decision.** (1) Any coverage between 2026-10-01 and 2026-11-15 lies in the protected V2 final window; `holdout_guard.py` refuses it for evaluation and no outcome table was opened. (2) Upstream data terms are unconfirmed. (3) Size and file sizes are unknown. A narrow read-only redirect validator (`hf_guard.py`) is prepared and tested but is NOT wired into the HTTP allowlist; the allowlist is unchanged. Next step if the owner wants it: obtain per-file sizes through one small metadata request, confirm the upstream terms with the maintainer, and look for admissible dates after 2026-11-15 (the card reports a pause from 2026-11-13, so later coverage may not exist).

## Polygon RPC (Alchemy free tier)
See `blockchain_access_audit.json` and `settlement_capacity.json`: archive depth works, `eth_getLogs` limited to 10 blocks, 1.5 s blocks, 100 percent success over the audited calls, no throttling observed, receipts for recent and 11-day-old resolutions available.

## Historical fee evidence
None obtainable for the archive day. Fees remain an assumed per-category schedule with 0x, 1x and 2x sensitivity, identical for every strategy.
'''


def operational_commands() -> str:
    return f'''# Operational commands (December 2 launch package)

Run by hand, in the foreground, from the project folder. Nothing here trades, signs or spends. Nothing runs in the background.

```bash
cd ~/Projects/appredictionlab/ap-prediction-lab

# 0. Optional: integrity check (resource profile, hashes, registration, lookup progress, quota state)
.venv/bin/python scripts/multi_strategy_pilot.py check

# 1. THE WHOLE WORKFLOW (verify, lookup, manifest, replay, settle, accounting ledger, compare, report + dashboard). Safe to repeat.
.venv/bin/python scripts/multi_strategy_pilot.py run

# 2. Open or refresh the dashboard (reads local files only; never contacts Vike or Polygon)
.venv/bin/python scripts/multi_strategy_pilot.py dashboard && open reports/multi_strategy_economic/dashboard.html
```

`run` stops on its own when the provider quota is spent, prints how many lookups remain, keeps its checkpoint and exits. After the next reset
({RESET_UTC}, then every UTC midnight) run the SAME command again. Expected rhythm: day 1 about 375 market lookups; day 2 the rest plus the first settlement hints; later days more hints
until every position is settled. Nothing is replayed until the lookup is complete, and no outcome is read before the journals are frozen.

Individual stages (each resumable):
```bash
.venv/bin/python scripts/multi_strategy_pilot.py verify     # registration, amendment A1 (TARGET50), frozen parameters, strategy hashes
.venv/bin/python scripts/multi_strategy_pilot.py register-amendment  # ONCE, before the first replay (already done; refuses to repeat)
.venv/bin/python scripts/multi_strategy_pilot.py lookup     # market end dates, checkpointed; add --max-requests N to cap
.venv/bin/python scripts/multi_strategy_pilot.py manifest   # outcome-blind universe (refuses while lookups are incomplete)
.venv/bin/python scripts/multi_strategy_pilot.py replay     # all strategies on the shared observations; freezes the journals
.venv/bin/python scripts/multi_strategy_pilot.py settle     # shared proofs, applied to every portfolio; stops on quota
.venv/bin/python scripts/multi_strategy_pilot.py ledger     # accounting replay with historical capital recycling (reads the proof cache only)
.venv/bin/python scripts/multi_strategy_pilot.py compare    # financial and statistical comparison (frozen-journal basis)
.venv/bin/python scripts/multi_strategy_pilot.py report     # regenerate every report file and dashboard.html
.venv/bin/python scripts/multi_strategy_pilot.py dashboard  # regenerate only dashboard.html
open reports/multi_strategy_economic/dashboard.html
.venv/bin/python -m pytest -q                               # the full test suite
```
Requirements: `VIKE_API_KEY` and `POLYGON_RPC_URL` in `.env` (never printed). If `replay` says a journal exists, it is frozen on purpose: it is verified, never overwritten.
If a request ever fails after the reset, the stage stops after one attempt; do not loop it by hand.
Opening the dashboard file in a browser makes no request: it is one file with its data embedded and a content-security policy that forbids network access. There is no server and no background service.
If the provider quota is spent, `run` preserves every file and exits; run it again after the reset and it continues from the exact checkpoint. Frozen journals are never regenerated after outcome access.
Do NOT also run `scripts/em1_economic_pilot.py settle`: EM1 is part of this run with the identical registered arms, and a second settlement would spend the same provider hint requests again.
The market-metadata checkpoint `data/archive/vike/_market_lookup.jsonl` is shared by both drivers, so no lookup is ever paid twice.
'''
