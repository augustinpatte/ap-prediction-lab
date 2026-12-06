"""Data access resolution campaign (2026-12-06). Local files only: NO provider request is made by this script.

Writes reports/data_access_resolution/:
  protected_admissibility.json   identity-level audit of experiments 1 and 2 against the sealed V2 final holdout (counts only)
  access_estimates.json          request arithmetic for the Vike REST route and resource estimates for prospective recording
  source_register.json           every candidate source with one of the four required status labels
and the prose files, whose numbers are all read from the JSON above or from earlier result files.
The identity registry itself (ids) stays in data/protected/ (ignored by git); only its hash is reported.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from appl.multi_strategy.holdout_identity import END_MARGIN_DAYS, PROTECTED, ProtectedRegistry, classify

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports/data_access_resolution'
STATUS = ('VERIFIED AVAILABLE', 'AVAILABLE BUT LIMITED', 'AUTHORIZATION REQUIRED', 'UNAVAILABLE')
READ = 'read 2026-12-06'


def jload(p):
    return json.loads((ROOT / p).read_text())


def jdump(p, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1, sort_keys=True) + '\n')


# --- 1. protected data ---------------------------------------------------------------------------------------------------
def protected_audit():
    src = ROOT / 'data/protected/priceset/events.jsonl'
    reg = ProtectedRegistry.from_priceset_events(src)
    reg_path = ROOT / 'data/protected/identity_registry.json'
    reg_path.write_text(json.dumps(reg.to_json(), sort_keys=True))
    out = {'registry': {'events': len(reg.events), 'conditions': len(reg.conditions), 'tokens': len(reg.tokens),
                        'slug_families': len(reg.families), 'recurring_series_stems': len(reg.stems),
                        'sha256': hashlib.sha256(reg_path.read_bytes()).hexdigest(), 'local_file': 'data/protected/identity_registry.json (not committed)'},
           'source_rule': {'file': 'config/preregistration_v2.yaml', 'keys': ['splits_A.final', 'final_holdout', 'sampling_A.window_scheduled_end'],
                           'text': 'events are assigned by the scheduled end of the event; a market never changes split; final = scheduled end 2026-10-01 to 2026-11-15, '
                                   'sealed, outcomes stored apart, opened once and only for frozen candidates',
                           'listing_is_a_sample': 'the listing took the first K events per (tag, day), so the listed identities are a SAMPLE of the sealed set; '
                                                  'the date rule is needed for the rest, and the date rule alone misses identities, edited end dates and related series'},
           'registered_observation_rule': 'config/preregistration_multi_strategy.yaml protected_holdout: any candidate observation date inside the window is refused for outcome access (unchanged)',
           'proposed_tightening': {'end_margin_days': END_MARGIN_DAYS, 'status': 'PROPOSED, needs an amendment written before any new data is read',
                                   'reason': 'the V2 listing keeps only the latest scheduled end, and in experiment 2 resolution times ranged from 166 hours before to 34.8 hours after the provider end date (n=1240)'}}
    ms2 = jload('data/multi_strategy2/candidate_manifest.json')
    reasons: dict[str, int] = {}
    admissible = 0
    by_margin = {0: 0, 1: 0, 2: 0}
    lo0, hi0 = datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp(), datetime(2026, 11, 16, tzinfo=timezone.utc).timestamp()
    for m in ms2['markets']:
        ok, why = classify(reg, condition_id=m['id'], token_ids=m['tokens'], slug=m['slug'], scheduled_end=m['end'],
                           observation_dates=['2026-11-16'])
        admissible += ok
        for w in why:
            reasons[w] = reasons.get(w, 0) + 1
        for k in by_margin:
            if lo0 - k * 86400 <= m['end'] < hi0 + k * 86400:
                by_margin[k] += 1
    out['experiment_2'] = {'markets': len(ms2['markets']), 'refused_by_identity': sum(v for k, v in reasons.items() if k.startswith('identity')),
                           'refusal_counts': reasons, 'admissible_under_proposed_rule': admissible,
                           'ends_inside_window_widened_by_margin_days': {str(k): v for k, v in by_margin.items()},
                           'reading': 'No condition or token of experiment 2 is a protected identity. The sealed outcomes were never opened by it. Under the proposed '
                                      'margin, markets ending on 16 and 17 November would be refused: this is the cost of the rule and is the owner decision. '
                                      'Related recurring series are flagged, not removed, because the experiment is finished and the holdout stayed sealed.'}
    p1 = ROOT / 'reports/multi_strategy_economic/candidate_manifest.json'
    if p1.exists():
        e1 = json.loads(p1.read_text())
        hit = sum(1 for m in e1['markets'] if str(m['id']).lower() in reg.conditions or set(map(str, m.get('tokens', []))) & reg.tokens)
        out['experiment_1'] = {'markets': len(e1['markets']), 'protected_identity_hits': hit}
    return out


# --- 2. estimates --------------------------------------------------------------------------------------------------------
def estimates():
    fc = jload('reports/domain_specific_research/coverage_forecast.json')
    pw = jload('reports/domain_specific_research/statistical_power.json')
    led = jload('data/download_ledger.json')['entries']
    used = sum(e['bytes'] for e in led)
    prof = jload('data/resource_profile.json')
    cap = {'cumulative_gb': prof['max_download_gb'], 'storage_gb': prof['max_storage_gb'], 'daily_gb': 5.0, 'session_gb': 2.0}
    active = sum(f.stat().st_size for f in (ROOT / 'data').rglob('*') if f.is_file())
    # ---- Vike REST route (arithmetic on documented parameters; quota rule from the pricing page and the observed quota header)
    quota, reserve, horizons, tokens = 400, 25, 5, 2
    fam_ratio = jload('data/multi_strategy2/candidate_manifest.json')['slug_families'] / jload('data/multi_strategy2/candidate_manifest.json')['conditions_admitted']
    rest = {'daily_quota': quota, 'reserve_kept_by_existing_code': reserve, 'usable_per_day': quota - reserve, 'registered_horizons': horizons,
            'tokens_per_market': tokens, 'cluster_per_condition_ratio': round(fam_ratio, 3),
            'ratio_source': 'experiment 2 candidate manifest, ALL categories (slug families / admitted conditions); priority categories may differ (ASSUMPTION)',
            'routes': {}}
    for route in ('orderbook_one_token_per_call', 'events_batched'):
        for g in ((1,) if route.startswith('orderbook') else (1, 5, 20)):
            for m in (1.0, 0.25):
                per = horizons * tokens + m if route.startswith('orderbook') else horizons / g + m
                mk_day = (quota - reserve) / per
                key = f'{route}|markets_sharing_a_decision_instant={g}|metadata_requests_per_market={m}'
                rest['routes'][key] = {'requests_per_market': round(per, 2), 'markets_per_quota_day': round(mk_day, 1),
                                       'clusters_per_quota_day': round(mk_day * fam_ratio, 1),
                                       'clusters_30_quota_days': round(mk_day * fam_ratio * 30), 'clusters_60_quota_days': round(mk_day * fam_ratio * 60),
                                       'clusters_90_quota_days': round(mk_day * fam_ratio * 90)}
    rest['assumptions'] = ['/events accepts up to 100 token ids and a window up to 24 hours, so one call can serve several markets only if they share a decision instant (ASSUMPTION about end-time clustering; 1 is the pessimistic case)',
                           'metadata_requests_per_market 1.0 = single lookups; 0.25 = list sweeps where a quarter of the rows are useful (ASSUMPTION)',
                           'no category field exists in the REST routes: category would come from slug words or from outside the provider, which is unsolved',
                           'plan rights to /events and /orderbook are NOT stated by the provider and have NOT been tested']
    # ---- prospective recording (design A: scheduled book snapshots at decision instants; design B: continuous stream)
    cond = fc['conditions_present_on_2026-11-16']
    prim = cond['politics'] + cond['geopolitics'] + cond['tech_ai'] + cond['economy']
    scale = prim / (cond['politics'] + cond['tech_ai'])
    inst_base = fc['scenarios']['literal_two_day_plan']['politics_and_tech_instants_total_5_registered_horizons']
    inst_day = inst_base * scale
    req_bytes = [e['bytes'] / int(e['note'].split('requests=')[1].split()[0]) for e in led if e['label'] == 'V3.1 orderbook sample s1'][0]
    lst_bytes = [e['bytes'] for e in led if e['label'] == 'EM1 category discovery probe'][0]
    cap_file = ROOT / 'data/market_ws/market_1795883536149570000.jsonl'
    raw = cap_file.read_bytes()
    lines = raw.count(b'\n')
    gz = len(gzip.compress(raw))
    polls = 2
    meta_calls = 8
    a_day = inst_day * tokens * polls * req_bytes + meta_calls * lst_bytes
    rows = fc['storage_by_domain_l1_quotes']
    l1_rows = sum(rows[k]['l1_rows_mean_per_day_broad_period'] for k in ('politics', 'geopolitics', 'tech_ai', 'economy'))
    pros = {'primary_categories': ['politics', 'geopolitics', 'tech_ai', 'economy'], 'conditions_present_one_day': prim,
            'decision_instants_per_day_forecast': round(inst_day, 1),
            'instants_basis': f'{inst_base} instants per day for politics+tech (forecast file) scaled by conditions {prim}/{cond["politics"] + cond["tech_ai"]}; FORECAST, ASSUMPTION that one day is typical',
            'measured_bytes_per_book_request': round(req_bytes), 'measured_source': 'ledger entry V3.1 orderbook sample s1 (bytes / requests)',
            'metadata_listing_bytes_each': lst_bytes, 'assumed_metadata_listings_per_day': meta_calls,
            'assumed_polls_per_token_per_instant': polls,
            'independent_clusters_per_day_range': [round(inst_day * fam_ratio / 5, 1), round(inst_day * fam_ratio, 1)],
            'cluster_range_basis': 'instants x family ratio, divided by 1 (every instant a different cluster) to 5 (one cluster seen at all five horizons)',
            'designs': {}}
    cum_left = cap['cumulative_gb'] - used / 1e9
    for name, daily_dl, daily_store in (
            ('A_scheduled_snapshots', a_day, a_day * gz / len(raw)),
            ('B_continuous_stream_factor1', l1_rows * 1 * len(raw) / lines, l1_rows * gz / lines),
            ('B_continuous_stream_factor3', l1_rows * 3 * len(raw) / lines, l1_rows * 3 * gz / lines)):
        d = {'download_gb_per_day': round(daily_dl / 1e9, 3), 'compressed_storage_gb_per_day': round(daily_store / 1e9, 3),
             'within_daily_cap': daily_dl / 1e9 <= cap['daily_gb'], 'days': {}}
        for n in (30, 60, 90):
            d['days'][str(n)] = {'download_gb': round(daily_dl * n / 1e9, 2), 'storage_gb': round(daily_store * n / 1e9, 2),
                                 'fits_cumulative_allowance_left': daily_dl * n / 1e9 <= cum_left, 'fits_storage_cap_with_current_data':
                                 daily_store * n / 1e9 + active / 1e9 <= cap['storage_gb'],
                                 'clusters_range': [round(n * pros['independent_clusters_per_day_range'][0]), round(n * pros['independent_clusters_per_day_range'][1])]}
        pros['designs'][name] = d
    pros['stream_measure'] = {'file': 'data/market_ws/market_1795883536149570000.jsonl', 'events': lines, 'raw_bytes_per_event': round(len(raw) / lines),
                              'gzip_bytes_per_event': round(gz / lines), 'l1_rows_per_day_primary_categories': round(l1_rows),
                              'note': 'the stream capture includes initial full-book dumps, so bytes per event are an upper-ish bound; the l1 row count proxies top-of-book changes'}
    pros['gap_detection'] = 'the stream has no documented sequence numbers (reports/data_completion/websocket_integration.json), so gaps cannot be proven absent; scheduled snapshots make a gap a missed scheduled poll'
    power = {'clusters_needed_single_test_observed_sd': {k: pw['clusters_needed']['observed_EM1_cluster_return_sd|single_test_0.05'][k]
                                                          for k in ('1pct_net_advantage', '2pct_net_advantage', '3pct_net_advantage')},
             'status': 'PROVISIONAL: the sd comes from 46 sports-heavy clusters; recompute when priority-category clusters exist'}
    return {'resources': {'cumulative_used_gb': round(used / 1e9, 3), 'cumulative_cap_gb': cap['cumulative_gb'], 'cumulative_left_gb': round(cum_left, 2),
                          'active_storage_gb_now': round(active / 1e9, 2), **{k + '_cap': v for k, v in cap.items() if k not in ('cumulative_gb',)}},
            'vike_rest_route': rest, 'prospective_recording': pros, 'power_reference': power,
            'vike_free_day_evidence': {'served': ['2026-11-16 (8 category files, experiment 2; politics and tech earlier)'],
                                       'refused': ['2026-11-17 politics, HTTP 403, requested 2026-12-06 01:33 UTC, 19 days after the file date'],
                                       'reading': 'The refusal came when the file was 19 days old, so the "older than 14 days" part is not what refused it. A plain rolling cutoff would have served it. '
                                                  'The remaining readings are a fixed or lifetime allowance of days already used, or a published list we cannot see. Not distinguishable without the provider.'}}


# --- 3. source register --------------------------------------------------------------------------------------------------
def sources():
    S = []

    def add(i, name, status, quotes, window, **kw):
        assert status in STATUS
        S.append({'id': i, 'name': name, 'status': status, 'executable_quotes': quotes, 'protected_window': window, **kw})
    add('vike_parquet_free', 'Vike archive Parquet files, free plan', 'AVAILABLE BUT LIMITED', 'yes (l1_quotes best bid/ask with sizes; book_events full depth)',
        'files dated 2026-10-01..2026-11-15 would be refused by the registered rule',
        evidence='pricing page: "Free plan: 2 days in Parquet files older than 14 days"; served 2026-11-16 only; 2026-11-17 refused with HTTP 403 on 2026-12-06',
        licence='personal non-commercial; research is personal use; files not for passing on; aggregates, charts, tables and up to 100 rows per publication with "(c) Vike (vike.io)"',
        next='written clarification from Vike; no further file requests')
    add('vike_rest_events_orderbook', 'Vike REST /events (24 h windows, up to 100 tokens) and /orderbook (book at or before an instant, 25 levels)', 'AUTHORIZATION REQUIRED',
        'yes (best_bid/best_ask since 2026-11-05 18:02 UTC, depth arrays; sizes of best level only inside the depth arrays)', 'dates inside the window refused by rule',
        evidence='docs state cost 1 request per call and history from 2026-07-25; no plan or age restriction is printed for these two routes; the same page says full history is the Parquet archive',
        licence='same Terms section 7', next='ask Vike in writing whether free-plan REST history is permitted for research; do not use it to get around the Parquet limit before the answer')
    add('vike_markets_settlements', 'Vike /markets, single lookups and /settlements/bulk', 'VERIFIED AVAILABLE', 'no (metadata and settlement block pointers)',
        'bulk settlements are outcome-bearing: used only after journals are frozen', evidence='used in experiments 1 and 2; 400 requests a day; 146 lookups remain',
        licence='same Terms', next='finish 146 lookups after the 2026-12-07 00:00 UTC reset')
    add('vike_files_addon', 'Vike Files add-on ($25 a month)', 'UNAVAILABLE', 'yes', 'n/a', evidence='pricing page: "Opens soon"; costs money; not authorised',
        licence='n/a', next='none unless the owner raises the no-spend rule')
    add('polymarket_gamma_metadata', 'Polymarket Gamma API: event ids, tags, end dates', 'AUTHORIZATION REQUIRED', 'no',
        'identity and end date checks need it', evidence='docs: "Public market data is available without credentials"; ToS silent on research; section 4.2 bars robots and scrapers "from the Site, any other Interface" and treats API use as use of an Interface',
        licence='ToS personal licence in 5.1; no data or research clause', tos_risk='low to medium', next='written permission request (see inquiries); project gate stays closed until then')
    add('polymarket_prices_history', 'Polymarket CLOB /prices-history (price line, no bid or ask)', 'AUTHORIZATION REQUIRED', 'no (trade-derived price line)', 'protected events stay sealed',
        evidence='docs: explicit windows up to 15 days; one-minute data kept at least 7 days, five-minute at least 60 days, three and twelve hour permanent. Used in V2 under an earlier owner decision',
        licence='as above', tos_risk='low to medium', next='covered by the same permission request')
    add('polymarket_book_poll', 'Polymarket CLOB /book scheduled snapshots (current books only)', 'AUTHORIZATION REQUIRED', 'yes (actual bid, ask, sizes)', 'prospective, so outside the sealed window by construction (after 2026-11-15)',
        evidence='documented without credentials; no rate limit numbers published; no rule on storing what you record', licence='as above', tos_risk='medium',
        next='permission request; existing foreground collector `appl v3-collect` is the base')
    add('polymarket_ws_market', 'Polymarket market WebSocket (continuous)', 'AUTHORIZATION REQUIRED', 'yes (every change)', 'prospective',
        evidence='public channel, no authentication stated, no connection limit stated; no sequence numbers, so gaps cannot be proven absent', licence='as above', tos_risk='medium to higher (automated, continuous)',
        next='permission request; not needed if scheduled snapshots suffice')
    add('polymarket_orders', 'Placing orders from the United States', 'UNAVAILABLE', 'n/a', 'n/a', evidence='geoblock doc: United States is close-only; ToS: trading not permitted for US residents, "THERE ARE NO EXCEPTIONS"',
        licence='n/a', next='never; outside the project')
    add('polymarket_institute', 'Polymarket Institute researcher guide (institute.polymarket.com/data)', 'AUTHORIZATION REQUIRED', 'unknown', 'unknown',
        evidence='the page answered HTTP 403 to our reader on 2026-12-06 and was not retried or worked around; its content is UNREAD. No Institute text or contact appears in the docs or Terms',
        licence='unknown', next='owner opens the page in a browser and pastes what it says about researcher access and the contact')
    add('hf_trentmkelly', 'Hugging Face trentmkelly/polymarket_historical_data (52.9 GB)', 'AVAILABLE BUT LIMITED', 'yes (v2_quotes, book snapshots, deltas)',
        'v2 products start 2026-11-13 and run into the protected window: refused; v1 market_snapshots are sparse and filtered',
        evidence='CC BY 4.0 "applies to rights the maintainer is authorized to license"; card: "does not establish complete upstream coverage"; legacy pause from 2026-11-13T14:01:23Z; huggingface.co is not on the allowlist',
        licence='CC BY 4.0, upstream terms not stated', next='metadata-only pilot after the owner approves a new allowlist host; not before')
    add('hf_sii_wangzj', 'Hugging Face SII-WANGZJ/Polymarket_data (279 GB, per-file)', 'AVAILABLE BUT LIMITED', 'no (fills only)',
        'ends 2026-10-04, so almost entirely before the window; markets.parquet carries outcome columns: project them out',
        evidence='MIT; event_id present; no category column; trades.parquet 45.8 GB exceeds the 2 GB session cap unless column and row-group reads work (not verified)',
        licence='MIT, upstream Polymarket terms not checked', next='calibration research only; a new dataset means new splits, holdout and registration')
    add('hf_timeseventeen', 'Hugging Face TimeSeventeen/Polymarket-v1 (about 49 to 53 GB)', 'AVAILABLE BUT LIMITED', 'no ("None of the layers include order-book snapshots")',
        'ends 2026-04-28: outside the window', evidence='CC BY 4.0; category and category_refined fields (values not read); neg_risk_market_id; resolutions in CTF/',
        licence='CC BY 4.0', next='calibration research only; check category values before any download')
    add('hf_envio_onchain', 'Hugging Face moose-code/polymarket-onchain-v1 (127 GB)', 'AVAILABLE BUT LIMITED', 'no (fills and per-token aggregates)', 'ends April 2026',
        evidence='CC BY 4.0 with attribution to Envio; Polymarket v1 exchange only', licence='CC BY 4.0', next='calibration research only; not a priority')
    add('hf_marketlens_resolved', 'Hugging Face marketlens/polymarket-resolved-markets (635k rows)', 'AVAILABLE BUT LIMITED', 'no', 'sample rows resolve 2026-02; full range unconfirmed',
        evidence='CC BY 4.0; category, series, outcome columns; no prices', licence='CC BY 4.0', next='metadata and category reference only')
    add('marketlens_github_sample', 'Marketlens GitHub sample', 'AVAILABLE BUT LIMITED', 'yes', 'dates 2026-06-12..2026-09-10',
        evidence='seven events, about 231 MB, none political; already evaluated in the first campaign; full archive is a metered API', licence='CC BY 4.0', next='none')
    add('rocklabs', 'rocklabs-io polymarket-dataset (book snapshots, price changes)', 'AUTHORIZATION REQUIRED', 'yes (book and price_change with best_bid/best_ask)',
        'covers the window: needs identity filtering before any read',
        evidence='README: "we no longer offer unconditional free downloads"; access by application with a testable hypothesis and a commitment to share findings; hourly files of about 2 to 3 GB, which exceeds the 2 GB session cap; no per-market extraction',
        licence='"academic and research purposes", LICENSE file unread', next='ask whether per-market extraction exists before applying; otherwise unusable under our caps')
    add('telonex', 'Telonex historical data', 'AVAILABLE BUT LIMITED', 'yes (quotes and order book channels listed, from 2025-10-11)', 'covers the window',
        evidence='free trial: "5 file downloads total"; free market and tag datasets; proprietary terms allow personal research, bar redistribution; schema unread; host not allowlisted',
        licence='proprietary, personal research allowed', next='read the schema and the file granularity before spending any of the 5 downloads')
    add('polyorderbooks', 'PolyOrderbooks hosted API', 'UNAVAILABLE', 'yes', 'n/a', evidence='crypto only; politics "not covered yet"; free tier has 3 days of history', licence='unread', next='none')
    add('jon_becker', 'Jon-Becker/prediction-market-analysis (36 GiB archive)', 'UNAVAILABLE', 'no (trades)', 'unknown',
        evidence='one data.tar.zst of 36 GiB: cannot be taken in 2 GB sessions; no quotes', licence='MIT code, data licence unstated', next='none under the current resource profile')
    add('pmxt', 'PMXT archive', 'UNAVAILABLE', 'unknown', 'unknown', evidence='archive.pmxt.dev timed out twice on 2026-12-06; contents unverified', licence='unknown', next='none')
    add('kalshi_historical', 'Kalshi historical API', 'AVAILABLE BUT LIMITED', 'no (candlesticks and trades; no historical order book listed)', 'n/a (different venue)',
        evidence='docs list /historical/markets, /trades, candlesticks; terms not stated on the page', licence='unread', next='a different venue is a new hypothesis, not this campaign')
    add('polygon_rpc', 'Polygon JSON-RPC (settlement proofs)', 'VERIFIED AVAILABLE', 'no', 'outcome-bearing, used after journals are frozen', evidence='used in experiments 1 and 2', licence='endpoint terms', next='none')
    return S


# --- 4. prose ------------------------------------------------------------------------------------------------------------
def write_reports(pa, es, src):
    r, p, v = es['resources'], es['prospective_recording'], es['vike_rest_route']
    ex2 = pa['experiment_2']
    fc = jload('reports/domain_specific_research/coverage_forecast.json')
    prio_adm = sum(fc['experiment_2_priority_admitted_conditions_one_day'][k] for k in ('politics', 'geopolitics', 'tech_ai', 'economy'))
    n_lookups = jload('reports/multi_strategy_2/settlement_status.json')['not_yet_looked_up']
    inst1 = fc['scenarios']['literal_two_day_plan']['politics_and_tech_instants_total_5_registered_horizons']
    rows = '\n'.join(f"| {s['name']} | {s['status']} | {s['executable_quotes']} | {s['evidence']} |" for s in src)
    A, B1, B3 = (p['designs'][k] for k in ('A_scheduled_snapshots', 'B_continuous_stream_factor1', 'B_continuous_stream_factor3'))
    rest_rows = '\n'.join(f"| {k.split('|')[0]} | {k.split('|')[1].split('=')[1]} | {k.split('|')[2].split('=')[1]} | {x['markets_per_quota_day']} | {x['clusters_per_quota_day']} | {x['clusters_30_quota_days']} / {x['clusters_60_quota_days']} / {x['clusters_90_quota_days']} |"
                          for k, x in v['routes'].items())
    pr = lambda d, n: f"{d['days'][n]['download_gb']} GB download, {d['days'][n]['storage_gb']} GB stored, {d['days'][n]['clusters_range'][0]} to {d['days'][n]['clusters_range'][1]} clusters"
    need = es['power_reference']['clusters_needed_single_test_observed_sd']
    (OUT / 'decision_report.md').write_text(f"""# Data access resolution: decision report (2026-12-06)

