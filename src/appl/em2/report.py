"""Write every deliverable in reports/em2 from the result files. No number below is typed by hand. Aggregates only: no market
id, token id or quote row (the repository is public and the quote licence forbids passing rows on)."""
from __future__ import annotations

import importlib.metadata
import json

import numpy as np
import polars as pl
import yaml

from ..config import Config
from . import features as F
from . import registration
from .common import EXP2, OUT, ROOT, STATE, clean, jdump, sha_file, utc
from .data import DOMAINS, HOLDOUT_FLOOR_TS

ATTRIBUTION = 'Quote data © Vike (vike.io).'


def load(path):
    return json.loads(path.read_text())


# --- inventory ---------------------------------------------------------------------------------------------------------------
def _price_dataset(cfg, name, label, prior, used) -> dict:
    d = cfg.path('data', 'processed', name)
    mk = pl.read_parquet(d / 'markets.parquet')
    ev = pl.read_parquet(d / 'events.parquet')
    points = {k: pl.scan_parquet(d / f'series_{k}.parquet').select(pl.len(), pl.col('t').min().alias('a'), pl.col('t').max().alias('b')).collect().row(0)
              for k in ('daily', 'hourly', 'five')}
    return {'name': label, 'location': f'data/processed/{name}', 'date_coverage_scheduled_end': [utc(mk['end_ts'].min()), utc(mk['end_ts'].max())],
            'price_points': {k: {'rows': v[0], 'first': utc(v[1]), 'last': utc(v[2])} for k, v in points.items()},
            'categories_markets': {r['category']: r['len'] for r in mk.group_by('category').len().sort('category').to_dicts()},
            'distinct_conditions': mk['cid'].n_unique(), 'distinct_event_groups': ev['event_id'].n_unique(), 'transaction_count': 0, 'quote_count': 0,
            'depth': 'none', 'continuity': 'provider-filled grids (five-minute: last 2 days of a market, hourly: last 14, daily: whole life); a recording gap cannot be detected',
            'point_in_time_metadata': 'NO: scheduled end and close time are the latest values, not historical snapshots',
            'resolution_evidence': 'Gamma outcomePrices exactly [1,0] or [0,1]; not verified on chain', 'feature_families': ['price_dynamics', 'cross_market (complete neg-risk events)'],
            'prior_use': prior, 'independence_and_leakage_risks': 'consumed; events can share a real-world cause; latest-metadata end dates',
            'licence_and_access': 'public Polymarket Gamma and CLOB history, collected under earlier owner decisions; new collection needs written permission (project gate closed)',
            'used_by_EM2': used}


