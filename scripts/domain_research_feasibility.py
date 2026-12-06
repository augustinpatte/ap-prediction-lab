"""Step 2 of the domain-specific gate: coverage forecast and statistical power. Local files only, no network.

Inputs: data/archive/vike2/manifest.json (public Vike manifest saved 2026-12-05), the 16 November partitions already held,
the experiment 1 end-date lookup and the frozen EM1 journal. Outputs aggregates only into reports/domain_specific_research/.
Run: .venv/bin/python scripts/domain_research_feasibility.py
"""
from __future__ import annotations

import json
import math
import sqlite3
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from scipy.stats import norm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import polars as pl  # noqa: E402

OUT = ROOT / 'reports' / 'domain_specific_research'
# Provider category tags mapped to the owner's domains. The mapping is an assumption of this plan.
DOMAINS = {
    'politics': ('politics', 'elections'),
    'geopolitics': ('geopolitics', 'world'),
    'tech_ai': ('tech', 'ai', 'science'),
    'economy': ('economy',),
    'finance': ('finance', 'earnings', 'business'),
    'culture_media': ('pop-culture',),
}
TARGET_SHARE = {'politics': .30, 'geopolitics': .25, 'tech_ai': .20, 'economy': .15, 'finance': .05, 'culture_media': .05}
HORIZONS_DAYS = {'30d': 30, '14d': 14, '7d': 7, '72h': 3, '24h': 1}
LAST_FREE_DAY = date(2026, 11, 21)        # assumption: "older than 14 days" is rolling; manifest date 2026-12-05 minus 14
FIRST_DAY = date(2026, 7, 25)
BROAD_COVERAGE_FROM = date(2026, 11, 6)   # Vike coverage note: ~7,400 markets since 2026-11-05 19:01 UTC
CONSUMED = date(2026, 11, 16)


def manifest_sizes():
    m = json.loads((ROOT / 'data/archive/vike2/manifest.json').read_text())
    tag_day = defaultdict(dict)
    for r in m['categories']:
        tag_day[r['category']][r['date']] = r['streams'].get('l1_quotes', {})
    out = {}
    for dom, tags in DOMAINS.items():
        days = defaultdict(lambda: [0, 0])
        for t in tags:
            for d, s in tag_day.get(t, {}).items():
                days[d][0] += s.get('bytes', 0)
                days[d][1] += s.get('rows', 0)
        elig = [d for d in days if FIRST_DAY <= date.fromisoformat(d) <= LAST_FREE_DAY and date.fromisoformat(d) != CONSUMED]
        broad = [d for d in elig if date.fromisoformat(d) >= BROAD_COVERAGE_FROM]
        early = [d for d in elig if date.fromisoformat(d) < BROAD_COVERAGE_FROM]
        out[dom] = {
            'provider_tags': list(tags),
            'eligible_days': len(elig),
            'l1_bytes_all_eligible_days': sum(days[d][0] for d in elig),
            'l1_bytes_mean_per_day_early_period': (sum(days[d][0] for d in early) / len(early)) if early else None,
            'l1_bytes_mean_per_day_broad_period': (sum(days[d][0] for d in broad) / len(broad)) if broad else None,
            'l1_rows_mean_per_day_broad_period': (sum(days[d][1] for d in broad) / len(broad)) if broad else None,
        }
    return out, m['generated_at']


def conditions_on_consumed_day():
    out = {}
    for dom, tags in DOMAINS.items():
        n = 0
        for t in tags:
            for pat in (ROOT / 'data/archive/vike2', ROOT / 'data/archive/vike'):
                f = pat / f'l1_quotes__2026-11-16__{t}.parquet'
                if f.exists():
                    n += len(pl.scan_parquet(f).select('condition_id').unique().collect())
        out[dom] = n if n else None      # None = tag not downloaded (elections, ai, world, science, earnings, business)
    return out


def end_horizon_yield():
    """Smoothed decisions per recorded day by horizon for politics+tech, from the 509 end dates known after experiment 1.

    A condition with end E has a decision at horizon h on the day E-h, once. Window of +-3 days around each horizon."""
    rows = [json.loads(line) for line in (ROOT / 'data/archive/vike/_market_lookup.jsonl').read_text().splitlines()]
    day0 = datetime(2026, 11, 16, tzinfo=timezone.utc).timestamp() * 1000
    offs = [(r['end_date'] - day0) / 86_400_000 for r in rows if r.get('end_date')]
    out = {}
    for name, h in HORIZONS_DAYS.items():
        w = 3 if h >= 7 else 1
        lo, hi = h - w, h + w + 1
        n = sum(1 for o in offs if lo <= o < hi)
        out[name] = {'window_days': hi - lo, 'conditions_in_window': n, 'per_recorded_day': n / (hi - lo)}
    return out, len(offs)