Status: **decision report for the owner. No file was requested from any provider, no message was sent, no strategy parameter or registration was changed.**
All figures below are generated by `scripts/data_access_resolution.py` from local result files and are in `access_estimates.json`,
`protected_admissibility.json` and `source_register.json`. Provider facts are quoted from public pages read on 2026-12-06 and are only as good as those pages.

## Answer in five lines
1. **Vike's "2 days" is not defined anywhere, and our own evidence contradicts the simple reading.** 2026-11-16 was served. 2026-11-17 was refused (HTTP 403) on 2026-12-06 when it was 19 days old, so the "older than 14 days" test did not refuse it. Only the provider can say why. No further file request will be made.
2. **The best zero-cost route to executable quotes is prospective recording of scheduled book snapshots on Polymarket's public read endpoints, but it needs written permission first.** The Terms are silent on research and recording and bar "robots, crawlers" on any "Interface", which they say includes an API. Cost is small: about {A['download_gb_per_day']} GB a day.
3. **A second route exists inside Vike but is not cleared:** the REST routes `/events` and `/orderbook` print no plan restriction. They have no category field and cost requests, so they are a fallback, and are not to be used to get around the Parquet limit before Vike answers.
4. **Free transaction archives exist for calibration research only** (no bid or ask). They cannot establish what could have been bought.
5. **Reachable independent events are far below the need.** Even the best route reaches roughly {A['days']['90']['clusters_range'][0]} to {A['days']['90']['clusters_range'][1]} clusters in 90 days, against {need['3pct_net_advantage']} to {need['1pct_net_advantage']} needed to detect 3 to 1 percent (provisional variance). The honest ceiling is ruling out large effects.

