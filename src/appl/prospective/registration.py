"""Generator of the DRAFT prospective registration. It is written BEFORE any observation exists and is not in force until the owner freezes it
(`scripts/prospective.py freeze --confirm`), which stamps the hash and the time. Planning numbers are read from result files, never typed.
Hypotheses, thresholds and rules below are written down first; they are not tuned afterwards. A change after freezing is a dated amendment."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from appl.prospective import gate
from appl.prospective.settings import science_hash


def _json(root, rel):
    p = Path(root) / rel
    return json.loads(p.read_text()) if p.exists() else None


def build_draft(root, settings, strategies, now=None) -> dict:
    root = Path(root)
    now = now or datetime.now(timezone.utc)
    power = _json(root, 'reports/domain_specific_research/statistical_power.json') or {}
    access = _json(root, 'reports/data_access_resolution/access_estimates.json') or {}
    cluster_rate = (access.get('prospective_recording') or {}).get('independent_clusters_per_day_range')
    needed = ((power.get('clusters_needed') or {}).get('observed_EM1_cluster_return_sd|single_test_0.05')) or {}
    detect = (((power.get('minimum_detectable_net_return') or {}).get('100_clusters') or {}).get('observed_EM1_cluster_return_sd') or {})
    return {
        'id': 'PROSPECTIVE-SNAPSHOTS-1', 'status': 'DRAFT', 'written_utc': now.isoformat(timespec='seconds'),
        'not_in_force': 'DRAFT. Not hashed, not frozen. Nothing may be collected under it. Freeze with scripts/prospective.py freeze --confirm, before the first observation.',
        'results_seen_when_written': ('Experiments 1 and 2 (retrospective, one archive day) and the post-hoc category decomposition of experiment 2 were seen. They motivate the '
                                      'universe and the exclusion of sports, esports and short crypto. They set no parameter or threshold below. No prospective observation '
                                      'exists. The sealed V2 final holdout outcomes were never opened.'),
        'question': ('Does any frozen strategy earn a positive net return per dollar, after assumed fees and recorded executable depth, on markets in politics, geopolitics, technology and AI, '
                     'and economy, observed prospectively at scheduled instants it has never seen? A negative answer is a valid result.'),
        'new_dataset': 'New dataset: new splits, new holdout use, new registration. Nothing from experiments 1 and 2 is reused as fresh evidence (identifiers excluded).',
        'access': {'gate': 'existing provider-permission gate (appl.em1_paper.access) AND this registration frozen. A successful HTTP response is not permission.',
                   'status_when_written': 'CLOSED: provider terms conflict on automated collection is unresolved (reports/em1_operational/access_policy_audit.json).',
                   'on_refusal': 'stop, latch, never retry or route around (403/451, geoblock, terms, rate limit)'},
        'universe': {'settings_file': 'config/prospective.yaml', 'settings_science_sha256': science_hash(settings),
                     'primary': settings['universe']['primary'], 'secondary': settings['universe']['secondary'],
                     'exploratory_separate_cohort': settings['universe']['exploratory'], 'excluded': settings['universe']['excluded'],
                     'event_identity': 'Gamma event id (verified); slug families are used only to exclude previously studied families',
                     'preference': 'objectively resolvable contracts: stratum label objective > standard > thin from resolution source and rule text; a market whose payout cannot be verified on chain is not decided',
                     'exclusions_before_any_poll': ['sports, esports, crypto', 'previously studied identifiers (experiments 1 and 2)', 'protected-holdout identity, related series and end-date margin',
                                                    'unsupported token mapping', 'no future decision instant at first sight'],
                     'weather': 'reported as its own exploratory cohort, never pooled with the primary categories'},
        'protected_holdout': {'rule': 'appl.multi_strategy.holdout_identity', 'end_margin_days': 2, 'decided_by': 'owner, 2026-12-06',
                              'amendment': 'config/amendment_holdout_identity_1.yaml', 'opened': False},
        'strategies': {'frozen': True, 'rule': 'every coefficient, uncertainty margin and acquisition ceiling is the experiment 2 value; configuration hashes must equal the registered ones',
                       'priority': settings['strategies']['priority'], 'secondary_comparisons': [s for s in strategies if s not in settings['strategies']['priority']],
                       'config_hashes': {sid: s.config_hash for sid, s in strategies.items()}, 'horizons': {sid: list(s.horizons) for sid, s in strategies.items()}},
        'controls': {'B0_market_implied': 'Brier of the market-implied probability beside each model, same decisions', 'B2_cash': 'no-trade portfolio, exactly zero return'},
        'portfolios': {'per_strategy_independent': True, 'initial_capital': settings['portfolios']['initial_capital'], 'arms': settings['portfolios']['arms'],
                       'TARGET50': {'target_committed': 0.50, 'per_position_max': 0.05, 'per_event_max': 0.05, 'related_group_max': 0.10, 'never_force_deployment': True,
                                    'limits_unchanged_from': 'config/amendment_multi_strategy_A1_target50.yaml'},
                       'no_reset': 'portfolios are never reset at a day, week or cohort boundary; extensions continue the same accounts',
                       'real_orders': 'never'},
        'observation_protocol': {'decision': {'instant': 'scheduled end as last observed minus horizon', 'horizons': ['30d', '14d', '7d', '72h', '24h', '6h', '1h'],
                                              'poll_window_seconds_before_instant': settings['observation']['decision_lead_seconds'], 'book_must_be_received_by_instant': True,
                                              'max_book_age_seconds': settings['observation']['max_book_age_seconds']},
                                 'execution': {'latency_seconds': 600, 'window_seconds': settings['observation']['exec_window_seconds'],
                                               'rule': 'first valid recorded book received in [decision + latency, decision + latency + 60 s]; polled every '
                                                       f"{settings['observation']['exec_poll_interval_seconds']} s until one is recorded",
                                               'caveat': 'a polled book is the first one OBSERVED, which can be later than the first book that existed; labelled, never merged with the archive result'},
                                 'missing_or_late_observation': 'rejected and journaled; a gap is recorded with its cause; a stale quote is never assumed executable',
                                 'schedule_basis': 'metadata recorded prospectively with the time seen; resolution timestamps are never used to schedule a decision'},
        'cohorts': {'initial': {'days': 30, 'purpose': 'SCREENING: descriptive effect sizes, collection quality, domain variance. No confirmatory claim.'},
                    'extension_60': {'days': 60, 'rule': 'pre-specified continuation of the same accounts; parameters unchanged'},
                    'extension_90': {'days': 90, 'rule': 'pre-specified continuation; the confirmatory test is evaluated once, at the end of the window in which the required sample is reached'},
                    'settlement': 'positions are followed until verified; unresolved positions stay committed and are reported as pending, never as zero'},
        'unit_of_inference': 'event cluster (Gamma event id); never the trade or the quote',
        'weights': 'w = 10 / (10 + earlier signals in the cluster), known when the signal fires',
        'hypotheses': {'H1_primary': {'strategy': 'EM1', 'statement': 'mean net return per dollar deployed, event weighted, is greater than 0'},
                       'H2_primary': {'strategy': 'CAL60-30D', 'statement': 'mean net return per dollar deployed, event weighted, is greater than 0'},
                       'multiplicity': 'Holm over H1 and H2 only. Every other strategy, category and horizon is descriptive or exploratory.',
                       'claim_allowed_only_if': 'required cluster count reached, adjusted p below 0.05, positive in both chronological halves, and the robustness list passes'},
        'robustness_required': ['2x fees', 'removal of the 5 largest clusters', 'second chronological half', 'drawdown and profit concentration', 'quote-age sensitivity'],
        'interim_reporting': {'status': 'DESCRIPTIVE', 'no_significance_testing': True, 'no_optional_stopping': 'no interim result may stop, extend or re-parameterise the study',
                              'views': ['performance over time (UTC day)', 'by category', 'by independent event group']},
        'sample_size_planning': {'method': 'normal-approximation power of the mean net return per dollar over independent clusters, 80 percent power, two sided',
                                 'variance': 'PROVISIONAL (sports-heavy, 46 clusters). Recomputed once from the observed variance of priority-category clusters of the initial cohort; the recomputed requirement is appended as a dated amendment before any confirmatory evaluation',
                                 'provisional_clusters_needed_single_test': needed, 'provisional_minimum_detectable_net_return_at_100_clusters': detect,
                                 'forecast_independent_clusters_per_day_range': cluster_rate,
                                 'honest_ceiling': 'without thousands of clusters only large effects can be ruled out; a small effect cannot be confirmed in 90 days'},
        'stop_rules': ['stop and latch on any provider refusal', 'stop if the clock cannot be trusted', 'stop at the download or storage budget',
                       'if fewer than 100 settled priority clusters are reachable in 90 days, report the bottleneck instead of a test'],
        'safety': 'read-only public data, simulated execution, no wallet, key, order or spend; no paid service; zero expenditure',
    }


def freeze(path, now=None):
    doc = yaml.safe_load(Path(path).read_text())
    if doc.get('status') == 'FROZEN':
        raise SystemExit('already frozen')
    doc['status'] = 'FROZEN'
    doc['frozen_utc'] = (now or datetime.now(timezone.utc)).isoformat(timespec='seconds')
    doc['registration_hash'] = gate.registration_hash(doc)
    Path(path).write_text(yaml.safe_dump(doc, sort_keys=False, width=140))
    return doc['registration_hash']