def experiment2_priority_yield():
    man = json.loads((ROOT / 'data/multi_strategy2/candidate_manifest.json').read_text())
    inv = {'politics': 'politics', 'geopolitics': 'geopolitics', 'tech': 'tech_ai', 'economy': 'economy', 'finance': 'finance', 'pop-culture': 'culture_media'}
    h = defaultdict(lambda: defaultdict(int))
    for r in man['rows']:
        if r['usable_at_decision'] and r['category'] in inv:
            h[inv[r['category']]][r['horizon']] += 1
    admitted = man['admitted_by_category']
    return {k: dict(v) for k, v in h.items()}, {inv[k]: v for k, v in admitted.items() if k in inv}


def coverage_forecast():
    sizes, gen = manifest_sizes()
    cons = conditions_on_consumed_day()
    yld, n_end = end_horizon_yield()
    ex2, admitted = experiment2_priority_yield()
    n_days_scen = {'literal_two_day_plan': 1, 'rolling_cutoff_10_days': 10, 'rolling_cutoff_30_days': 30}
    # politics+tech: decisions per day by horizon from the end-date density; ~1.0 conditions per decision of a given horizon
    pt = {k: v['per_recorded_day'] for k, v in yld.items()}
    scen = {}
    for name, nd in n_days_scen.items():
        scen[name] = {
            'observation_days': nd,
            'politics_and_tech_decision_instants_by_horizon': {k: round(v * nd, 1) for k, v in pt.items()},
            'politics_and_tech_instants_total_5_registered_horizons': round(sum(pt.values()) * nd, 1),
            'basis': 'smoothed end-date density of the 509 politics/tech conditions known on 2026-11-16; assumes other days look like that day (ASSUMPTION)',
        }
    meta_req = {dom: c for dom, c in cons.items()}
    known_conditions = sum(c for c in cons.values() if c)
    # request arithmetic on the free plan
    per_day_partitions = sum(len(t) for t in DOMAINS.values())
    return {
        'label': 'FORECAST from one recorded day plus the public manifest. Not a measurement of other days.',
        'manifest_generated_at': gen,
        'free_plan_assumptions': {
            'last_admissible_file_day': str(LAST_FREE_DAY),
            'rule_text_on_pricing_page': 'Free plan: 2 days in Parquet files older than 14 days',
            'ambiguity': 'The page does not say whether "2 days" means two distinct days in total, two per period, or a 2-day-wide window. If it means two distinct days in total, only one more day than the consumed 2026-11-16 can ever be obtained on the free plan.',
            'verification': 'one ordinary request after the quota reset (2026-12-07 00:00 UTC) asking for a 2026-11-17 partition, or the written answer of the provider; NOT attempted'},
        'eligible_day_window': {'first': str(FIRST_DAY), 'last_free': str(LAST_FREE_DAY), 'consumed_by_experiment_2': str(CONSUMED),
                                 'broad_coverage_from': str(BROAD_COVERAGE_FROM),
                                 'days_before_broad_coverage': (BROAD_COVERAGE_FROM - FIRST_DAY).days,
                                 'days_with_broad_coverage_excluding_consumed': (LAST_FREE_DAY - BROAD_COVERAGE_FROM).days + 1 - 1,
                                 'note_selection': 'Before 2026-11-05 18:30 UTC the recorder held only the ~2,100 markets with the largest LIFETIME volume. That selection uses information not known at the time (a market that later became large). Results on those days describe markets that later became large.'},
        'storage_by_domain_l1_quotes': sizes,
        'conditions_present_on_2026-11-16': cons,
        'conditions_known_on_2026-11-16_total_downloaded_tags': known_conditions,
        'end_date_density_source_conditions': n_end,
        'decision_yield_per_recorded_day_politics_tech': yld,
        'experiment_2_priority_usable_decisions_one_day_by_horizon': ex2,
        'experiment_2_priority_admitted_conditions_one_day': admitted,
        'scenarios': scen,
        'request_arithmetic': {
            'partition_url_requests_per_observation_day_if_all_tags': per_day_partitions,
            'metadata_requests': 'one request per condition through /markets/{id}; /markets accepts no category, event or end-date filter, only slug words, 100 rows per page. 3,571 conditions of the six downloaded priority tags were present on 2026-11-16; experiment 2 obtained end dates for 7 of 774 geopolitics conditions within its budget.',
            'daily_quota': 400,
            'settlement_requests': 'bulk endpoint, up to 5,000 rows per request: cheap. Single lookups cost 1 request each.',
            'days_of_quota_for_metadata_of_one_day_of_priority_conditions': round(known_conditions / 375, 1)},
        'target_composition_share': TARGET_SHARE,
        'long_horizon_resolution_constraint': 'A 30d decision on day D needs a scheduled end near D+30 that has RESOLVED before evaluation (today 2026-12-05) and is outside the sealed window (end 2026-10-01..2026-11-15). Usable D for 30d: 2026-07-25..2026-08-31 and 2026-10-16..2026-11-05 (ends 2026-11-16..2026-12-05). Days after 2026-11-05 cannot yield resolved 30d decisions yet.',
        'bottlenecks_in_order': [
            'Free plan day allowance (literal reading: 2 days) is unverified and decisive.',
            'Metadata: end dates cost one request per condition (about 9 days of quota per recorded day of priority markets).',
            'Resolution: priority-category markets resolve late; on 2026-11-16 only 2 of 44 had a verified outcome 19 days later.',
            'Independence: events are far fewer than decisions; power below shows what that allows.'],
    }