## 1. Verified Vike access conditions
* Free plan: 400 requests a day, resets 00:00 UTC; 100 a minute; 20,000 an hour. Asking for a file link is one request, downloading it is not.
* Pricing page, only sentence on the archive: "Free plan: 2 days in Parquet files older than 14 days". The Files add-on ($25 a month) reads "Opens soon".
* Observed: {es['vike_free_day_evidence']['served'][0]}; {es['vike_free_day_evidence']['refused'][0]}.
* Terms section 7: personal non-commercial use; research and trading your own capital are personal use; do not publish bulk data; up to 100 rows per publication with the credit line; files are not for passing on.
* Free accounts on one IP address share one daily allowance.

## 2. Remaining Vike ambiguity
{es['vike_free_day_evidence']['reading']}
Not stated anywhere: whether "2 days" is lifetime, per period or a window; which two days; whether the 14 days is measured from the file date or the publication; any academic programme; which REST routes are plan-gated. The 403 body was not preserved in our files, only its summary. Inquiry 1 asks all of this.

## 3. Polymarket academic research access
* The Institute page answered 403 to our reader and is **unread**. It was not retried or routed around. Owner: please open https://institute.polymarket.com/data in a browser and paste the access and contact sections.
* Terms (effective 2026-08-11): no research, academic, non-commercial or data licence clause; section 4.2 bars robots, crawlers and similar tools to "scrape" from "the Site, any other Interface, or Features", and the notice at the top defines use of an Interface as including "connecting via an API". Section 1 limits restricted-jurisdiction users (the United States is listed for trading) to "Content Features". Nothing says whether reading public data through the API is a Content Feature.
* Docs: public market data and books are "available without credentials". No numeric rate limits are published for Gamma, CLOB or Data API. The market WebSocket needs no authentication and states no connection limit.