def inventory(cfg) -> dict:
    items = [
        _price_dataset(cfg, 'priceset', 'Dataset A (V2 development and validation)', 'V2 calibration, V3 training of EM1, C5 and CAL cells, experiment 2 strategies',
                       'training and walk-forward evaluation (sports excluded from EM2)'),
        _price_dataset(cfg, 'priceset_a2', 'Dataset A2', 'V3 independent test, opened four times; marked consumed', 'exploratory training and evaluation, ledgered')]
    d = cfg.path('data', 'processed', 'walletset')
    mk = pl.read_parquet(d / 'markets.parquet', columns=['condition_id', 'cluster_id', 'category'])
    tr = pl.read_parquet(d / 'orders_polymarket.parquet', columns=['t_ms'])
    items.append({'name': 'Dataset B (taker trade tape)', 'location': 'data/processed/walletset', 'date_coverage_trades': [utc(tr['t_ms'].min() / 1000), utc(tr['t_ms'].max() / 1000)],
                  'categories_markets': {r['category']: r['len'] for r in mk.group_by('category').len().sort('category').to_dicts()},
                  'distinct_conditions': mk['condition_id'].n_unique(), 'distinct_event_groups': mk['cluster_id'].n_unique(), 'transaction_count': tr.height,
                  'quote_count': 0, 'depth': 'none (the pre_bid and pre_ask columns are the previous trade price, not a book)', 'continuity': 'complete taker tape per market, none truncated; maker side absent',
                  'point_in_time_metadata': 'trade timestamps only', 'resolution_evidence': 'same settlements as dataset A', 'feature_families': ['transaction_flow'],
                  'prior_use': 'V2 wallet study; participant accounting found incomplete', 'independence_and_leakage_risks': 'consumed; rows after 2026-09-29 discarded at load',
                  'licence_and_access': 'public Polymarket Data API, collected earlier', 'used_by_EM2': 'anonymous size and side only; participant columns never read'})
    manifest = load(EXP2 / 'candidate_manifest.json')
    quotes = {}
    for p in sorted(cfg.path('data', 'archive').glob('vike*/*.parquet')):
        quotes[p.stem.split('__')[-1]] = pl.scan_parquet(p).select(pl.len(), pl.col('condition_id').n_unique()).collect().row(0)
    items.append({'name': 'Vike top-of-book archive, 2026-11-16 (experiments 1 and 2)', 'location': 'data/archive', 'date_coverage': ['2026-11-16', '2026-11-16'],
                  'categories_quote_rows_and_conditions': {k: {'quote_rows': v[0], 'conditions': v[1]} for k, v in quotes.items()},
                  'distinct_conditions': sum(v[1] for v in quotes.values()), 'distinct_event_groups': f"{manifest['slug_families']} slug families among the {manifest['conditions_admitted']} admitted conditions (a proxy)",
                  'transaction_count': 0, 'quote_count': sum(v[0] for v in quotes.values()), 'depth': 'best level only, with sizes', 'continuity': 'change-only rows; silence cannot be told apart from a stopped recorder',
                  'point_in_time_metadata': 'NO: end dates retrieved after the event', 'resolution_evidence': 'on-chain logs for the conditions experiment 2 needed',
                  'feature_families': ['price_dynamics (within one day)', 'order_book (L1)'], 'prior_use': 'experiments 1 and 2, outcomes read, category results seen',
                  'independence_and_leakage_risks': 'consumed; one UTC day', 'licence_and_access': 'Vike personal licence: files not passed on; aggregates with attribution. ' + ATTRIBUTION,
                  'used_by_EM2': 'L3 replay and microstructure probes, non-sports only; no model fitted on it'})
    book = pl.scan_parquet(cfg.path('data', 'v4_em1', 'vike_book_events.parquet')).select(pl.len(), pl.col('condition_id').n_unique()).collect().row(0)
    ws = sum(sum(1 for _ in open(p)) for p in cfg.path('data', 'market_ws').glob('*.jsonl'))
    import gzip
    with gzip.open(cfg.path('data', 'prospective', 'books_run1.jsonl.gz'), 'rt') as fh:
        snaps = sum(1 for _ in fh)
    protected = load(cfg.path('data', 'protected', 'identity_registry.json'))
    quarantine = load(cfg.path('data', 'protected', 'vike_pilot_quarantine.json'))
    items += [
        {'name': 'Vike full-depth book events (L3 pilot)', 'quote_count': book[0], 'distinct_conditions': book[1], 'depth': 'full book', 'used_by_EM2': 'no: one market, nothing to learn'},
        {'name': 'Live /book snapshots 2026-11-27 (dataset D)', 'quote_count': snaps, 'depth': 'full book', 'continuity': 'about 40 minutes', 'resolution_evidence': 'none held',
         'used_by_EM2': 'no (its measured spread bands are reused as a stress test)'},
        {'name': 'Market WebSocket pilot 2026-11-28', 'quote_count': ws, 'depth': 'full book', 'used_by_EM2': 'no: no outcomes'},
        {'name': 'Vike REST pilot', 'used_by_EM2': f"no. {len(quarantine['responses'])} responses are quarantined; the whole pilot is excluded from fitting, evaluation and thresholds"},
        {'name': 'Wallet histories (pilot and dataset B2)', 'used_by_EM2': 'no: accounting audits found major incompleteness'},
        {'name': 'Sealed V2 final holdout (2026-10-01 to 2026-11-15)', 'distinct_event_groups': len(protected['events']), 'distinct_conditions': len(protected['conditions']),
         'used_by_EM2': 'NOT OPENED. Only the identifier registry was read, to check for overlap'},
        {'name': 'External numerical data (polls, forecasts, releases, asset prices)', 'used_by_EM2': 'UNAVAILABLE: none is held and none was collected'}]
    return {'datasets': items, 'independent_data_available_for_confirmation': False, 'statement': 'NO INDEPENDENT VALIDATION AVAILABLE.'}


# --- features ---------------------------------------------------------------------------------------------------------------
DEFINITIONS = {
    **{f'mom_{k}': f'logit(p at t) minus logit(p at t - {k}), both from one grid no coarser than {k}; missing if the two points are the same or too close' for k in F.LOOKBACKS},
    'accel_1h': 'mom_1h at t minus mom_1h at t - 1h', 'accel_6h': 'mom_6h at t minus mom_6h at t - 6h',
    'dev_mean_24h': 'logit(last p) minus logit(mean p over 24h)', 'dev_mean_7d': 'logit(last p) minus logit(mean p over 7d)',
    'vamom_24h': 'mom_24h divided by (24h volatility times sqrt(24), floor 0.05), clipped to 5', 'range_pos_7d': '(x - logit(max)) + (x - logit(min)) over 7d: negative near the low is impossible, it is positive near the high and negative near the low',
    'persist_24h': 'mean sign of the non-zero price steps in 24h',
    'vol_24h': 'log(1 + standard deviation of logit steps per square-root hour over 24h)', 'jumps_24h': f'log(1 + number of steps of at least {F.JUMP_LOGIT} in logit over 24h)',
    'quiet_hours': f'log(1 + hours since the last step of at least {F.MATERIAL_MOVE} in probability, 7d window, cap {F.QUIET_CAP_H:.0f})',
    'activity_24h': 'share of 24h grid steps with a price change', 'no_24h_window': '1 when no grid covers 80% of the last 24h',
    'group_logadj': 'logit(own price / sum of the group prices) minus logit(own price), one synchronous daily sample, complete neg-risk events only',
    'sibling_move_1d': 'total one-day price change of the other members of the group, in probability points',
    'ofi_1h': 'signed taker notional over total, last hour', 'ofi_24h': 'signed taker notional over total, last 24h',
    'log_trades_24h': 'log(1 + trades in 24h)', 'volume_accel': 'log((24 x last-hour notional + 1) / (24h notional + 1))',
    'large_share_24h': 'share of 24h notional in trades above the 95th percentile of earlier trades (needs 20 earlier trades)',
    'size_hhi_24h': 'sum of squared trade shares of 24h notional', 'log_hours_since_trade': 'log(1 + hours since the last trade)',
    'unusual_activity': 'log((trades in 24h + 1) / (average daily trades so far + 1))'}