def empirical_sigma():
    c = sqlite3.connect(f"file:{ROOT / 'data/multi_strategy2/EM1__first_row_in_window.db'}?mode=ro", uri=True)
    fam = defaultdict(lambda: [0.0, 0.0])
    for pid, pl_ in c.execute("SELECT id, payload FROM positions WHERE arm='S1-P0-T600'"):
        s = c.execute('SELECT payload FROM settlements WHERE id=?', (pid,)).fetchone()
        if not s:
            continue
        p, st = json.loads(pl_), json.loads(s[0])
        fam[p['event_id']][0] += st['realized_pnl']
        fam[p['event_id']][1] += p['total_acquisition_cost']
    rets = [a / b for a, b in fam.values() if b > 0]
    pos_rets = []
    for pid, pl_ in c.execute("SELECT id, payload FROM positions WHERE arm='S1-P0-T600'"):
        s = c.execute('SELECT payload FROM settlements WHERE id=?', (pid,)).fetchone()
        if s:
            pos_rets.append(json.loads(s[0])['realized_pnl'] / json.loads(pl_)['total_acquisition_cost'])
    return {'cluster_return_sd': statistics.pstdev(rets), 'clusters': len(rets), 'position_return_sd': statistics.pstdev(pos_rets), 'positions': len(pos_rets)}


def need(delta, sd, alpha, power=.8):
    z = norm.ppf(1 - alpha / 2) + norm.ppf(power)
    return math.ceil((z * sd / delta) ** 2)


def mde(n, sd, alpha, power=.8):
    return (norm.ppf(1 - alpha / 2) + norm.ppf(power)) * sd / math.sqrt(n)


def statistical_power():
    emp = empirical_sigma()
    sds = {'observed_EM1_cluster_return_sd': emp['cluster_return_sd'], 'low_0.30': .30, 'high_0.80': .80}
    alphas = {'single_test_0.05': .05, 'Holm_over_9_strategies_0.05/9': .05 / 9}
    out = {'label': 'Normal-approximation power for the mean net return per dollar over independent event clusters, 80 percent power, two-sided.',
           'observed_inputs_experiment_2_EM1_reference': emp,
           'clusters_needed': {}, 'minimum_detectable_net_return': {}, 'caveats': [
               'The sd is measured on 46 sports-heavy clusters and is itself uncertain; the priority categories may differ.',
               'Clusters are slug families, a proxy; true independent events are fewer, so these counts are lower bounds.',
               'Several strategies on the same events are not independent; Holm is the conservative treatment.',
               'Positions repeated at several horizons of one event are one cluster, not several.']}
    for sname, sd in sds.items():
        for aname, a in alphas.items():
            out['clusters_needed'][f'{sname}|{aname}'] = {f'{int(d * 100)}pct_net_advantage': need(d, sd, a) for d in (.01, .02, .03)}
    for n in (46, 100, 300, 1000):
        for sname, sd in sds.items():
            out['minimum_detectable_net_return'].setdefault(f'{n}_clusters', {})[sname] = {
                'single_test_0.05': mde(n, sd, .05), 'Holm_over_9_strategies': mde(n, sd, .05 / 9)}
    sdw = .5   # binary win/lose at a price near .70: sd of (win - price) is about sqrt(p(1-p))
    out['calibration_gap_win_frequency_minus_price'] = {
        'sd_of_one_binary_outcome_about_0.46': 0.46,
        'clusters_needed': {f'{int(d * 100)}pct_gap': need(d, .46, .05) for d in (.01, .02, .03)},
        'minimum_detectable_gap_at_300_clusters': mde(300, .46, .05)}
    m300 = out['minimum_detectable_net_return']['300_clusters']['observed_EM1_cluster_return_sd']
    out['reading'] = ('With the observed cluster sd, 300 independent event groups detect a net advantage of about '
                      f"{m300['single_test_0.05']:.1%} (single test) to {m300['Holm_over_9_strategies']:.1%} (Holm over 9 strategies) of capital deployed, "
                      'not 1 to 3 percent. Detecting 1 to 3 percent needs the cluster counts in clusters_needed (thousands). '
                      'A free-plan archive cannot supply that for politics or geopolitics; the project can estimate the size of a gap with a wide interval '
                      'and can rule out large advantages, but cannot confirm a small one.')
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'coverage_forecast.json').write_text(json.dumps(coverage_forecast(), indent=1, sort_keys=True, default=str) + '\n')
    (OUT / 'statistical_power.json').write_text(json.dumps(statistical_power(), indent=1, sort_keys=True) + '\n')
    print('ok')


if __name__ == '__main__':
    main()
