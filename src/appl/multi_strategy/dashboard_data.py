"""Assembles the dashboard dataset from persisted local research files ONLY. No network, no model, no placeholder number.

A value that does not exist is None and is rendered PENDING or N/A. `data_kind` is 'RECORDED' for the real research state and
'SYNTHETIC-FIXTURE' for a clearly labelled test fixture; a fixture can never be written to the results directory by this module.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from appl.em1_paper.engine import RATES
from appl.entry_models.pricing import price_ceiling
from appl.multi_strategy import amendment, inventory, registration, runner

OUT_NAME = 'reports/multi_strategy_economic'
ARCHIVE_DAY = '2026-11-16'     # the registered archive day (config/preregistration_multi_strategy.yaml, data.archive.layout)
GROUPS = (('REFERENCE', 'Reference portfolios'), ('TARGET50', 'TARGET50 portfolios'), ('EM1-RESEARCH', 'EM1 research configurations'),
          ('STAGE-B', 'Prespecified variants (other strategies)'))
STAGES = ('Metadata acquisition', 'Candidate manifest', 'Strategy evaluation', 'Decision journal verification', 'Settlement verification', 'Financial reporting')
EVIDENCE = 'RETROSPECTIVE recorded top-of-book comparison (one UTC day, assumed fees). Hypothetical paper simulation. Screening only: not prospective, not confirmation, not an income estimate.'

DESCRIPTIONS = {
    'EM1': {'title': 'EM1 frozen continuous recalibration',
            'math': 'A frozen model maps the reference probability p (midpoint of the first outcome) and the category to a calibrated probability p_hat with standard error se, per horizon. Both sides are assessed: side A with p_hat, side B with 1 - p_hat.',
            'rule': 'Acquire the eligible side with the highest edge when its recorded ask is at or below its price ceiling and half the quoted spread is at most one cent.',
            'region': 'Horizon-specific valid range of the frozen model; outside it the rule does not apply.',
            'side': 'Whichever side has an ask at or below its own ceiling; the larger expected value wins.'},
    'CAL': {'title': 'Calibration-gap hypothesis',
            'math': 'A historical cell says the NAMED contract wins more often than its price implies. The probability used is the frozen training-pool outcome frequency of that cell, reduced by k = 2 standard errors.',
            'rule': 'Acquire the named side only when its reference price lies inside the registered region at the registered horizon and its recorded ask is at or below the ceiling.',
            'side': 'Always the named side of the cell (the positive-gap side). The other side is never bought.'},
    'FAV': {'title': 'Favourite-region calibration rule',
            'math': 'Same construction as the CAL cells for the favourite regions: frozen frequency minus k = 2 standard errors, then the largest price at which expected value after fees is non-negative.',
            'rule': 'Acquire the named favourite only when its price lies in the region at 72h and its ask is at or below the ceiling.',
            'side': 'Always the named favourite.'},
    'C5': {'title': 'V2 C5 recalibration (1h)',
           'math': 'The original V2 recalibration model (parameters preserved) maps the logit of the reference probability to a calibrated probability; a delta-method standard error gives the uncertainty margin.',
           'rule': 'At 1h, acquire the eligible side whose ask is at or below its ceiling (probability minus one standard error, after fees).',
           'side': 'Whichever side clears its ceiling with the larger expected value.'},
    'CONTROL': {'title': 'B1 favourite benchmark',
                'math': 'No statistical correction: the probability is the market-implied one. A benchmark that measures what buying favourites at the quoted ask returns, not an edge.',
                'rule': 'At 72h, buy the favoured outcome if its price lies in [0.85, 1.0) and its ask is at most 0.99.',
                'side': 'The outcome with reference price at least 0.5.'}}
PRICE_CEILING_TEXT = ('Ceiling c: the largest ask a with v - a - fee(a) >= 0, where v = probability - k*se and fee(a) = rate * a * (1 - a) '
                      '(politics 0.01, tech 0.05). If v <= 0 no ceiling exists and the rule refuses. The spread is not part of the ceiling.')
ALLOCATION_TEXT = {
    'REFERENCE': 'Reference: 1 percent of INITIAL capital per position, event cap 5 percent of initial capital, no policy beyond cash. Unchanged and registered.',
    'TARGET50': 'TARGET50: cost-basis equity E = cash + unsettled acquisition cost. Position cost (fees included) <= 5% of E; committed cost per event (slug-family proxy) <= 5% of E; '
                'per verified related-event group <= 10% of E (inactive here: no verified groups); stop when committed reaches 50% of E. Depth under the ceiling and cash always bind. '
                'Never forced; never above the ceiling.',
    'EM1-RESEARCH': 'EM1 research configuration registered with the EM1 pilot (allocation S1/S2/S5/S10 x policy P0/P1/P2R/P2/PC x latency T300/T600).',
    'STAGE-B': 'Prespecified secondary variant (T300 latency, P2R event rule, PC cash reservation); never used to choose a winner.'}


def _j(path, default=None):
    p = Path(path)
    return json.loads(p.read_text()) if p.exists() else default


def _family(sid):
    return 'EM1' if sid == 'EM1' else 'CAL' if sid.startswith('CAL') else 'FAV' if sid.startswith('FAV') else 'C5' if sid.startswith('C5') else 'CONTROL'


def describe(sid, reg, frozen):
    rule = reg['strategies_included'][sid]
    d = dict(DESCRIPTIONS[_family(sid)])
    params = rule['parameters']
    d['id'], d['family'], d['evidence_class'], d['horizons'], d['config_hash'] = sid, rule['family'], rule['evidence_class'], rule['horizons'], rule['config_hash']
    d['parameters'] = {k: v for k, v in params.items() if k not in ('beta', 'cats')}
    d['price_ceiling'] = PRICE_CEILING_TEXT
    if sid in frozen['cells']:
        c = frozen['cells'][sid]
        d['region'] = f"Named side {c['side']} with reference price in [{c['lo']}, {c['hi']}) at {c['horizon']}"
        d['horizon'] = c['horizon']
        ceilings = {cat: price_ceiling(c['frequency'], c['se'], c['k'], RATES[cat]) for cat in ('politics', 'tech')}
        d['frozen_estimate'] = {'frequency': c['frequency'], 'se': c['se'], 'k': c['k'], 'training_clusters': c['n_clusters']}
        d['ceilings_by_category'] = ceilings
        if sid.startswith('FAV'):
            lo = c['lo']
            reachable = any(v is not None and v >= lo for v in ceilings.values())
            d['reachability'] = ('The conservative ceiling (' + ', '.join(f"{k} {v:.3f}" for k, v in ceilings.items() if v is not None) + f') lies below the region start {lo}: '
                                 'by construction the rule cannot qualify. Zero positions is the expected, economically meaningful result; the rule is not forced.') if not reachable else 'ceiling reaches the region'
    else:
        d['horizon'] = ', '.join(rule['horizons'])
        d.setdefault('region', 'See parameters (frozen model range)' if sid == 'EM1' else 'See parameters')
    return d


def _stage_status(root, out, lookup, manifest_sum, ledgers, settle_status, journal):
    stages = []
    pool, done = lookup['pool'], lookup['looked_up']
    stages.append({'label': STAGES[0], 'status': 'COMPLETE' if pool and not lookup['remaining'] else ('IN PROGRESS' if done else 'NOT STARTED'),
                   'pct': (done / pool) if pool else None, 'detail': f'{done} of {pool} market lookups (one provider request each)'})
    stages.append({'label': STAGES[1], 'status': 'COMPLETE' if manifest_sum else 'PENDING', 'pct': 1. if manifest_sum else 0.,
                   'detail': (f"{manifest_sum['markets_eligible']} eligible conditions, {manifest_sum['candidate_decisions']} candidate decisions" if manifest_sum
                              else 'built only after every lookup is complete')})
    stages.append({'label': STAGES[2], 'status': 'COMPLETE' if journal else 'PENDING', 'pct': 1. if journal else 0.,
                   'detail': 'every registered strategy replayed over the shared observations' if journal else 'runs after the manifest'})
    jv = bool(ledgers and ledgers.get('journals_verified_unchanged_utc'))
    stages.append({'label': STAGES[3], 'status': 'COMPLETE' if jv else ('FROZEN, NOT RE-VERIFIED' if journal else 'PENDING'), 'pct': 1. if jv else (.5 if journal else 0.),
                   'detail': 'digests recorded before any outcome; re-verified unchanged before outcomes are read' if journal else 'journals are frozen after evaluation'})
    pend = None
    if ledgers:
        pend = sum(m['pending_positions'] for d in ledgers['portfolios'].values() for a, m in d.items() if a in (runner.REFERENCE_ARM, runner.TARGET_ARM))
    if settle_status is None:
        s_status, s_pct, s_detail = 'PENDING', 0., 'starts after the journals are frozen'
    elif settle_status.get('stopped') or settle_status.get('pending') or (pend or 0):
        total = settle_status.get('to_fetch_or_apply') or 0
        s_pct = (settle_status.get('verified', 0) / (settle_status.get('verified', 0) + total)) if (settle_status.get('verified', 0) + total) else None
        s_status, s_detail = 'IN PROGRESS', (f"{settle_status.get('verified', 0)} conditions verified; {len(settle_status.get('pending') or {})} unresolved; "
                                              f"stopped: {settle_status.get('stopped') or 'no'}")
    else:
        s_status, s_pct, s_detail = 'COMPLETE', 1., f"{settle_status.get('verified', 0)} conditions verified"
    stages.append({'label': STAGES[4], 'status': s_status, 'pct': s_pct, 'detail': s_detail})
    all_prev = all(s['status'] == 'COMPLETE' for s in stages)
    stages.append({'label': STAGES[5], 'status': 'COMPLETE' if (ledgers and all_prev) else ('PARTIAL' if ledgers else 'PENDING'),
                   'pct': 1. if (ledgers and all_prev) else (.5 if ledgers else 0.),
                   'detail': 'ledger accounting replay and reports written' if ledgers else 'written after settlement evidence exists'})
    return stages


def portfolio_group(arm, strategy_id):
    """EM1-RESEARCH holds the registered EM1 pilot arms of EM1 only; the same arm names under another strategy are prespecified variants."""
    if arm == runner.TARGET_ARM:
        return 'TARGET50'
    if arm == runner.REFERENCE_ARM:
        return 'REFERENCE'
    return 'EM1-RESEARCH' if strategy_id == 'EM1' and arm in runner.EM1_ARMS else 'STAGE-B'


def slim_positions(rows):
    keep = ('id', 'condition_id', 'event_id', 'horizon', 'question', 'outcome_label', 'token_id', 'decision_ts', 'reference_probability', 'predicted_probability', 'price_ceiling',
            'decision_ask', 'status', 'rejection_reason', 'acquisition_ts', 'acquisition_price', 'shares', 'cost', 'notional', 'fees', 'exposure', 'execution_ask', 'settlement_ts', 'verified_at',
            'payout', 'pnl', 'holding_seconds', 'observation_id', 'decision_to_execution_ask_change')
    out = []
    for r in rows:
        x = {k: r.get(k) for k in keep if k in r}
        a = r.get('allocation') or {}
        if a:
            x['allocation'] = {k: a.get(k) for k in ('binding', 'blocked_reason', 'budget', 'equity', 'committed_before', 'target', 'remaining_target', 'depth_limited', 'cost') if k in a}
        out.append(x)
    return out


FIRST_DAY_END = datetime(2026, 11, 17, tzinfo=timezone.utc).timestamp()      # end of the only archive day of experiment 1


def experiments(root, data_kind) -> list:
    """The original experiment and, separately, the expanded one: every variant and every position."""
    root, out = Path(root), []
    manifest = _j(root / OUT_NAME / 'candidate_manifest.json') or {}
    inv = inventory.build(root / 'data/multi_strategy', manifest.get('markets') or (), FIRST_DAY_END if data_kind == 'RECORDED' else None)
    if inv['portfolios']:
        bad = sum(v['positions_not_supported_by_data'] for v in inv['totals'].values())
        out.append({'id': 'MULTI-STRATEGY-ECONOMIC-1', 'label': 'Original experiment (one archive day, 16 November)', 'inventory': inv,
                    'warning': (f'{bad} positions below were filled from a quote carried past the end of the recorded data. Their payout is verified; the fill itself is not '
                                'supported, so their profit is not evidence.') if bad else None})
    for rel in ('data/multi_strategy2/dashboard_experiment.json', 'data/prospective/snap1/dashboard_experiment.json'):   # experiment 2, then the prospective run
        extra = _j(root / rel)
        if extra:
            out.append(extra)
    return out


def build(root, *, data_kind='RECORDED', now=None) -> dict:
    root = Path(root)
    out = root / OUT_NAME
    reg = yaml.safe_load((root / registration.PREREG_FILE).read_text())
    frozen = _j(root / registration.FROZEN_FILE)
    am_path = root / amendment.AMENDMENT_FILE
    am = yaml.safe_load(am_path.read_text()) if am_path.exists() else None
    ledgers = _j(out / 'portfolio_ledgers.json')
    frozen_cmp = _j(out / 'portfolio_comparison.json') or {}
    stats = _j(out / 'statistical_evaluation.json')
    quota = _j(root / 'data/multi_strategy/quota_state.json', {}) or {}
    resource = _j(out / 'resource_usage.json', {}) or {}
    tests = _j(out / 'test_results.json', {}) or {}
    journal = _j(root / 'data/multi_strategy/journal_record.json') or _j(out / 'journal_record.json')
    settle_status = _j(out / 'settlement_status.json')
    manifest = _j(out / 'candidate_manifest.json')
    manifest_sum = {k: v for k, v in manifest.items() if k not in ('markets', 'rows', 'excluded_ids')} if manifest else None
    lookup_order = (_j(root / 'data/archive/vike/_lookup_order.json', {'order': []}) or {'order': []})['order']
    done = set()
    lp = root / 'data/archive/vike/_market_lookup.jsonl'
    for line in lp.read_text().splitlines() if lp.exists() else []:
        try:
            done.add(json.loads(line)['condition_id'].lower())
        except ValueError:
            pass
    lookup = {'pool': len(lookup_order), 'looked_up': sum(1 for c in lookup_order if c.lower() in done)}
    lookup['remaining'] = lookup['pool'] - lookup['looked_up']
    sids = sorted(reg['strategies_included'], key=lambda s: (s != 'EM1', s))
    last = quota.get('last') or {}
    stages = _stage_status(root, out, lookup, manifest_sum, ledgers, settle_status, journal)
    current = next((s['label'] for s in stages if s['status'] != 'COMPLETE'), 'Complete')
    pending_total = None
    portfolios = []
    for sid in sids:
        arms = list(runner.arms_for(sid, 'first_row_in_window'))
        for arm in arms:
            m = (((ledgers or {}).get('portfolios') or {}).get(sid) or {}).get(arm)
            fz = ((((frozen_cmp.get('portfolio_comparison') or {}).get(sid) or {}).get('first_row_in_window') or {}).get(arm)) if isinstance(frozen_cmp, dict) else None
            row = {'key': f'{sid}|{arm}', 'strategy': sid, 'arm': arm, 'group': portfolio_group(arm, sid), 'initial_capital': 1000.0, 'state': 'PENDING' if m is None else m['economic_results']}
            if m is not None:
                row['m'] = {k: v for k, v in m.items() if k not in ('positions', 'series', 'by_event_end')}
                row['series'] = m['series']
                row['positions'] = slim_positions(m['positions'])
                row['by_event_end'] = m.get('by_event_end')
            if fz:
                row['frozen_basis'] = {k: fz.get(k) for k in ('acquisitions', 'settled_positions', 'pending_positions', 'net_realized_pnl', 'available_cash', 'committed_capital_pending',
                                                              'total_return_on_initial_capital', 'economic_results')}
            portfolios.append(row)
    if ledgers:
        pending_total = {g: sum(r['m']['pending_positions'] for r in portfolios if r['group'] == g and 'm' in r) for g, _ in GROUPS}
    acq = ({g: sum(r['m']['acquisitions'] for r in portfolios if r['group'] == g and 'm' in r) for g, _ in GROUPS} if ledgers else None)
    settled = ({g: sum(r['m']['settled_positions'] for r in portfolios if r['group'] == g and 'm' in r) for g, _ in GROUPS} if ledgers else None)
    complete = bool(ledgers) and all(s['status'] == 'COMPLETE' for s in stages) and not any((pending_total or {}).values())
    updated = [p.stat().st_mtime for p in (out / 'portfolio_ledgers.json', out / 'candidate_manifest.json', root / 'data/multi_strategy/quota_state.json',
                                           root / 'data/archive/vike/_market_lookup.jsonl') if p.exists()]
    exp = {'id': reg['id'], 'registration_hash': reg['registration_hash'], 'amendment_id': am['id'] if am else None, 'amendment_hash': am['amendment_hash'] if am else None,
           'registration_frozen_utc': reg['frozen_utc'], 'amendment_frozen_utc': am['frozen_utc'] if am else None}
    ex = (manifest_sum or {}).get('exclusions') or {}
    return {
        'domain': domain_view(root),
        'experiments': experiments(root, data_kind),
        'meta': {'data_kind': data_kind, 'generated_utc': (now or datetime.now(timezone.utc)).isoformat(), 'evidence_label': EVIDENCE,
                 'last_update_utc': datetime.fromtimestamp(max(updated), timezone.utc).isoformat() if updated else None,
                 'experiment': exp, 'status': 'COMPLETE' if complete else 'INCOMPLETE', 'current_stage': current,
                 'data_source': 'Vike l1_quotes (recorded top of book), personal research licence; Polygon CTF ConditionResolution logs for settlement',
                 'observation_period': {'archive_day_utc': (manifest_sum or {}).get('archive_day') or ARCHIVE_DAY,
                                        'note': 'decision cohort = the archive day; settlement observation continues until each market resolves'},
                 'tests': tests.get('summary'), 'frozen_parameters_sha256': reg['frozen_parameters']['sha256'],
                 'forbidden': 'No annualised, monthly or weekly figure is shown: one archive day cannot support them.'},
        'overview': {'candidate_markets': lookup['pool'] or None, 'metadata_complete': lookup['looked_up'], 'metadata_remaining': lookup['remaining'],
                     'excluded': sum(ex.values()) if ex else None, 'exclusion_breakdown': ex or None,
                     'evaluated': (manifest_sum or {}).get('markets_eligible') if journal else None,
                     'acquisitions_by_group': acq, 'settled_by_group': settled, 'pending_by_group': pending_total,
                     'quota': {'remaining': last.get('remaining'), 'limit': last.get('limit'), 'reset_raw': last.get('reset_raw'), 'reset_epoch': last.get('reset_epoch'),
                               'observed_utc': last.get('observed_utc')},
                     'resources': {'download_gb_ledger': (resource.get('cumulative_download_bytes_ledger') or 0) / 1e9, 'max_download_gb': (resource.get('configured_profile') or {}).get('max_download_gb'),
                                   'storage_gb': sum((resource.get('active_storage_bytes') or {}).values()) / 1e9 if resource else None,
                                   'max_storage_gb': (resource.get('configured_profile') or {}).get('max_storage_gb'), 'expenditure_usd': resource.get('expenditure_usd')},
                     'unsupported_mapping': _mapping(root)},
        'stages': stages, 'groups': [{'key': k, 'label': l, 'allocation': ALLOCATION_TEXT[k]} for k, l in GROUPS],
        'strategies': {sid: describe(sid, reg, frozen) for sid in sids}, 'portfolios': portfolios,
        'ledger_info': (ledgers or {}).get('replay_info'), 'statistics': stats,
        'exclusions': {'strategies_excluded': reg['strategies_excluded'], 'unusable_at_freeze': reg['strategies_unusable_at_freeze']},
        'limitations': ['One archive day: the decision cohort is a single day. No weekly, monthly or annual statistic exists or is extrapolated.',
                        'Top of book only: depth beyond the best level is not recorded and is never assumed.', 'Fees are an assumed schedule (historical validity unverified).',
                        'Event identity is unavailable: slug families are a heuristic proxy and are not claimed to be independent events.',
                        'Cost-basis equity excludes unrealised gains; marked and liquidation-estimate equity are not computed (no recorded marks at this stage).',
                        'Settlement releases capital at block time + 127 (128 confirmations); redemption latency is not modelled.',
                        'Conditions with unsupported token mappings are excluded and counted; no payout is fabricated.',
                        'TARGET50 limits (50, 5, 5, 10 percent) are new experimental parameters, not proven optimal.']}


DOMAIN_DIR = 'reports/domain_specific_research'
DOMAIN_KEYS = ('usable_decision_instants', 'model_invocations', 'accepted_signals', 'acquisitions', 'settled_positions', 'capital_deployed_settled', 'gross_pnl_before_fees',
               'fees', 'net_pnl', 'net_return_per_dollar', 'net_return_interval_95_cluster_bootstrap', 'win_rate', 'breakeven_win_rate', 'settled_clusters',
               'mean_holding_hours', 'event_weighted_net_return')


def domain_view(root):
    """Aggregate category results of experiment 2 (post-hoc exploratory) plus the coverage forecast, for the category filter.
    Aggregates only; None when the domain report has not been generated."""
    res = _j(Path(root) / DOMAIN_DIR / 'existing_results_by_category.json')
    cov = _j(Path(root) / DOMAIN_DIR / 'coverage_forecast.json')
    if not res:
        return None
    cats = {}
    for sid, arms in res['strategies'].items():
        for arm, bases in arms.items():
            for basis, body in bases.items():
                for cat, cell in body['by_category'].items():
                    cats.setdefault(cat, {}).setdefault(f'{arm}|{basis}', {})[sid] = {k: cell.get(k) for k in DOMAIN_KEYS}
    return {'label': res['label'], 'cells': cats, 'availability': res['availability_of_usable_decisions'], 'verified_outcome_coverage': res['verified_outcome_coverage'],
            'coverage': ({'free_plan': cov['free_plan_assumptions'], 'bottlenecks': cov['bottlenecks_in_order'], 'scenarios': cov['scenarios']} if cov else None)}


def _mapping(root):
    audit = _j(root / OUT_NAME / 'independence_audit.json') or {}
    return (audit.get('ordinary_binary_mapping_check_outcome_blind') or None)