| Activity | Documented as public | Terms position for a US student | Project status |
|---|---|---|---|
| Public market metadata (Gamma) | yes, no credentials | silent on research; scraping clause unclear for APIs; risk low to medium | AUTHORIZATION REQUIRED (gate open) |
| Historical prices (`/prices-history`) | yes, windows up to 15 days | as above | AUTHORIZATION REQUIRED |
| Current order books (`/book`) | yes | as above, risk medium | AUTHORIZATION REQUIRED |
| Automated prospective recording (scheduled or WebSocket) | yes, no credentials | nothing on recording or storing; "robots, crawlers" clause applies most directly; risk medium to higher | AUTHORIZATION REQUIRED |
| Placing orders | no | not permitted for US residents, "no exceptions" | UNAVAILABLE, never |

This is a reading of public text, not legal advice. The project gate stays closed until the owner has a written answer.

## 4. Legitimate alternative datasets
Full register with licences in `source_register.json`. Summary (status, executable quotes?):

| Source | Status | Executable quotes | Key evidence |
|---|---|---|---|
{rows}

Transaction archives (SII-WANGZJ, TimeSeventeen, Envio) support calibration of prices against outcomes, in 2022 to 2026, with event identifiers. They cannot show what price was available to buy. Using any of them is a new dataset: new splits, holdout and registration. None may be downloaded before sizes and column-level reads are verified; huggingface.co is not on the allowlist and adding it is an owner decision.

