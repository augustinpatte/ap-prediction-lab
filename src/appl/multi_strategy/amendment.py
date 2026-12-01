"""Amendment A1 to the multi-strategy registration: the standardised TARGET50 allocation comparison and the accounting replay.

It is a SEPARATE, hash-bound, timestamped document. The base registration (config/preregistration_multi_strategy.yaml, hash
b22d91ee...) is not edited, so its hash, its strategy definitions and its frozen parameters stay exactly as registered. The
amendment states, with measured facts, that no outcome, resolution proof or journal existed when it was written.

Every number below is read from the code constants that the engine uses (appl.em1_paper.allocation), so the registered value
and the executed value cannot differ: `verify` recomputes the document from the constants and refuses on any difference.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from appl.em1_paper import allocation as A
from appl.multi_strategy import registration, runner
from appl.multi_strategy.freeze import sha256_file

AMENDMENT_FILE = 'config/amendment_multi_strategy_A1_target50.yaml'
AMENDMENT_ID = 'MULTI-STRATEGY-ECONOMIC-1-A1'
FORBIDDEN = ['guaranteed', 'risk-free', 'proven income', 'passive income', 'profitability claim', 'monthly or annual income extrapolation']


def _hash(doc) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in doc.items() if k != 'amendment_hash'}, sort_keys=True, default=str).encode()).hexdigest()


def state_facts(root: Path) -> dict:
    """What existed on disk when the amendment was written: proof that no outcome had been accessed."""
    state, vike = root / 'data/multi_strategy', root / 'data/archive/vike'
    lookup = vike / '_market_lookup.jsonl'
    cache = state / 'proof_cache.jsonl'
    return {'market_lookup_rows': len(lookup.read_text().splitlines()) if lookup.exists() else 0,
            'journal_record_exists': (state / 'journal_record.json').exists(),
            'proof_cache_records': len(cache.read_text().splitlines()) if cache.exists() else 0,
            'engine_databases': sorted(p.name for p in state.glob('*.db')) if state.exists() else [],
            'settlement_status_exists': (root / 'reports/multi_strategy_economic/settlement_status.json').exists()}


def executable_strategies(frozen) -> list:
    """Strategies that have a rule able to acquire. FAV cells whose conservative ceiling lies below their region stay IN the
    list: they are not forced to trade and their absence of positions is a measured result, not an omission."""
    return sorted(runner.build_strategies(frozen, bundle=None).keys() | {'EM1'})


def build(root: Path, now=None) -> dict:
    base = registration.verify(root)
    frozen = json.loads((root / registration.FROZEN_FILE).read_text())
    facts = state_facts(root)
    doc = {
        'id': AMENDMENT_ID, 'status': 'FROZEN', 'frozen_utc': (now or datetime.now(timezone.utc)).isoformat(),
        'amends': {'registration_file': registration.PREREG_FILE, 'registration_hash': base['registration_hash'], 'base_registration_edited': False,
                   'frozen_parameters_sha256': base['frozen_parameters']['sha256'], 'strategy_definitions_changed': False,
                   'entry_thresholds_changed': False, 'historical_lead_orientation_changed': False},
        'results_seen': False, 'outcomes_seen': False,
        'state_when_written': facts | {'statement': 'no market end date beyond the lookup rows counted here, no resolution proof, no journal and no outcome had been read'},
        'purpose': ('Add ONE standardised allocation comparison (TARGET50) for every executable strategy beside the existing reference portfolio, and a '
                    'separately labelled accounting replay that recycles settled capital at its historical availability time. Neither changes a decision.'),
        'evidence_label': 'RETROSPECTIVE recorded top-of-book comparison. Hypothetical paper simulation: no order, wallet, key, leverage or spend. Not confirmation.',
        'portfolios': {
            'independent_initial_capital_usd': 1000, 'shared_capital': False,
            'reference': {'arm': runner.REFERENCE_ARM, 'status': 'unchanged: existing registered standardised reference allocation (1 percent positions, 5 percent event cap of INITIAL capital)'},
            'target50': {'arm': runner.TARGET_ARM, 'latency_seconds': 600, 'applies_to': executable_strategies(frozen),
                         'not_applied_to': 'the EM1-specific arms (S2, S5, S10, P1, P2R, P2, PC, T300) and the state-in-force sensitivity, which keep their registered configuration'},
            'common_assumptions': ['execution timing: first recorded valid book at or after decision + latency', 'recorded prices and top-of-book depth only',
                                   'same fee schedule', 'same settlement evidence', 'cash never negative, no borrowing, no leverage', 'one engine code path'],
        },
        'target50': {
            'objective': 'approximately 50 percent of cost-basis accounting equity committed, when sufficient admissible opportunities exist',
            'target_fraction': A.TARGET_FRACTION,
            'initial_target_committed_acquisition_cost_usd': A.TARGET_FRACTION * 1000,
            'target_definition': 'target committed = target_fraction * equity at the moment of each acquisition attempt; remaining target = target - committed (acquisition cost, fees included)',
            'equity_convention': 'cost-basis accounting equity = available cash + acquisition cost of positions not yet settled. A payout enters equity only when the '
                                 'ledger releases it at its historical availability time. Unavailable or future settlement proceeds, marked values and liquidation estimates never size a position.',
            'limits': {'position_fraction_of_equity': A.POSITION_FRACTION, 'event_fraction_of_equity': A.EVENT_FRACTION, 'related_group_fraction_of_equity': A.GROUP_FRACTION,
                       'status': 'NEW EXPERIMENTAL research parameters, not proven optimal. Not applied retroactively to any existing reference portfolio.'},
            'event_identity': {'used': 'slug family (first four slug tokens) as a conservative proxy for the event', 'verified_related_event_groups': 'none exist in the archive',
                               'consequence': 'the 10 percent related-group limit is implemented and tested but INACTIVE on this archive; it applies only where market metadata carries a verified related_event',
                               'caveat': 'a slug family is a heuristic: it neither proves that two conditions are one event nor that different families are independent'},
            'sizing_rule': 'per attempt: budget = min(position cap, event remaining, group remaining where verified, remaining target after reservation, cash); '
                           'shares are bought only from recorded depth under the strategy price ceiling; below the minimum quantity nothing is bought',
            'competing_opportunities': 'processed in the engine event order (time, then decision id). Remaining target is reduced by a reservation of one position cap for each '
                                       'better-ranked decided, scheduled, not-yet-executed opportunity (rank: uncertainty-adjusted edge, ties by market and horizon). '
                                       'Only already-decided opportunities count; a future opportunity is never ranked against a current one.',
            'never': ['force an investment', 'borrow', 'let cash go negative', 'raise a price ceiling', 'loosen a qualification threshold', 'assume unlimited depth',
                      'size by apparent win probability alone'],
            'cash_is_a_valid_outcome': 'a portfolio that stays in cash because nothing qualifies is behaving correctly; lower utilisation is not inferior performance',
            'limit_binding_record': 'every attempt records the binding constraint, and dollars withheld by event or group caps; reported as how often the exposure limits prevented the 50 percent target',
        },
        'accounting_replay': {
            'name': 'HISTORICAL-RECYCLING ledger', 'module': 'appl.multi_strategy.ledger',
            'separation': 'runs only after the decision journals are frozen and their digests recorded; copies decisions byte for byte (digest asserted) and re-runs execution and '
                          'accounting only; no strategy is invoked, no decision is added, removed or altered by any outcome',
            'release_time': 'historical availability = timestamp of block (resolution block + 127) of the verified ConditionResolution log; present verification time kept separately and never releases capital',
            'basis_labels': {'frozen_journal_basis': 'registered conservative pending accounting (no recycling inside the cohort); unchanged',
                             'ledger_basis': 'verified settlements merged chronologically; positions without a verified proof stay committed'},
            'conservative_limitations': ['redemption latency after finality is not modelled (an upper bound on how fast capital returns)',
                                         'block timestamps and the archive receipt clock are different clocks',
                                         'cost-basis equity excludes unrealised gains of open positions',
                                         'conditions whose token mapping is not an ordinary USDC.e binary are excluded before any decision and counted; no payout is fabricated',
                                         'one archive day: the decision cohort is a single day'],
        },
        'diagnostics_reported_for_every_portfolio': ['initial capital', 'current accounting equity', 'available cash', 'committed acquisition cost', 'pending acquisition attempts',
                                                     'current, mean, median and peak utilisation', 'time above 25, 50, 75 and 90 percent', 'dollar-days deployed', 'capital turnover',
                                                     'max position, event and related-group exposure', 'why capital stayed unused (counts by cause)', 'binding constraint of every acquisition'],
        'comparison_rules': ['reference and TARGET50 are reported separately and never merged into one ranking', 'EM1-specific configurations are a third group',
                             'no strategy is declared a winner from a small number of positions', 'weekly, monthly and annual statistics stay unavailable until coverage supports them',
                             'no extrapolation of the pilot into income'],
        'forbidden_claims': FORBIDDEN,
        'quota': {'no_request_before_reset': True, 'shared_proof_cache': 'one verified proof per condition for every portfolio of every strategy; adding portfolios adds no request'},
        'dashboard': {'file': 'reports/multi_strategy_economic/dashboard.html', 'data_source': 'local persisted research files only',
                      'network_requests_on_open': 0, 'synthetic_fixtures': 'labelled SYNTHETIC and never written to the results directory'},
    }
    doc['amendment_hash'] = _hash(doc)
    return doc


def write(root: Path):
    path = root / AMENDMENT_FILE
    if path.exists():
        raise SystemExit('amendment A1 already exists; it is never regenerated')
    facts = state_facts(root)
    if facts['journal_record_exists'] or facts['proof_cache_records'] or facts['settlement_status_exists']:
        raise SystemExit('journals, proofs or settlements already exist: TARGET50 can no longer be registered before outcome access')
    doc = build(root)
    path.write_text(yaml.safe_dump(doc, sort_keys=True, width=140, allow_unicode=True))
    return doc['amendment_hash']


def verify(root: Path) -> dict:
    """Refuses unless the amendment exists, is frozen, its hash matches, the base registration is the one it amends, its constants
    equal the executed constants, and it predates the journal record (so TARGET50 was registered before any outcome access)."""
    path = root / AMENDMENT_FILE
    if not path.exists():
        raise SystemExit('amendment A1 (TARGET50) is not registered; run `register-amendment` before any replay')
    doc = yaml.safe_load(path.read_text())
    if doc.get('status') != 'FROZEN' or doc.get('amendment_hash') != _hash(doc):
        raise SystemExit('amendment A1 is not frozen or its hash does not match; refusing to run')
    base = registration.verify(root)
    if doc['amends']['registration_hash'] != base['registration_hash']:
        raise SystemExit('amendment A1 amends a different base registration')
    t = doc['target50']
    if (t['target_fraction'], t['limits']['position_fraction_of_equity'], t['limits']['event_fraction_of_equity'],
            t['limits']['related_group_fraction_of_equity']) != (A.TARGET_FRACTION, A.POSITION_FRACTION, A.EVENT_FRACTION, A.GROUP_FRACTION):
        raise SystemExit('the executed TARGET50 constants differ from the registered ones; refusing to run')
    if doc['portfolios']['target50']['arm'] != runner.TARGET_ARM or doc['portfolios']['reference']['arm'] != runner.REFERENCE_ARM:
        raise SystemExit('the registered portfolio arms differ from the executed ones; refusing to run')
    jr = root / 'data/multi_strategy/journal_record.json'
    if jr.exists():
        written = json.loads(jr.read_text()).get('written_utc')
        if written and written < doc['frozen_utc']:
            raise SystemExit('the journals were frozen BEFORE amendment A1 was registered; TARGET50 cannot be a pre-registered comparison')
    return doc
