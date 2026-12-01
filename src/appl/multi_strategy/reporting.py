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

from appl.multi_strategy import registration, runner
from appl.multi_strategy.interface import canonical_hash

OUT_NAME = 'reports/multi_strategy_economic'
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
         'portfolio': _j(out / 'portfolio_comparison.json'), 'execution': _j(out / 'strategy_execution_comparison.json'),
         'stats': _j(out / 'statistical_evaluation.json'), 'settle_status': _j(out / 'settlement_status.json'),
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
    return {'available': True, 'conditions': len(toks), 'match_derived_binary_ids': ok, 'not_match': len(toks) - ok}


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
        (14, 'Historical fee evidence', 'not obtainable', 'fees stay an assumed schedule with 0x, 1x, 2x sensitivity')]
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


def dashboard(f, tests) -> str:
    e = html.escape
    rows = rows_for_dashboard(f)
    ev = (_j(f['root'] / 'reports/v3/entry_price_analysis.json') or {}).get('a2_scenarios', {})
    a2 = (((ev.get('primary') or {}).get('economics') or {}).get('a2') or {}).get('economics') or {}
    a2x2 = ((((ev.get('fees_x2') or {}).get('economics') or {}).get('a2') or {}).get('economics') or {})
    leads = (_j(f['root'] / 'reports/v3/hypothesis_results.json') or {}).get('leads_reanalysis', {}).get('a2_fresh_events', {})
    last = f['quota'].get('last') or {}
    css = ('body{font:15px/1.5 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin:0;background:#f6f6f4;color:#1b1b1b}'
           'main{max-width:1180px;margin:0 auto;padding:28px 24px 60px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:34px 0 8px;border-top:2px solid #1b1b1b;padding-top:14px}'
           'p.sub{color:#555;margin:0 0 18px}table{border-collapse:collapse;width:100%;background:#fff;font-size:13px}th,td{border:1px solid #d9d9d4;padding:6px 8px;text-align:left;vertical-align:top}'
           'th{background:#ececE6;font-weight:600}td.n{text-align:right;font-variant-numeric:tabular-nums}.pend{color:#8a5a00;font-weight:600}.na{color:#777;font-style:italic}'
           '.banner{background:#fff4d6;border:1px solid #e2c36a;padding:12px 14px;margin:14px 0}.note{background:#fff;border:1px solid #d9d9d4;padding:10px 14px;margin:10px 0}'
           'small{color:#555}@media(prefers-color-scheme:dark){body{background:#161616;color:#eee}table,.note{background:#202020}th{background:#2a2a2a}th,td,.note{border-color:#3a3a3a}.banner{background:#3a3014;border-color:#6b5a1f}p.sub,small{color:#aaa}}')

    def cell(r, key, pct=False, money=False):
        if r['state'] == 'PENDING':
            return '<td class="pend">pending</td>'
        v = r.get(key)
        if v is None:
            return '<td class="na">unavailable</td>'
        if isinstance(v, (int,)) and not pct:
            return f'<td class="n">{v}</td>'
        return f'<td class="n">{"$" if money else ""}{fmt(v, pct=pct)}</td>'
    body = []
    body.append(f'<h1>AP Prediction Lab: multi-strategy recorded-market comparison</h1><p class="sub">Private deterministic paper research. No order, wallet or key. '
                f'Registration {e(f["reg"]["registration_hash"][:16])}. Generated {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}.</p>')
    body.append(f'<div class="banner"><b>Status: no genuine recorded-market result exists yet.</b> The provider quota is 0 of {last.get("limit", 400)} until its reset header '
                f'({e(str(last.get("reset_raw")))}, read as {RESET_UTC}). Market end dates cost one request each ({f["lookup"]["remaining"]} of {f["lookup"]["pool"]} still needed). '
                f'Cells below that read PENDING hold no number on purpose; a strategy with no acquisition shows <i>unavailable</i>, never 0%.</div>')
    body.append('<h2>3. Genuine recorded top-of-book economic evaluation (one UTC day, 2026-11-16, assumed fees)</h2>'
                '<p class="sub">Standard portfolio S1-P0-T600, $1,000. Retrospective, one day, top of book only: a measurement for shortlisting, never an income estimate.</p>')
    head = ['Strategy', 'Evidence class', 'Decisions', 'Eligible', 'Acquired', 'Settled', 'Pending', 'Gross P&amp;L', 'Net P&amp;L', 'Net / initial', 'Net / deployed', 'Utilisation (mean)',
            'Win rate', 'Mean loss', 'Top-5 profit share', 'Screen', 'Evidence limitations']
    t = ['<table><tr>' + ''.join(f'<th>{h}</th>' for h in head) + '</tr>']
    for r in rows:
        if r['state'] == 'PENDING':
            t.append(f'<tr><td><b>{e(r["id"])}</b></td><td>{e(r["evidence"])}</td><td class="pend" colspan="14">PENDING: no replay, settlement or outcome exists yet</td><td><small>{e(r["limits"])}</small></td></tr>')
            continue
        screen = '<td class="pend">pending</td>' if r['state'] == 'PENDING' else f'<td>{e(r["screen"][0])}<br><small>{e("; ".join(r["screen"][1]))}</small></td>'
        t.append(f'<tr><td><b>{e(r["id"])}</b></td><td>{e(r["evidence"])}</td>' + cell(r, 'decisions') + cell(r, 'eligible') + cell(r, 'acquired') + cell(r, 'settled') + cell(r, 'pending')
                 + cell(r, 'gross', money=True) + cell(r, 'net', money=True) + cell(r, 'net_ret', pct=True) + cell(r, 'dep_ret', pct=True) + cell(r, 'util', pct=True) + cell(r, 'win', pct=True)
                 + cell(r, 'loss', money=True) + cell(r, 'conc', pct=True) + screen + f'<td><small>{e(r["limits"])}</small></td></tr>')
    t.append('<tr><td><b>B0 market-implied</b></td><td>predictive control</td><td colspan="14" class="na">never trades; its Brier score is reported beside each C5 model</td><td></td></tr>')
    t.append('<tr><td><b>B2 cash</b></td><td>no-trade benchmark</td><td colspan="14">exactly 0.00 by construction</td><td></td></tr></table>')
    body.append(''.join(t))
    # section 1
    n_a2 = a2.get('n_positions')
    body.append('<h2>1. Historical L2 assumed-fill evidence (consumed A2 sample, trade-derived prices, assumed fills)</h2><div class="note">'
                f'EM1 on A2: {n_a2} positions, {a2.get("n_events")} events; net per dollar {fmt((a2.get("net_per_dollar") or {}).get("est"), True)} '
                f'[{fmt((a2.get("net_per_dollar") or {}).get("lo"), True)}, {fmt((a2.get("net_per_dollar") or {}).get("hi"), True)}] at base costs; '
                f'fees doubled: {fmt(((a2x2.get("net_per_dollar") or {}).get("est")), True)}. Top-5 events carry {fmt(a2.get("top5_event_profit_share"), True)} of profit. '
                'The sample is consumed: it cannot be used again for selection or validation. Not execution evidence.</div>')
    lt = ['<table><tr><th>Lead</th><th>Named side</th><th>Training-pool gap</th><th>Fresh A2 gap (aggregate, previously authorised)</th><th>A2 events</th><th>A2 p (nominal)</th></tr>']
    for name, l in (f['recon'] or {}).get('leads', {}).items():
        a = leads.get(name, {})
        lt.append(f'<tr><td>{e(name)}</td><td>{e(l["named_side"])}</td><td class="n">{l["training_pool_gap"] * 100:+.1f}c</td><td class="n">{(a.get("diff_est") or 0) * 100:+.1f}c</td>'
                  f'<td class="n">{a.get("n_events", "")}</td><td class="n">{a.get("p", "")}</td></tr>')
    body.append(''.join(lt) + '</table><small>Gap = outcome frequency minus price of the NAMED contract. Positive: the named contract won more often than priced. A gap is not an edge until it exceeds costs.</small>')
    # section 2
    body.append('<h2>2. Recorded-depth engineering demonstrations (synthetic archives)</h2><div class="note">'
                f'These tests prove the plumbing (identical observations for every strategy, separate portfolios, shared proof reuse, quota stop and resume, historical timing). '
                f'Test suite: {e(str((tests or {}).get("summary", "not run in this report")))}. Synthetic runs produce no return that is shown or counted as evidence.</div>')
    body.append('<h2>4. Independent prospective evidence</h2><div class="note">None. No frozen candidate has a prospective paper run. The first prospective evidence needs a new dataset, '
                'a new registration and a hand-started foreground observation after a shortlist exists.</div>')
    body.append(f'<h2>Universe and quota</h2><div class="note">Market lookups: {f["lookup"]["looked_up"]} of {f["lookup"]["pool"]} done. Archive tokens that do not equal the derived ordinary-binary '
                f'position ids ({f["mapping"].get("not_match")} of {f["mapping"].get("conditions")}) cannot be settled by the supported mechanism and will be excluded and counted. Event identity is unavailable from the archive: condition and '
                'slug-family clusters are reported separately and neither is called independent events.</div>')
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Multi-strategy comparison</title><style>{css}</style></head><body><main>{"".join(body)}</main></body></html>'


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
    (out / 'dashboard.html').write_text(dashboard(f, tests))
    for name, text in (('executive_report.md', executive_report(f, tests)), ('strategy_selection_rationale.md', selection_rationale(f)),
                       ('data_source_assessment.md', data_source_assessment(f)), ('operational_commands.md', operational_commands())):
        (out / name).write_text(text)
    return {'written': sorted(p.name for p in out.iterdir())}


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
    lines += ['## What was built and verified (all tested, none of it evidence)', '',
              '1. A common deterministic strategy interface. The input type has no outcome or clock field; EM1 through the interface is proven identical to the legacy path.',
              '2. Eight registered strategies and two controls run through one engine, one observation table and one outcome-blind universe, each with its own $1,000 portfolio.',
              '3. Recovered lead orientation: the gap is outcome frequency minus the price of the NAMED contract, so a positive gap means acquiring the named side. The V3 prose that said the opposite was already corrected in the V3.1 annotations; the code was never wrong.',
              '4. Frozen parameters from pre-2026-10-01 training data only; original C5 betas reused after a bit-level refit match; registration hash-verified at every stage.',
              '5. A persistent quota state that refuses to poll an exhausted endpoint, a resumable checkpointed lookup, a shared resolution-proof cache with one proof per condition applied idempotently to every portfolio, and historical capital availability kept apart from verification time.',
              '6. A Polygon access audit and settlement capacity analysis (measured and extrapolated numbers are labelled).', '',
              '## Findings that matter now', '',
              '* **The leads are calibration gaps, not acquisition rules.** No original economic rule was ever frozen for them (EM1 is the only one). The rules here are new and exploratory: ceiling = frozen training frequency minus a margin of 2 standard errors minus fee.',
              f"* **Calibrated favourite rules cannot be eligible.** With the conservative margin the FAV90 ceiling is {fc['FAV90']['ceiling_politics_rate']:.3f} against a region of {fc['FAV90']['region_lo']} to {fc['FAV90']['region_hi']}, and FAV98 {fc['FAV98']['ceiling_politics_rate']:.3f} against {fc['FAV98']['region_lo']} to {fc['FAV98']['region_hi']} (politics fee rate). A perfect training record does not make a 98 cent price attractive. Whether buying favourites pays is answered by the B1 benchmark, with breakeven frequency, loss size and tail reported.",
              '* **No low-price hypothesis was recoverable.** V1 S13 (favourite-longshot) failed 7 of 8; V2 longshot cells have negative gaps. The recollection of promising cheap contracts most plausibly traces to the reversed V3 sentence about the first-listed contract priced 30 to 40 percent. It wins LESS often than priced; the profitable orientation is the complement, which CAL60-30D already covers.',
              f"* **{f['mapping'].get('not_match')} of {f['mapping'].get('conditions')} archive conditions have token ids that are not ordinary USDC.e binary position ids** and cannot be settled by the supported mechanism; they will be excluded and counted.",
              '* **Block time is 1.5 s, not 2.1 s.** The default cursor cadence (40 blocks/min) only matches chain growth, so retrospective settlement uses provider hints or a burst scan.',
              '* **The Hugging Face v2 archive is not usable for economic evaluation:** its reported November 13 to 15 coverage lies inside the protected V2 window, and upstream data terms are not stated (see `data_source_assessment.md`).', '',
              '## Not claimed', '',
              'No profitability, income or confirmation is claimed. One day of decisions supports no significance statement and no daily, monthly or annual extrapolation. Fees are an assumed schedule, tops of book are not complete order books, and event identity is unavailable. '
              'Provider-listed archive gaps are not available, so every book carries gap_status "no_gap_detected", which is not a verification that no gap exists. Market acceptance of orders is inferred from a two-sided quote, not observed.', '',
              '## Next', '', f'After {RESET_UTC}: `.venv/bin/python scripts/multi_strategy_pilot.py run`, repeated until it reports completion (see `operational_commands.md`).',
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

# 1. THE WHOLE WORKFLOW (verify, lookup, manifest, replay, settle, compare, report). Safe to repeat.
.venv/bin/python scripts/multi_strategy_pilot.py run
```

`run` stops on its own when the provider quota is spent, prints how many lookups remain, keeps its checkpoint and exits. After the next reset
({RESET_UTC}, then every UTC midnight) run the SAME command again. Expected rhythm: day 1 about 375 market lookups; day 2 the rest plus the first settlement hints; later days more hints
until every position is settled. Nothing is replayed until the lookup is complete, and no outcome is read before the journals are frozen.

Individual stages (each resumable):
```bash
.venv/bin/python scripts/multi_strategy_pilot.py verify     # registration, frozen parameters, strategy hashes
.venv/bin/python scripts/multi_strategy_pilot.py lookup     # market end dates, checkpointed; add --max-requests N to cap
.venv/bin/python scripts/multi_strategy_pilot.py manifest   # outcome-blind universe (refuses while lookups are incomplete)
.venv/bin/python scripts/multi_strategy_pilot.py replay     # all strategies on the shared observations; freezes the journals
.venv/bin/python scripts/multi_strategy_pilot.py settle     # shared proofs, applied to every portfolio; stops on quota
.venv/bin/python scripts/multi_strategy_pilot.py compare    # financial and statistical comparison
.venv/bin/python scripts/multi_strategy_pilot.py report     # regenerate every report file and dashboard.html
open reports/multi_strategy_economic/dashboard.html
.venv/bin/python -m pytest -q                               # the full test suite
```
Requirements: `VIKE_API_KEY` and `POLYGON_RPC_URL` in `.env` (never printed). If `replay` says a journal exists, it is frozen on purpose: it is verified, never overwritten.
If a request ever fails after the reset, the stage stops after one attempt; do not loop it by hand.
Do NOT also run `scripts/em1_economic_pilot.py settle`: EM1 is part of this run with the identical registered arms, and a second settlement would spend the same provider hint requests again.
The market-metadata checkpoint `data/archive/vike/_market_lookup.jsonl` is shared by both drivers, so no lookup is ever paid twice.
'''