## 5. Best zero-cost route
1. Now: send Inquiry 1 (Vike) and, after reading the Institute page, Inquiry 2 (Polymarket). Both are drafts in `provider_inquiries.md`; nothing was sent.
2. After the 2026-12-07 00:00 UTC reset: finish the {n_lookups} settlement lookups (about {n_lookups} of {v['usable_per_day']} usable requests). This is the only network step cleared today.
3. If Polymarket permits it: scheduled book snapshots at registered decision instants for the four primary categories (design A below).
4. If Vike confirms REST history is permitted on the free plan: use `/events` batched by shared decision instant as a bounded supplement.
5. In parallel and optional: a calibration-only study on one free transaction archive, after the allowlist decision.

## 6. Estimated domain coverage
One recorded day contains {p['conditions_present_one_day']} conditions in politics, geopolitics, technology and economy (Vike manifest count for 2026-11-16, forecast file). Of the conditions admitted in experiment 2, the four primary categories were {prio_adm} of {ex2['markets']}, because end-date metadata cost one request each. Category labels in the Vike route come from the export partition; Polymarket's Gamma API would supply tags and event ids but is gated.

## 7. Expected independent events
Unit: event cluster. Forecast, not measurement: {p['decision_instants_per_day_forecast']} decision instants a day in the four primary categories ({p['instants_basis']}), giving {p['independent_clusters_per_day_range'][0]} to {p['independent_clusters_per_day_range'][1]} clusters a day. The ratio of clusters to conditions ({v['cluster_per_condition_ratio']}) is from experiment 2 across all categories.

