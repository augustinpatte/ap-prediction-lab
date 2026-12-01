"""The multi-strategy pre-registration: built from the frozen parameter file so no number is typed by hand, written once,
and hash-verified before every run. The original EM1 pilot registration is never touched; this is a separate document."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from appl.multi_strategy.runner import EM1_ARMS, OTHER_ARMS, STATE_ARMS, build_strategies
from appl.multi_strategy.freeze import sha256_file

EM1_PREREG_HASH = 'b8cda79d7346e56f31ed585f5af5afaf81aa68be33ad4e5f34003fcc4a86fe46'
PREREG_FILE = 'config/preregistration_multi_strategy.yaml'
FROZEN_FILE = 'experiments/manifests/frozen_multi_strategy.json'
EXCLUDED = [
    {'id': 'LOW-PRICE', 'reason': 'No original positive low-price hypothesis exists. V1 S13 favourite-longshot calibration: 7 FAILED, 1 INCONCLUSIVE. V2 longshot cells '
     '(C2, C4) have negative or interval-straddling gaps, so buying cheap contracts lost on the studied data. The recollection of "promising small bets" most '
     'plausibly comes from the V3 report sentence that the first-listed contract priced 30 to 40 percent "wins more often than priced", which is the reversed '
     'statement (V3.1 annotations): that cell wins LESS often. Registering a longshot rule would require inventing a hypothesis.'},
    {'id': 'MIRROR-CELLS', 'reason': 'The first-listed contract priced 25 to 45 percent (mirror of L1 to L3) is the same observations as the CAL leads seen from the other side; counted once.'},
    {'id': 'C5-ISOTONIC-REGIME', 'reason': 'Not among the V3 corrected-family discoveries (q below 0.10 only for C5 1h logistic and hierarchical).'},
    {'id': 'WALLET-STRATEGIES', 'reason': 'Deferred by the owner: participant reconciliation and wallet histories are incomplete; in-sample persistence is accounting, not skill.'},
    {'id': 'ARBITRAGE-BASKETS', 'reason': 'Needs synchronized complete baskets; the archive provides top of book per token without cross-leg synchronization or basket depth.'},
    {'id': 'V1-V2-REJECTED-VARIANTS', 'reason': 'Hundreds of rejected variants are not reopened.'}]


def build(frozen_path: Path, root: Path) -> dict:
    frozen = json.loads(frozen_path.read_text())
    strategies = build_strategies(frozen, bundle=None)
    em1_pre = yaml.safe_load((root / 'config/preregistration_em1_economic.yaml').read_text())
    manifest_sha = frozen['em1']['manifest_sha256_registered']
    unusable = [k for k, c in frozen['cells'].items() if not c['usable']]
    rules = {}
    for sid, s in sorted(strategies.items()):
        rules[sid] = {'family': s.family, 'evidence_class': s.evidence_class, 'horizons': list(s.horizons), 'config_hash': s.config_hash,
                      'parameters': s.config if sid != 'C5-LOGISTIC-1H' and sid != 'C5-HIER-1H' else {k: v for k, v in s.config.items() if k not in ('beta', 'cats')}}
    rules['EM1'] = {'family': 'EM1', 'evidence_class': 'primary candidate (frozen V3 model, recorded-midpoint reference R1)',
                    'horizons': ['30d', '14d', '7d', '72h', '24h', '6h', '1h'],
                    'config_hash': 'bound through the EM1 manifest hash below (the model is loaded from the frozen manifest at run time)',
                    'parameters': {'manifest': frozen['em1']['manifest'], 'manifest_sha256': manifest_sha, 'k': frozen['em1']['k']}}
    doc = {
        'id': 'MULTI-STRATEGY-ECONOMIC-1', 'status': 'FROZEN', 'frozen_utc': datetime.now(timezone.utc).isoformat(),
        'outcomes_seen': False, 'results_seen': False, 'end_dates_seen': False,
        'purpose': ('Compare a bounded set of previously studied strategies on ONE shared recorded top-of-book archive, with common execution, '
                    'fees and accounting. EM1 is the primary candidate; all others are separately registered comparisons. The output is a SHORTLIST '
                    'for a genuinely fresh evaluation, never a confirmation and never an income estimate.'),
        'evidence_label': 'RETROSPECTIVE recorded top-of-book comparison (L3-TOB). Not prospective, not L4, not confirmation.',
        'relation_to_em1_pilot': {'em1_registration_file': 'config/preregistration_em1_economic.yaml', 'em1_registration_hash': EM1_PREREG_HASH,
                                  'recorded_in_em1_file': em1_pre['registration_hash'], 'em1_registration_edited': False,
                                  'statement': 'The EM1 pilot registration, its arms and its amendment A1 are unchanged. EM1 here is the same frozen model '
                                               'and registered arms, run through the common interface; equivalence with the legacy path is a test.'},
        'data': {'archive': em1_pre['data'], 'universe': em1_pre['universe'],
                 'note': 'One archive, one outcome-blind universe, one observation table, one proof cache for every strategy. No second download.'},
        'frozen_parameters': {'file': FROZEN_FILE, 'sha256': sha256_file(frozen_path), 'training': frozen['training']['pool'],
                              'training_cutoff_utc': frozen['training']['cutoff_utc'], 'created_from_revision': frozen['created_from_revision'],
                              'never_refitted_after_outcomes': True},
        'reference_price': {'convention': 'R1', 'definition': 'midpoint of the first-outcome token quote in force at decision time (last row with local_ts <= decision). '
                            'NOT the exact historical input (trade-derived price grid); a labelled assumption for every strategy.',
                            'orientation_assumption': 'Vike token order equals the position-id order of the CTF index sets 1 and 2 (verified locally for every admitted market) '
                            'and is assumed to equal the Gamma outcome order used as "first-listed" in V2.'},
        'strategies_included': rules, 'strategies_unusable_at_freeze': unusable, 'strategies_excluded': EXCLUDED,
        'rule_classification': {
            'EM1': 'previously frozen economic rule',
            'CAL60-30D / CAL70-24H / CAL70-6H': ('calibration-gap hypotheses (V2 C1 cells, orientation recovered: a positive gap benefits acquiring the NAMED side). '
                                                 'The acquisition rule is NEW and EXPLORATORY: ceiling = frozen training-pool frequency - k*se - fee with k=2. '
                                                 'Two things are tested apart: (i) PREDICTIVE REPLICATION of the gap on resolved in-cell decisions, (ii) the economic result of the rule.'),
            'FAV90 / FAV98': ('V2 C1-P1 primary cell and the 98 percent lead. Same construction as CAL. A calibrated rule exists only if its conservative ceiling '
                              'reaches the quoted price; it may well never be eligible, and that is a valid finding.'),
            'C5-LOGISTIC-1H / C5-HIER-1H': 'original V2 C5 recalibration models (parameters preserved and verified by refit); the uncertainty margin and acquisition rule are NEW.',
            'B1-FAV-BENCH': 'benchmark: buy the favoured outcome in the original favourite regions without correction. Not a positive-EV strategy.',
            'B0': 'predictive control: market-implied probability (Brier reference). Never trades.',
            'B2': 'no-trade cash benchmark: return exactly zero.'},
        'execution': {**em1_pre['execution'], 'protocol': 'RECORDED-TOP-OF-BOOK, identical engine code for every strategy',
                      'sensitivity': 'state-in-force observation (amendment A1 of the EM1 pilot) on arms ' + ', '.join(STATE_ARMS) +
                      '; the absence of a new row in a change-only archive does not prove the earlier quote stayed accessible',
                      'quote_age_policy': 'decision book may be at most 86400 s old (change-only archive); the age of every decision and execution observation is recorded; '
                                          'a quote older than the limit is a stale exclusion, counted. No quote is carried forward beyond that.',
                      'half_spread_gate': 0.01, 'minimum_shares': 5, 'top_of_book_note': 'recorded size at the best level only; not a complete order book'},
        'fees': {'assumed': 'category rate * p * (1 - p) per share, historical validity unverified', 'sensitivity_multipliers': [0, 1, 2],
                 'same_schedule_for_every_strategy': True, 'reported_separately': ['gross before fees', 'observed spread cost (decision-book half spread)', 'assumed fees',
                                                                                    'net under the registered assumption', 'cost sensitivity']},
        'portfolio': {'initial_capital': 1000, 'stage_A': {'strategies': 'all', 'arm': 'S1-P0-T600', 'note': 'one standard allocation and one latency for every strategy'},
                      'stage_B': {'em1_arms': list(EM1_ARMS), 'other_arms': list(OTHER_ARMS), 'state_in_force_arms': list(STATE_ARMS),
                                  'note': 'prespecified secondary latency and portfolio comparisons; never used to choose a winner'},
                      'stage_C': 'capital-aware allocation comparison on a LATER independent dataset after candidate selection; not run here',
                      'event_cap_fraction': 0.05, 'no_leverage': True, 'no_negative_cash': True, 'no_forced_investment': True,
                      'capital_release': 'positions are settled outcome-blind AFTER the journal is frozen, so no cash is recycled inside the cohort: conservative pending '
                                         'accounting. Historical availability (block time + 127 blocks) is recorded per settlement and used for lockup and utilisation metrics only.'},
        'settlement': {'source': 'Polygon CTF ConditionResolution log, >= 128 confirmations, receipt-matched, token ids derived locally from condition id and USDC.e',
                       'ordinary_binary_only': True, 'unsupported': 'neg-risk or mismatched token mapping stays pending or excluded; no payout is fabricated',
                       'order': 'tier 1: conditions holding a simulated position in any strategy; tier 2: in-cell conditions of the five calibration/favourite cells '
                                'without a position (replication test only). Within a tier ascending sha256("ms-economic-1:" + condition_id). Never by P&L.',
                       'proof_cache': 'one verified proof per (chain, contract, condition, token mapping), reused by every portfolio; each position settles idempotently on its own'},
        'metrics': {'primary': 'EM1 S1-P0-T600: net return per dollar deployed on settled positions, clusters = slug families (condition clusters reported beside it)',
                    'secondary': ['predictive replication gap per cell (CAL/FAV)', 'Brier difference of each C5 model versus the market-implied probability (B0)',
                                  'net return per dollar for every strategy under the standard portfolio'],
                    'reported_for_every_portfolio': ['initial and final capital', 'cash and committed', 'gross, fees, net', 'return on initial and on deployed capital',
                                                     'win rate, mean win, mean loss, breakeven frequency', 'holding periods', 'utilisation (mean, median, peak, time above 50/75/90 percent)',
                                                     'max same-event and related exposure', 'cash, depth and event-cap rejections', 'profit concentration', 'drawdown where supported']},
        'statistics': {'unit_of_inference': 'cluster (slug family and condition reported separately); never the quote, never the trade; mirrored A and B exposures are one observation',
                       'minimum_clusters_for_any_inference': 30,
                       'below_minimum': 'descriptive only, no p-value is reported',
                       'families': {'primary': ['H-EM1-NET'], 'secondary_replication': ['REP-CAL60-30D', 'REP-CAL70-24H', 'REP-CAL70-6H', 'REP-FAV90', 'REP-FAV98',
                                                                                         'REP-C5-LOGISTIC-1H', 'REP-C5-HIER-1H'],
                                    'exploratory_economic': 'every strategy against B1 and against cash; descriptive'},
                       'correction': 'Holm-Bonferroni over the seven secondary replication hypotheses; the primary is a single pre-specified endpoint; exploratory comparisons carry no p-values',
                       'forbidden': ['significance from treating quotes or trades as independent', 'selecting a winner by the highest observed return', 'extrapolating one day to a daily, monthly or annual income']},
        'selection_rule': 'The pilot shortlists candidates for a fresh evaluation. A strategy is shortlisted only if it has acquisitions, settled positions, a net return per dollar above zero under the '
                          '1x fee assumption AND the 2x fee sensitivity, and profit not dominated by its top five clusters. No holdout is opened; no parameter is changed after outcomes.',
        'protected_holdout': {'v2_final': '2026-10-01 to 2026-11-15, sealed', 'rule': 'any candidate observation date inside the protected window is refused for outcome access',
                              'huggingface_v2_overlap': 'the reported 2026-11-13 to 2026-11-15 coverage lies inside the protected window: not usable for economic evaluation'},
        'reporting': {'forbidden_claims': ['profitability', 'income', 'confirmation', 'guaranteed', 'risk-free', 'independent prospective evidence'],
                      'synthetic_results': 'never presented as evidence; pending items are labelled pending',
                      'cohort_period': 'decision cohort period and settlement observation period are reported separately'},
        'amendments': []}
    return doc


def write(root: Path):
    path = root / PREREG_FILE
    if path.exists():
        raise SystemExit('the multi-strategy registration already exists; amendments are appended by hand with a date and a results-seen flag')
    doc = build(root / FROZEN_FILE, root)
    doc['registration_hash'] = _hash(doc)
    path.write_text(yaml.safe_dump(doc, sort_keys=True, width=140, allow_unicode=True))
    return doc['registration_hash']


def _hash(doc) -> str:
    d = {k: v for k, v in doc.items() if k != 'registration_hash'}
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()


def verify(root: Path) -> dict:
    """Refuses (raises SystemExit) unless the registration is frozen, its hash matches, the frozen parameter file and
    the EM1 registration are byte-identical to what it recorded, and every strategy rebuilds to its registered hash."""
    doc = yaml.safe_load((root / PREREG_FILE).read_text())
    recorded = doc.get('registration_hash')
    if doc.get('status') != 'FROZEN' or recorded != _hash(doc):
        raise SystemExit('multi-strategy registration is not frozen or its hash does not match; refusing to run')
    frozen_path = root / FROZEN_FILE
    if sha256_file(frozen_path) != doc['frozen_parameters']['sha256']:
        raise SystemExit('the frozen parameter file changed since registration; refusing to run')
    em1 = yaml.safe_load((root / 'config/preregistration_em1_economic.yaml').read_text())
    if em1['registration_hash'] != EM1_PREREG_HASH or doc['relation_to_em1_pilot']['em1_registration_hash'] != EM1_PREREG_HASH:
        raise SystemExit('the EM1 pilot registration hash differs from the one recorded; refusing to run')
    frozen = json.loads(frozen_path.read_text())
    rebuilt = build_strategies(frozen, bundle=None)
    for sid, s in rebuilt.items():
        if doc['strategies_included'][sid]['config_hash'] != s.config_hash:
            raise SystemExit(f'strategy {sid} no longer rebuilds to its registered configuration hash')
    return doc