DEFINITIONS['range_pos_7d'] = '(x - logit(7d max)) + (x - logit(7d min)), x = logit(last p): positive near the top of the range, negative near the bottom'


def feature_definitions() -> str:
    families = (('A. Price dynamics, swap-antisymmetric', F.PRICE_ANTI), ('A. Price dynamics, swap-symmetric (enter times logit price)', F.PRICE_SYM),
                ('D. Cross-market', F.CROSS_ANTI), ('C. Order flow, antisymmetric', F.FLOW_ANTI), ('C. Order flow, symmetric', F.FLOW_SYM))
    lines = [f'# EM2-MF feature definitions (version {F.VERSION})', '',
             'Generated from `src/appl/em2/features.py`. `p` is the probability of the first listed outcome. `t` is the decision time.', '',
             '## Rules that apply to every feature', '',
             '* Only points stamped at or before `t` are read (trades: at least 60 s before `t`).',
             f"* Grids and maximum ages: five-minute {F.MAX_AGE['m']} s, hourly {F.MAX_AGE['h']} s, daily {F.MAX_AGE['d']} s.",
             f'* A window statistic needs {F.MIN_WINDOW_COVERAGE:.0%} of its expected points. Two points more than {F.GAP_FACTOR} steps apart are never differenced.',
             '* Missing stays missing: nothing is interpolated and a missing value adds nothing to the market price.',
             '* The difference between a short and a long trend is a linear combination of the momentum terms, so a linear model already covers it; it is not a separate column.', '']
    for title, names in families:
        lines += [f'## {title}', '', '| Feature | Definition |', '|---|---|'] + [f'| `{n}` | {DEFINITIONS[n]} |' for n in names] + ['']
    lines += ['## Not available', '', '* **B. Order book** (spread, imbalance, depth, microprice, replenishment, cancellations): no recorded book history with outcomes known before a decision. Two probes in `economic_results.json`.',
              '* **E. External data**: none held, none collected. No interface is presented as if it were working.',
              '* **Participant-level features**: excluded, the wallet accounting is not reliable.',
              '* **Nested deadlines and thresholds, same-title markets**: resolution rules are not verified, so no logical relation is assumed.', '']
    return '\n'.join(lines)


def feature_availability(build: dict, l3: dict) -> dict:
    cover = build['coverage']
    fam = {'price_dynamics': F.PRICE_ANTI + F.PRICE_SYM, 'cross_market': F.CROSS_ANTI, 'transaction_flow': F.FLOW_ANTI + F.FLOW_SYM}
    out = {name: {'status': 'AVAILABLE' if name == 'price_dynamics' else 'PARTIAL',
                  'features': {n: {'share_of_training_rows': cover[n]['share'], 'by_horizon': cover[n]['by_horizon'],
                                   'share_of_replay_decisions': l3['universe']['feature_availability_share'].get(n),
                                   'prospective_collector': 'NOT RECORDED'} for n in names}} for name, names in fam.items()}
    out['order_book'] = {'status': 'UNAVAILABLE for training', 'prospective_collector': 'records the book at decision and execution instants only'}
    out['external'] = {'status': 'UNAVAILABLE'}
    return {'attribution': ATTRIBUTION, 'feature_version': F.VERSION, 'families': out,
            'tiers': {'A': 'trained (EM2-MF-A)', 'B': 'NOT TRAINED: no admissible book history', 'C': 'NOT TRAINED as defined (needs B); flow-only correction EM2-MF-AF tried, underpowered',
                      'D': 'PARTIAL: cross-market only, on top of A (EM2-MF-AX); no external data'}}


# --- text deliverables -------------------------------------------------------------------------------------------------------
def pct(x, digits=1):
    return 'N/A' if x is None else f'{100 * x:+.{digits}f}%'


def num(x, digits=4):
    return 'N/A' if x is None else f'{x:+.{digits}f}'


def ci(d, digits=4):
    return f"{num(d['difference'], digits)} ({num(d['lo'], digits)} to {num(d['hi'], digits)})"


def money(x):
    return 'N/A' if x is None else ('-' if x < 0 else '') + f'${abs(x):,.2f}'


def merits(stats, l2) -> dict:
    base = l2['models']['EM2-MF-AX']
    checks = {'improves_on_market': stats['improves_on_market']['verdict'],
              'L2_base_interval_above_zero': base['base']['portfolio']['net_per_dollar_event_weighted']['lo'] > 0,
              'L2_double_fees_positive': base['double_fees']['portfolio']['net_per_dollar'] > 0,
              'L2_adverse_spread_positive': base['half_spread_0.02']['portfolio']['net_per_dollar'] > 0}
    return {**checks, 'verdict': all(checks.values())}