| Route | Quota days or recorded days | Independent clusters |
|---|---|---|
| Vike free Parquet, literal reading | 1 day (consumed) | {inst1} instants forecast for politics and tech, a handful of clusters |
| Prospective snapshots | 30 / 60 / 90 days | {A['days']['30']['clusters_range'][0]} to {A['days']['30']['clusters_range'][1]} / {A['days']['60']['clusters_range'][0]} to {A['days']['60']['clusters_range'][1]} / {A['days']['90']['clusters_range'][0]} to {A['days']['90']['clusters_range'][1]} |

Vike REST route (400 requests a day, {v['reserve_kept_by_existing_code']} kept in reserve):

| Route | Markets sharing an instant | Metadata requests per market | Markets per quota day | Clusters per quota day | Clusters after 30 / 60 / 90 quota days |
|---|---|---|---|---|---|
{rest_rows}

Power (provisional, sports-heavy variance): {need['3pct_net_advantage']} clusters detect 3 percent, {need['2pct_net_advantage']} detect 2 percent, {need['1pct_net_advantage']} detect 1 percent. Descriptive screening on a few hundred clusters is useful for ruling out large effects, not for confirming a small one. Variance will be recomputed only when priority-category clusters exist.

## 8. Prospective recording resource estimates
Profile: {r['cumulative_cap_gb']} GB cumulative downloads ({r['cumulative_used_gb']} used, {r['cumulative_left_gb']} left), {r['storage_gb_cap']} GB active storage ({r['active_storage_gb_now']} GB used now), {r['daily_gb_cap']} GB a day, {r['session_gb_cap']} GB a session, $0.
* **Design A, scheduled book snapshots at decision instants** ({p['assumed_polls_per_token_per_instant']} polls per token per instant, {p['measured_bytes_per_book_request']} bytes per book measured, {p['assumed_metadata_listings_per_day']} metadata listings a day): {A['download_gb_per_day']} GB a day. 30 days: {pr(A, '30')}. 60 days: {pr(A, '60')}. 90 days: {pr(A, '90')}. Fits every cap. A gap is a missed scheduled poll, so it is detectable.
* **Design B, continuous stream of every token** (measured {p['stream_measure']['raw_bytes_per_event']} bytes per event, {p['stream_measure']['l1_rows_per_day_primary_categories']} top-of-book rows a day as proxy): {B1['download_gb_per_day']} to {B3['download_gb_per_day']} GB a day against a {r['daily_gb_cap']} GB daily cap. **Not feasible** and not recommended. Without sequence numbers gaps cannot be proven absent.
* Short horizons produce decisions at once, but a 30 day or 14 day horizon needs that much lead time, so the 30 day cluster figure is optimistic for long horizons.
* Design A needs a new selector (category, scheduled end, decision instants). The existing `appl v3-collect` selects by price band. Building the selector is a new structure: I ask first (see section 10).

## 9. Protected data
* Original rule read from `config/preregistration_v2.yaml`: whole events, assigned by scheduled end, 2026-10-01 to 2026-11-15, "a market never changes split", sealed, opened once for frozen candidates.
* Identity registry built from `data/protected/priceset/events.jsonl` (identifiers, slugs and tokens only; no outcome field read): {pa['registry']['events']} events, {pa['registry']['conditions']} conditions, {pa['registry']['tokens']} tokens, {pa['registry']['recurring_series_stems']} series stems. The listing took the first K events per tag and day, so it is a sample of the sealed set. The end-date rule is therefore still needed for the rest, and it is not enough alone: end dates are edited, and sibling series exist.
* New guard `src/appl/multi_strategy/holdout_identity.py` refuses a market on identity, on scheduled end inside the window widened by {pa['proposed_tightening']['end_margin_days']} days, on a related series, or on any observation date inside the window (the existing rule, unchanged). It is **proposed**: it needs an amendment before use on new data, and the margin is your decision.
* Audit of experiment 2 ({ex2['markets']} markets): identity hits {ex2['refused_by_identity']}; related-series flags {ex2['refusal_counts'].get('related:recurring_series', 0)}; ends inside the window plus a margin of 0, 1, 2 days: {ex2['ends_inside_window_widened_by_margin_days']['0']}, {ex2['ends_inside_window_widened_by_margin_days']['1']}, {ex2['ends_inside_window_widened_by_margin_days']['2']}. Experiment 2 stays as reported; the sealed outcomes were not opened.
* Observation dates inside the window stay refused. Any candidate source that covers them (the Hugging Face v2 data, Telonex, Rocklabs, Vike days before 2026-11-16) needs an identifier-only filter before any quote row is read, and still cannot support outcome access under the registered rule.
* Consumed and not reusable as fresh validation: 2026-11-16 data, experiment 1 identifiers and families, all experiment 2 decisions.

## 10. Owner decisions needed
1. Send Inquiry 1 to Vike (Telegram support or info@vike.io). Recommended.
2. Open the Institute page in a browser and paste the access text; then send Inquiry 2 to Polymarket.
3. Approve or change the 2-day end-date margin for the holdout guard (an amendment, written before any new data).
4. Approve building the Design A selector (about one module plus a handful of tests), conditional on Polymarket's answer.
5. Optional: approve adding huggingface.co to the read-only allowlist for a metadata-only pilot.

## 11. Experiment 2 completion
{pa['experiment_2']['markets']} markets stay as registered. {n_lookups} settlement lookups remain; the quota resets 2026-12-07 00:00 UTC. Commands are in `operational_commands.md`. Primary results change only if an accounting defect appears.
""")


def write_support_files(es):
    A = es['prospective_recording']['designs']['A_scheduled_snapshots']
    (OUT / 'provider_inquiries.md').write_text("""# Provider inquiries (DRAFTS. Nothing has been sent.)