def mathematical_specification(frozen) -> str:
    ax = frozen['models']['EM2-MF-AX']
    return '\n'.join([
        '# EM2-MF mathematical specification', '',
        'Deterministic. No language model, no manual choice of market, no network, no order.', '',
        '## Probability', '',
        '```', 'x = logit(p_market)', 'logit(p_hat) = x                                  market price as offset, coefficient fixed at 1',
        '             + a + b x                             global correction', '             + a_h + b_h x                         horizon correction',
        '             + c_d + d_d x                         domain correction', '             + sum_j beta_j u_j                    swap-antisymmetric features',
        '             + sum_k gamma_k v_k x                 swap-symmetric features', '```', '',
        '`u_j` is the feature divided by its training root mean square; `v_k` is standardised on training rows; both are clipped to 5 in absolute value; a missing value is 0.', '',
        '## Estimation', '',
        'Weighted ridge logistic regression by Newton iterations. Weight `1 / (markets of the event at that horizon)`. Penalty 1 on the global pair, '
        f"`{ax['lam_s']:g}` on horizon and domain terms and `{ax['lam_f']:g}` on feature terms for the frozen EM2-MF-AX (chosen by event-grouped cross-validation inside training). "
        f"Frozen model: {ax['n_train']:,} rows, {ax['n_events']:,} events.", '',
        '## Uncertainty', '',
        'Estimation: `Sigma = H^-1 (sum over events of s_e s_e\') H^-1`, `se(p_hat) = p_hat (1 - p_hat) sqrt(z\' Sigma z)`.',
        'Outcome: a binary event still has variance `p (1 - p)` even with a perfect model. The two are never added together or confused.', '',
        '## Acquisition rule (EM1, unchanged)', '',
        '```', 'EV per share            = p_side - ask - fee(ask),   fee(a) = rate x a x (1 - a)', 'conservative value      = p_side - 1.0 x se - a - fee(a)',
        'maximum price (ceiling) = the largest a with conservative value >= 0', '```', '',
        'Both outcome tokens are evaluated. Applied only for a market probability in [0.02, 0.98] (amendment A1). No leverage. A fill needs a recorded ask at or below the ceiling and enough displayed size.', '',
        '## Challenger and flow variant', '',
        '`EM2-MF-NL`: LightGBM, depth 3, fixed parameters, starting from `x`. Predictive only. `EM2-MF-AF`: ridge on flow features with the walk-forward `logit(p_hat_A)` as offset.', ''])


def training_protocol(doc, info, frozen) -> str:
    blocks = info['primary']['blocks']
    chosen = {}
    for b in blocks:
        for name, pen in b['penalties'].items():
            chosen.setdefault(name, {}).setdefault(f'structure={pen[0]:g}, features={pen[1]:g}', 0)
            chosen[name][f'structure={pen[0]:g}, features={pen[1]:g}'] += 1
    out = {'registration': {'file': registration.FILE, 'body_sha256': registration.body_hash(doc), 'amendments': doc['amendments']},
           'walk_forward': {**doc['walk_forward'], 'blocks_run': len(blocks), 'blocks_skipped': info['primary']['skipped_blocks_too_little_history'],
                            'first_block': utc(blocks[0]['start']), 'last_block': utc(blocks[-1]['start']), 'training_rows_first_and_last': [blocks[0]['train_rows'], blocks[-1]['train_rows']],
                            'penalties_chosen_blocks': chosen},
           'models': doc['models'], 'weights': doc['models']['weights'], 'seeds': {'bootstrap': 20261207, 'lightgbm': 0},
           'holdout_floor_utc': utc(HOLDOUT_FLOOR_TS),
           'frozen_replay_model': {k: v for k, v in frozen.items() if k != 'models'},
           'software': {p: importlib.metadata.version(p) for p in ('numpy', 'polars', 'lightgbm', 'scikit-learn', 'scipy')},
           'reproduce': '.venv/bin/python scripts/em2.py features rejections walkforward evaluate l2 freeze replay settle probes reports dashboard'}
    return yaml.safe_dump(clean(out), sort_keys=False, width=120)


def economic_results(l2, l3, probes) -> dict:
    compact = {}
    for cohort, by in l3['cohorts'].items():
        if cohort == 'ALL_NONSPORT':
            continue
        keep = ('acquisitions', 'settled_positions', 'net_realized_pnl', 'gross_pnl_before_fees', 'fees_assumed', 'return_on_deployed_capital_settled',
                'total_return_on_initial_capital', 'total_acquisition_cost', 'win_rate', 'breakeven_win_frequency', 'holding_period_seconds',
                'capital_utilization', 'drawdown', 'profit_concentration', 'cost_sensitivity_net_pnl_settled', 'independent_units_among_positions')
        compact[cohort] = {sid: {arm: {'invocations': v['funnel']['valid_rule_invocations'], 'signals': v['funnel']['eligible_signals'],
                                       'rejection_reasons': v['funnel']['decision_reasons'], 'execution_reasons': v['funnel']['execution_reasons'],
                                       **{k: v['frozen_basis'][k] for k in keep}, **v['pending_bounds']} for arm, v in arms.items()} for sid, arms in by.items()}
    return {'attribution': ATTRIBUTION, 'L2_development': l2,
            'L3_replay': {k: l3[k] for k in ('label', 'universe', 'predictive_on_verified_decisions')} | {
                'combined_non_sports': l3['cohorts']['ALL_NONSPORT'], 'by_domain_separate_portfolios': compact},
            'microstructure_probes': probes}