Placeholders in [brackets] are for the owner. Do not add personal details beyond what the owner chooses to give.

## Inquiry 1: Vike (info@vike.io or Telegram support)

Subject: Free plan archive allowance and research access

Hello,

I am an independent student researcher in the United States using the Vike free plan for personal, non-commercial research on public prediction-market data. I make no commercial use, I do not pass files on, and I publish only aggregate results with the credit "(c) Vike (vike.io)", within section 7 of your Terms.

Could you please clarify:
1. The pricing page says "Free plan: 2 days in Parquet files older than 14 days". Is that two distinct days in total for an account, two days per period (which?), a rolling window, or something else? Is the 14 days measured from the file date or from publication?
2. On 6 December 2026 a request for the 2026-11-17 politics file returned HTTP 403, although that file was 19 days old. A 2026-11-16 file had been served. Which rule produced the refusal, and which days, if any, remain available to my key?
3. Are the REST routes /v1/polymarket/events and /v1/polymarket/orderbook open to the free plan for historical dates? I have not used them for history and will not until you confirm that this is intended.
4. Is there a free or reduced academic or student research arrangement, and what is the right way to request it?

I will not retry refused files and will respect all limits.

Thank you,
[owner name]

## Inquiry 2: Polymarket (hello@polymarket.com, plus the Institute contact once known)

Subject: Permission request: read-only public market data for independent student research

Hello,

I am an independent, non-commercial student researcher in the United States. My project tests whether public prediction-market data contain a reproducible advantage, and a negative answer is an accepted result. It is read-only and simulated: no orders, no wallet, no keys, no funded account, no VPN. I would like to confirm what is permitted before collecting anything.

Questions:
1. May I read public market metadata (Gamma events and markets) from the United States for research?
2. May I retrieve historical prices (/prices-history)?
3. May I take scheduled snapshots of public order books (/book) for a few hundred markets in politics, geopolitics, technology and economy, at most a few thousand requests a day, paced well under any limit, run by hand in the foreground?
4. May I use the public market WebSocket for the same purpose?
5. May I store what I record locally for the length of the research, and publish aggregate results only (never the raw data)?
6. Are there published rate limits, or a research access process through the Polymarket Institute? Whom should I contact?

I will not proceed with items 1 to 4 until I have your written answer.

Thank you,
[owner name and contact]

## Inquiry 3 (optional, only after Inquiry 2): rocklabs-io dataset access

Before applying, ask whether per-market or per-category extraction exists, because the hourly files (about 2 to 3 GB) exceed this project's 2 GB session cap. The application asks for a testable hypothesis and a commitment to share findings: decide whether you accept that commitment first.
""")
    (OUT / 'operational_commands.md').write_text(f"""# Commands

All foreground, by hand, from the project folder. Nothing here trades, signs or spends. No background job is created.

## Already run (local files only)
```bash
cd ~/Projects/appredictionlab/ap-prediction-lab
.venv/bin/python scripts/data_access_resolution.py     # rebuilds every report in reports/data_access_resolution/
.venv/bin/python -m pytest -q
```

## 1. After the Vike reset (2026-12-07 00:00 UTC, which is 18:00 on 6 December in UTC-6): finish experiment 2
```bash
.venv/bin/python scripts/multi_strategy_expansion.py settle     # the remaining lookups; stops by itself at the reserve
.venv/bin/python scripts/multi_strategy_expansion.py results
.venv/bin/python scripts/ms_expansion_report.py
.venv/bin/python scripts/multi_strategy_expansion.py verify
```
Journals are frozen and are not rebuilt. Do not request any archive file.

## 2. Owner actions, no command
Send Inquiry 1. Open the Institute page and paste its access section. Send Inquiry 2. Decide the margin and the allowlist question.

## 3. Prepared, NOT to be run until Polymarket answers in writing
Design A (scheduled snapshots) is not built. The existing foreground collector, which selects by price band and is only a base, would be used as:
```bash
.venv/bin/python -m appl v3-collect --minutes 30     # existing; Ctrl-C stops it safely
```
A 30, 60 or 90 day campaign is the same command repeated by hand in sessions. At design A volume ({A['download_gb_per_day']} GB a day) a 24 hour session stays under the 2 GB session cap. No launchd job is installed and none is proposed.
""")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pa, es, src = protected_audit(), estimates(), sources()
    jdump(OUT / 'protected_admissibility.json', pa)
    jdump(OUT / 'access_estimates.json', es)
    jdump(OUT / 'source_register.json', {'read_on': '2026-12-06', 'status_labels': list(STATUS), 'sources': src})
    write_reports(pa, es, src)
    write_support_files(es)
    reg = ROOT / 'experiments/results/registry.jsonl'
    with reg.open('a') as f:
        f.write(json.dumps({'run': 'data_access_resolution_1', 'stage': 'audit_and_estimates', 'new_data_acquired': False, 'provider_requests': 0,
                            'label': 'access research from public pages, identity-level holdout audit, resource estimates; no data, no strategy change',
                            'outputs': 'reports/data_access_resolution/', 'utc': datetime.now(timezone.utc).isoformat()}) + '\n')
    print('written', OUT)


if __name__ == '__main__':
    main()