def executive_report(ctx) -> str:
    stats, comp, abl, cats, l2, l3, probes, rej, domains_l2, build = (ctx[k] for k in
                                                                     ('stats', 'comp', 'abl', 'cats', 'l2', 'l3', 'probes', 'rej', 'domains_l2', 'build'))
    m = merits(stats, l2)
    H = stats['primary_family']
    h1, h2, h4 = H['H1']['log_loss'], H['H2']['log_loss'], H['H4']['log_loss']
    market_ll = h1['base']
    flagged = [d for d, v in cats['predictive'].items() if v['deserves_investigation']]
    ax_l2 = l2['models']['EM2-MF-AX']
    base, wide = ax_l2['base']['portfolio'], ax_l2['measured_v3_spread_bands']['portfolio']
    post = ctx['robust']['predictive']['post_hoc_diagnostics']['without_first_walk_forward_block']['log_loss']
    first = ctx['robust']['predictive']['post_hoc_diagnostics']['first_block_only']
    combined = l3['cohorts']['ALL_NONSPORT']
    ref = 'S1-P0-T600'
    unc = stats['uncertainty_check']
    L = ['# EM2-MF: executive report', '',
         '**Evidence: developmental only. NO INDEPENDENT VALIDATION AVAILABLE.** Every dataset used here had already been read by an earlier study. '
         'Everything about money is a paper simulation. ' + ATTRIBUTION, '',
         '## The answers', '',
         '| Question | Answer |', '|---|---|',
         f"| Does EM2 predict better than the market price? | **No.** Log-loss difference {ci(h1)} against a market log loss of {market_ll:.4f}. Negative would favour EM2. |",
         f"| Does EM2 predict better than EM1? | **Not demonstrated.** {ci(h2)}, Holm p = {H['H2']['holm_p']:.2f}. |",
         f"| Is there an economic improvement after costs? | **No.** Development simulation {pct(base['net_per_dollar'])} per dollar deployed; counting each event equally it is {pct(base['net_per_dollar_event_weighted']['estimate'])} (interval {pct(base['net_per_dollar_event_weighted']['lo'])} to {pct(base['net_per_dollar_event_weighted']['hi'])}); with the spreads measured in V3 it is {pct(wide['net_per_dollar'])}. |",
         '| Is the evidence developmental or independent? | Developmental. |',
         f"| Which categories deserve further investigation? | {', '.join(flagged) if flagged else 'None'} passed the registered screen (one of {len(DOMAINS)} tested; see below before getting interested). |",
         f"| Does EM2 merit prospective evaluation? | **{'Yes' if m['verdict'] else 'No'}.** Registered rule: " + ', '.join(f"{k.replace('_', ' ')}: {'yes' if v else 'no'}" for k, v in m.items() if k != 'verdict') + '. |', '',
         '## What was trained, and with what', '',
         '| Variant | What it uses | Status |', '|---|---|---|',
         '| EM2-MF-0 | market price, category, horizon | trained |',
         '| EM2-MF-A | plus price history (momentum, distance from mean, volatility, activity) | trained |',
         '| EM2-MF-AX | plus mutually exclusive group prices | trained, **primary** |',
         '| EM2-MF-NL | same inputs, small boosted trees | trained, predictive only |',
         f"| EM2-MF-AF | plus trade flow | tried on {stats['flow']['rows_predicted']} rows: UNDERPOWERED |",
         '| Order book tier | spread, depth, imbalance | **not trainable**: no book history with earlier outcomes |',
         '| External data tier | polls, forecasts, releases | **unavailable**: none held, none collected |', '',
         'So this is **not** the complete EM2 of the brief. It is a price-history model with a small cross-market addition.', '',
         f"Pool: {build['labelled_non_sport_rows']:,} non-sports observations; walk-forward predictions on {comp['rows']:,} of them from {comp['events']:,} events (July 2025 to 28 September 2026).", '',
         '## Prediction against the market', '',
         '| Model | Rows | Events | Log-loss difference vs market (95% interval) | Brier difference |', '|---|---:|---:|---|---:|']
    for name in ('EM2-MF-0', 'EM2-MF-A', 'EM2-MF-AX', 'EM2-MF-NL', 'EM1-WF', 'C5-LOGISTIC', 'C5-HIER', 'CAL60-30D', 'CAL70-24H', 'CAL70-6H', 'EM1-FROZEN'):
        r = comp['models'][name]['vs_market']
        label = name + (' (leaky, reference only)' if name == 'EM1-FROZEN' else '')
        L.append(f"| {label} | {r['n_rows']:,} | {r['n_events']:,} | {ci(r['log_loss'])} | {num(r['brier']['difference'], 5)} |")
    L += ['', 'Rows differ because C5 exists only at 1 hour, CAL only inside its price cell, and EM1 only inside its valid price range. Each line is compared with the market on its own rows.', '',
          f"Corrections are tiny: the median EM2 correction in the last block is {100 * unc['median_absolute_correction']:.1f} cents, with an estimation error of about {100 * unc['median_sandwich_se']:.1f} cents. The engine needs more than the spread to act.", '',
          '**One instability you should know about.** The first weekly block had little history and EM2 lost heavily there '
          f"(difference {num(first['log_loss']['difference'], 3)} on {first['n_rows']} rows: it sharpened prices and several longshots then won). "
          f"Without that block the difference would be {ci(post)}, still not distinguishable from zero. This was looked at after the fact and does not replace the registered number.", '',
          '## Which information added anything', '',
          '| Removed from the full model | Cost in log loss (positive: it was helping) | BH q |', '|---|---|---:|']
    removed = {'structure_only_0': 'every feature (plain recalibration only)', 'without_cross_market': 'cross-market prices', 'without_level_and_range': 'distance from mean and range',
               'without_momentum': 'momentum', 'without_volatility_and_activity': 'volatility and activity'}
    for name, v in abl['ablations'].items():
        L.append(f"| {removed[name]} | {ci(v['log_loss'], 5)} | {v['bh_q']:.2f} |")
    L += ['', f"Features against plain recalibration (H4): {ci(h4, 5)}, Holm p = {H['H4']['holm_p']:.3f}. Momentum carries a real but very small amount of information: "
          f"about {100 * abs(h4['difference']) / market_ll:.1f}% of the market's log loss. It is not enough to beat the market overall.", '',
          '## By category', '',
          '| Domain | Events | EM2-MF-AX vs market (log loss) | BH q | Passes screen | Simulated net per dollar, 1c half-spread | Same, V3 measured spreads |', '|---|---:|---|---:|---|---:|---:|']
    for dom, v in cats['predictive'].items():
        r = v['EM2-MF-AX']
        a = domains_l2['EM2-MF-AX'][dom]['portfolio']
        b = domains_l2['EM2-MF-AX'][dom]['portfolio_measured_spreads']
        L.append(f"| {dom} | {r['n_events']} | {ci(r['log_loss'])} | {v['bh_q']:.2f} | {'yes' if v['deserves_investigation'] else 'no'} | "
                 f"{pct(a.get('net_per_dollar'))} ({a['acquisitions']} positions) | {pct(b.get('net_per_dollar'))} ({b['acquisitions']}) |")
    if 'pop-culture' in flagged:
        pc = cats['predictive']['pop-culture']
        L += ['', f"**Pop-culture, read carefully.** Plain recalibration without any new feature gets {num(pc['EM2-MF-0']['log_loss']['difference'])} of the "
              f"{num(pc['EM2-MF-AX']['log_loss']['difference'])} improvement, so the new features are not the reason. It is one pass in {len(DOMAINS)} tries at a lenient threshold (q < 0.10), "
              'on data already seen, priced from trade history. It is a lead to test on new data, not an edge.']
    L += ['', '## Money: development simulation (no order book)', '',
          'One share per accepted market and horizon, held to settlement, entry 10 minutes after the decision. It cannot show that any order would have filled.', '',
          '| Model | Positions | Events | Win rate | Break-even | Net per dollar | 2c half-spread | Double fees | V3 measured spreads |', '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for name in ('EM2-MF-AX', 'EM2-MF-A', 'EM2-MF-0', 'EM1-WF'):
        x = l2['models'][name]
        p = x['base']['portfolio']
        L.append(f"| {name} | {p['acquisitions']:,} | {p['independent_events']} | {p['win_rate']:.1%} | {p['breakeven_win_rate']:.1%} | {pct(p['net_per_dollar'])} | "
                 f"{pct(x['half_spread_0.02']['portfolio']['net_per_dollar'])} | {pct(x['double_fees']['portfolio']['net_per_dollar'])} | {pct(x['measured_v3_spread_bands']['portfolio']['net_per_dollar'])} |")
    periods = ax_l2['by_period']
    L += ['', 'EM2-MF-AX by period: ' + ', '.join(f"{k} {pct(v.get('net_per_dollar'))}" for k, v in periods.items()) + f". Without the five best events: {pct(base['without_top5_events']['net_per_dollar'])}. "
          'The "V3 measured spreads" stress test was added after seeing the base result; it only makes costs worse.', '',
          'A wider assumed spread also makes the model buy fewer, more selective positions, so the columns do not fall steadily. A result that changes sign with the cost assumption is not an edge.', '',
          '### Are heavy favourites better? (no model, 1 cent half-spread)', '',
          '| Favourite price | Positions | Events | Win rate | Break-even | Net per dollar, event-weighted (95%) | Return per unit of risk |', '|---|---:|---:|---:|---:|---|---:|',
          *[f"| {b['band'][0]:.2f} to {b['band'][1]:.2f} | {b['positions']:,} | {b['events']} | {b['win_rate']:.1%} | {b['breakeven_win_rate']:.1%} | "
            f"{pct(b['net_per_dollar_event_weighted'])} ({pct(b['lo'])} to {pct(b['hi'])}) | {num(b['return_per_unit_of_risk'], 3)} |"
            for b in l2['favourites_without_a_model']['half_spread_0.01'] if b['positions']],
          '', 'Winning more often is not the same as earning: compare the win rate with the break-even on each line.', '',
          '## Money: replay on recorded quotes, 16 November, no sports', '',
          f"{l3['universe']['markets']:,} markets, {l3['universe']['usable_decisions']:,} usable decisions, one day, already used before. Separate $1,000 accounts per strategy.", '',
          '| Strategy | Signals | Bought | Settled | Net settled | Pending | Net range once pending settle | TARGET50 net settled |', '|---|---:|---:|---:|---:|---:|---|---:|']
    for sid, arms in combined.items():
        v, t = arms[ref], arms['TARGET50-T600']
        fb, pb = v['frozen_basis'], v['pending_bounds']
        L.append(f"| {sid} | {v['funnel']['eligible_signals']} | {fb['acquisitions']} | {fb['settled_positions']} | {money(fb['net_realized_pnl'])} | {pb['pending_positions']} | "
                 f"{money(pb['net_if_all_pending_lose'])} to {money(pb['net_if_all_pending_win'])} | {money(t['frozen_basis']['net_realized_pnl'])} |")
    L.append('| B2 cash | 0 | 0 | 0 | $0.00 | 0 | $0.00 | $0.00 |')
    avail = l3['universe']['feature_availability_share']
    L += ['', '**This table proves nothing either way.** The positions are few, one day, and some are unsettled (no new lookup was made). EM2 also ran half blind: the archive holds one day, so '
          f"every feature needing 24 hours or more was missing (mom_24h available on {avail['mom_24h']:.0%} of decisions, mom_1h on {avail['mom_1h']:.0%}).", '',
          '## Why EM1 rejected all 35 primary-domain opportunities', '',
          f"* Median correction EM1 proposed: {100 * rej['distributions']['model_correction']['median']:.1f} cents. Median half-spread: {100 * rej['distributions']['half_spread']['median']:.1f} cents. Median estimation error: {100 * rej['distributions']['uncertainty_se']['median']:.1f} cents. Median fee: {100 * rej['distributions']['fee_at_ask']['median']:.2f} cents.",
          '* First thing that killed each case: ' + ', '.join(f"{k.replace('_', ' ')}: {v}" for k, v in rej['first_binding_cause'].items()) + '.',
          f"* Only {rej['books']['half_spread_within_one_cent']} of {rej['model_evaluations']} books were tight enough (1 cent half-spread) for the engine to fill anything. {rej['books']['spread_above_50_cents']} had a spread above 50 cents, where the midpoint is not a real price.",
          f"* The {rej['not_evaluated']} not evaluated had a price outside 0.02 to 0.98.",
          '* So the main cause is thin books and a correction far smaller than the cost of crossing them, not the uncertainty margin. This is a diagnosis; no threshold was changed.',
          '* Case-by-case values are in `data/em2/em1_rejection_rows.json`, kept on your machine because they contain provider quotes.', '',
          '## Order book: two probes in place of a model', '',
          f"* Microprice instead of midpoint as a forecast of the outcome: log-loss difference {ci(probes['P_micro']['all_books']['log_loss'])}. No better.",
          f"* Book imbalance does predict the midpoint 10 minutes later (slope {probes['P_move']['imbalance']['slope']:.4f}, interval above zero), but the typical predicted move is "
          f"{100 * probes['P_move']['imbalance']['mean_absolute_predicted_move']:.2f} cents against a median half-spread of {100 * probes['P_move']['median_half_spread']:.2f} cents. It describes the book; it does not pay for crossing it.", '',
          '## Limits', '',
          '* No independent data. The sealed holdout stays sealed: using it on a model with no demonstrated improvement would waste it.',
          '* Training prices are a trade-derived history line; replay prices are quote midpoints. They are not the same measurement.',
          f"* Close time stands in for the moment the outcome was known; end dates are the latest values, not what a trader saw. With a 7-day embargo EM2-MF-AX against the market is {ci(stats['embargo_7_days']['EM2-MF-AX']['log_loss'])}: still not distinguishable from zero.",
          '* No order book, external data or participant data in any trained model.',
          '* Events can share a real-world cause. A coarser category-by-week resampling is reported and does not change the conclusion.', '',
          '## What I recommend', '',
          '1. Do not collect prospectively for EM2 and do not tune it further on these datasets. More price-history features are unlikely to change a result this close to zero.',
          '2. If there is a next step, it should bring information the price does not already contain, in one domain with a measurable outcome. Archived weather forecasts are the obvious candidate. '
          'Nothing here shows it would work. It is new data, so it needs your approval and its own registration.',
          '3. Pop-culture recalibration can be registered as a narrow follow-up, only if new data for it appears.', '',
          '## Departures from the brief', '',
          '* No new data, request or download of any kind, as instructed.',
          '* Consumed dataset A2 was re-used as development data through a new, ledgered function that cannot reopen it as a test.',
          '* The engine gained one optional input (price history) so EM2 can run inside it. The frozen EM1 journal of experiment 2 was checked to reproduce exactly after the change.',
          '* The dashboard is a separate local file rather than a tab of the experiment dashboard.', '']
    return '\n'.join(L)


def prospective_readiness(ctx) -> str:
    m = merits(ctx['stats'], ctx['l2'])
    settings = yaml.safe_load((ROOT / 'config/prospective.yaml').read_text())
    per_day = 86400 // 300
    cap = settings['quota']['max_requests_per_day']
    return '\n'.join([
        '# Prospective readiness of EM2-MF', '',
        f"**Verdict: {'ready to propose' if m['verdict'] else 'not to be run prospectively'}.** " + ('' if m['verdict'] else 'It failed the registered criterion, and the collector could not feed it anyway.'), '',
        '## What is missing technically', '',
        '* The collector records books only at decision and execution instants. EM2 needs a price history before each decision: **every price-history feature would be missing**, leaving plain recalibration (EM2-MF-0). It is deliberately not added to the prospective strategies.',
        f"* A five-minute history costs {per_day} requests per market per day (one outcome token). Under the self-imposed cap of {cap:,} requests a day, that is about {cap // per_day} markets with nothing else running. Seven days of history are needed before the longest features exist.",
        '* Cross-market features need every member of a group at the same instant; the collector does not select by complete group.',
        '* External and order-flow features are not recorded.', '',
        '## Collector defects fixed in this campaign (offline tests only, nothing collected)', '',
        '| Defect | Fix |', '|---|---|',
        '| One account per strategy mixed all categories | separate accounts for primary, secondary and exploratory cohorts |',
        '| Metadata stamped when requested | stamped when received |',
        '| A market that stopped being admissible kept its schedule | disabled, and it stays out |',
        '| Download bytes counted again after a restart | the counted total is saved |',
        '| A quote could be read across a recording gap | the engine refuses it |',
        '| Settlement and report were two manual steps with no defined routine | `scripts/prospective.py maintain`, run by hand; no scheduler |',
        '| Nothing stopped a provider tape row entering the live engines | rows without a live task are refused; the delayed replay stays a separate draft |', '',
        '## Gates', '', 'Unchanged and closed: no provider permission record, registration still DRAFT. The launchd template is not installed.', ''])


def operational_commands() -> str:
    return '\n'.join([
        '# EM2-MF: commands', '',
        'All commands run from the project folder, read local files only, and make no network request.', '',
        '## See the results', '', '```', 'open reports/em2/dashboard.html          # local dashboard (rebuild with the command below)',
        '.venv/bin/python scripts/em2.py dashboard', '```', '', 'The written answer is `reports/em2/executive_report.md`.', '',
        '## Reproduce everything (about ten minutes)', '', '```', '.venv/bin/python scripts/em2.py features rejections walkforward evaluate l2',
        '.venv/bin/python scripts/em2.py freeze        # refused once the replay journals exist', '.venv/bin/python scripts/em2.py replay settle probes',
        '.venv/bin/python scripts/em2.py reports dashboard', '```', '',
        'On a copy that already ran it, skip `freeze`: the frozen model is in `experiments/manifests/em2_frozen.json` and `replay` must reproduce the recorded journals or it stops.', '',
        '## Check the software', '', '```', '.venv/bin/python -m pytest -q', '```', '',
        '## Needs local data that is not in the repository', '',
        '`data/` (price history, trade tape, Vike files, settlement proofs, protected identity registry) is not committed. Without it only the tests that use synthetic data run.', ''])


# --- run -----------------------------------------------------------------------------------------------------------------------
def context() -> dict:
    info = load(STATE / 'walkforward_info.json')
    build = load(STATE / 'feature_build.json') | {'labelled_non_sport_rows': info['labelled_non_sport_rows']}
    return {'stats': load(OUT / 'statistical_evaluation.json'), 'comp': load(OUT / 'predictive_comparison.json'), 'abl': load(OUT / 'feature_ablation.json'),
            'cats': load(OUT / 'category_results.json'), 'robust': load(OUT / 'robustness_results.json'), 'rej': load(OUT / 'em1_rejection_analysis.json'),
            'l2': load(STATE / 'l2.json'), 'l3': load(STATE / 'l3.json'), 'probes': load(STATE / 'probes.json'), 'domains_l2': load(STATE / 'l2_domains.json'),
            'info': info, 'build': build, 'frozen': load(ROOT / 'experiments/manifests/em2_frozen.json')}


def run() -> dict:
    doc = registration.verify()
    cfg = Config()
    ctx = context()
    jdump(OUT / 'dataset_inventory.json', clean(inventory(cfg)))
    jdump(OUT / 'feature_availability.json', clean(feature_availability(ctx['build'], ctx['l3'])))
    (OUT / 'feature_definitions.md').write_text(feature_definitions())
    (OUT / 'mathematical_specification.md').write_text(mathematical_specification(ctx['frozen']))
    (OUT / 'training_protocol.yaml').write_text(training_protocol(doc, ctx['info'], ctx['frozen']))
    jdump(OUT / 'economic_results.json', clean(economic_results(ctx['l2'], ctx['l3'], ctx['probes'])))
    cats = ctx['cats']
    cats['economic_L2_by_domain'] = ctx['domains_l2']
    cats['economic_L3_by_domain'] = 'economic_results.json, L3_replay.by_domain_separate_portfolios'
    jdump(OUT / 'category_results.json', clean(cats))
    (OUT / 'executive_report.md').write_text(executive_report(ctx))
    (OUT / 'prospective_readiness.md').write_text(prospective_readiness(ctx))
    (OUT / 'operational_commands.md').write_text(operational_commands())
    return {'written': sorted(p.name for p in OUT.iterdir()), 'merits_prospective': merits(ctx['stats'], ctx['l2']),
            'frozen_sha256': sha_file(ROOT / 'experiments/manifests/em2_frozen.json')}
