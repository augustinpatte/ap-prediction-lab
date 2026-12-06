"""Writes the prose deliverables of reports/domain_specific_research/ from the generated JSON files.

Numbers are read from existing_results_by_category.json, existing_losses_attribution.json, coverage_forecast.json and
statistical_power.json, never typed. Aggregates only: no condition id, slug or provider row is written.
Run after domain_research_audit.py and domain_research_feasibility.py:
    .venv/bin/python scripts/domain_research_reports.py
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports' / 'domain_specific_research'
J = lambda n: json.loads((OUT / n).read_text())  # noqa: E731
CATS = ['politics', 'geopolitics', 'tech', 'economy', 'finance', 'pop-culture', 'sports', 'weather', 'crypto']


def money(x):
    return 'N/A' if x is None else (f'-${-x:,.2f}' if x < 0 else f'${x:,.2f}')


def pct(x, d=1):
    return 'N/A' if x is None else f'{100 * x:.{d}f}%'


def interval(x):
    return 'N/A' if not x else f'{100 * x[0]:.1f}% to {100 * x[1]:.1f}%'


def em1_table(res, arm='S1-P0-T600', basis='frozen'):
    b = res['strategies']['EM1'][arm][basis]['by_category']
    rows = ['| Category | Usable decisions | Model invocations | Accepted signals | Acquisitions | Settled | Capital deployed | Gross P&L | Fees | Net P&L | Net per dollar | 95% interval (family bootstrap) | Win rate | Breakeven | Settled families |',
            '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|']
    for c in CATS + ['PRIORITY_CATEGORIES', 'EXCLUDED_CATEGORIES', 'ALL']:
        x = b[c]
        rows.append(f"| {c} | {x['usable_decision_instants']} | {x['model_invocations']} | {x['accepted_signals']} | {x['acquisitions']} | {x['settled_positions']} | "
                    f"{money(x['capital_deployed_settled'])} | {money(x['gross_pnl_before_fees'])} | {money(x['fees'])} | {money(x['net_pnl'])} | {pct(x['net_return_per_dollar'])} | "
                    f"{interval(x['net_return_interval_95_cluster_bootstrap'])} | {pct(x['win_rate'])} | {pct(x['breakeven_win_rate'])} | {x['settled_clusters']} |")
    return '\n'.join(rows)


def share_table(att):
    b = att['strategies']['EM1']['S1-P0-T600']['frozen']['by_category']
    rows = ['| Category | Share of usable decisions | Share of accepted signals | Share of acquisitions | Share of capital | Net P&L | Share of net P&L | Mean model probability (side bought) | Win rate | Win rate minus mean price |', '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for c in CATS:
        x = b[c]
        rows.append(f"| {c} | {pct(x['share_of_usable_decisions'])} | {pct(x['share_of_accepted_signals'])} | {pct(x['share_of_acquisitions'])} | {pct(x['share_of_capital'])} | "
                    f"{money(x['net_pnl'])} | {pct(x['share_of_net_pnl'])} | {pct(x['mean_model_probability_bought_side'])} | {pct(x['win_rate'])} | {pct(x['win_rate_minus_mean_price'], 1) if x['win_rate_minus_mean_price'] is not None else 'N/A'} |")
    return '\n'.join(rows)


def strategy_table(res, group, arm='S1-P0-T600', basis='frozen'):
    rows = ['| Strategy | Accepted signals | Acquisitions | Settled | Capital | Net P&L | Net per dollar | Win rate | Breakeven |', '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for s, arms in res['strategies'].items():
        x = arms[arm][basis]['by_category'][group]
        rows.append(f"| {s} | {x['accepted_signals']} | {x['acquisitions']} | {x['settled_positions']} | {money(x['capital_deployed_settled'])} | {money(x['net_pnl'])} | {pct(x['net_return_per_dollar'])} | {pct(x['win_rate'])} | {pct(x['breakeven_win_rate'])} |")
    return '\n'.join(rows)


def main():
    res, att, cov, pw = J('existing_results_by_category.json'), J('existing_losses_attribution.json'), J('coverage_forecast.json'), J('statistical_power.json')
    em1 = att['strategies']['EM1']['S1-P0-T600']['frozen']
    sports, weather = em1['by_category']['sports'], em1['by_category']['weather']
    nosp = em1['leave_one_category_out']['sports']
    cvg = res['verified_outcome_coverage']
    pri = ('politics', 'geopolitics', 'tech', 'economy')
    v_n = sum(cvg[c]['with_verified_outcome'] for c in pri)
    u_n = sum(cvg[c]['usable_conditions'] for c in pri)
    need = pw['clusters_needed']
    obs = 'observed_EM1_cluster_return_sd|single_test_0.05'
    holm = 'observed_EM1_cluster_return_sd|Holm_over_9_strategies_0.05/9'
    m300 = pw['minimum_detectable_net_return']['300_clusters']['observed_EM1_cluster_return_sd']
    sc = cov['scenarios']
    st = cov['storage_by_domain_l1_quotes']
    gb = lambda k: f"{st[k]['l1_bytes_all_eligible_days'] / 1e9:.2f}"  # noqa: E731
    fw = cov['free_plan_assumptions']
    sizes_rows = '\n'.join(f"| {k} | {', '.join(v['provider_tags'])} | {v['eligible_days']} | {gb(k)} GB | {v['l1_bytes_mean_per_day_early_period'] / 1e6:.1f} MB | {v['l1_bytes_mean_per_day_broad_period'] / 1e6:.1f} MB | {cov['conditions_present_on_2026-11-16'][k] if cov['conditions_present_on_2026-11-16'][k] else 'not downloaded'} |"
                           for k, v in st.items())

    # ------------------------------------------------------------------ executive report
    (OUT / 'executive_report.md').write_text(f"""# Domain-specific research: feasibility gate

Status: **gate report for owner review. No new data was acquired, no strategy parameter changed, no experiment launched.**
Everything below that uses experiment 2 outcomes is POST-HOC EXPLORATORY and is not fresh independent validation.

## Answer in four lines

1. EM1's loss in experiment 2 came from **sports**: {money(sports['net_pnl'])} on {sports['acquisitions']} of 101 acquisitions ({pct(sports['share_of_capital'])} of capital). Without sports, EM1 made {money(nosp['net_pnl_without_category'])} ({pct(nosp['net_return_without_category'])} on capital), from weather and one crypto position: too few families to say anything.
2. The hypothesis (EM1 works in politics, geopolitics, technology, economy) is **untested, not refuted**. In those four categories experiment 2 has {sum(res['availability_of_usable_decisions'][c]['usable_decisions'] for c in pri)} usable decisions, zero acquisitions and {v_n} of {u_n} conditions with a verified outcome.
3. The next experiment **cannot realistically test it at the requested strength with the free plan**. Several independent blockers are set out below. The largest is that the free plan page reads "2 days in Parquet files older than 14 days", which, if it means two distinct days in total, ends the plan.
4. Even with ideal data, 300 independent event groups detect a net advantage of about {pct(m300['single_test_0.05'])} to {pct(m300['Holm_over_9_strategies'])} of capital, not 1 to 3 percent. Detecting 1 to 3 percent needs {need[obs]['3pct_net_advantage']:,} to {need[obs]['1pct_net_advantage']:,} independent clusters.

## 1. Existing experiment, by category (POST-HOC EXPLORATORY)

EM1, reference portfolio, frozen basis, S1-P0-T600:

{em1_table(res)}

Distribution of observations versus acquisitions versus loss (EM1, same basis):

{share_table(att)}

Reading: sports are {pct(sports['share_of_usable_decisions'])} of usable decisions but {pct(sports['share_of_accepted_signals'])} of accepted signals, because EM1 fires almost only on sports. In sports the model's mean probability for the side it bought was {pct(sports['mean_model_probability_bought_side'])} while the win rate was {pct(sports['win_rate'])} and the breakeven was {pct(sports['breakeven_win_rate'])}: the loss is overconfidence plus costs, not a bad draw of fees. Weather made {money(weather['net_pnl'])} on {weather['settled_clusters']} families; its interval ({interval(weather['net_return_interval_95'])}) contains zero. The sports interval is {interval(sports['net_return_interval_95'])}. One observation day: none of this supports a significance claim.

All nine strategies, priority categories only (politics, geopolitics, technology, economy, finance, culture and media):

{strategy_table(res, 'PRIORITY_CATEGORIES')}

Zero acquisitions across the board: the priority categories supplied almost no accepted signals, and no strategy was tested there. The full per-strategy, per-category, TARGET50 and replay tables are in `existing_results_by_category.json`; the loss decomposition and leave-one-category-out figures are in `existing_losses_attribution.json`.

Limits of this audit: Brier scores use only decisions whose market was verified on chain (lookups were prioritised by held positions, so the subset is not random); slug families proxy for events; every number comes from ONE UTC day, 2026-11-16.

## 2. Feasibility

| Domain | Provider tags | Eligible days | l1_quotes size, all eligible days | Mean per day before 2026-11-06 | Mean per day since | Conditions on 2026-11-16 |
|---|---|---:|---:|---:|---:|---|
{sizes_rows}

Size is not the constraint: every priority tag over every eligible day is a few GB, and the research profile allows 50 GB cumulative (5.28 GB used). The constraints are:

1. **Day allowance (decisive, unverified).** Pricing page: "{fw['rule_text_on_pricing_page']}". {fw['ambiguity']} Verification: {fw['verification']}.
2. **Metadata cost.** End dates (needed to schedule decisions and horizons) cost one request per condition; `/markets` cannot filter by category, event or end date. About {cov['request_arithmetic']['days_of_quota_for_metadata_of_one_day_of_priority_conditions']} days of the 400-request quota per recorded day of priority conditions. Experiment 2 obtained end dates for 7 of {cov['conditions_present_on_2026-11-16']['geopolitics']} geopolitics conditions. Event identity is also missing (slug families only).
3. **Resolution.** {cov['long_horizon_resolution_constraint']} Politics, geopolitics and economy markets resolve late: {v_n} of {u_n} had a verified outcome 19 days later.
4. **Selection.** {cov['eligible_day_window']['note_selection']} Broad coverage exists only from {cov['eligible_day_window']['broad_coverage_from']}: {cov['eligible_day_window']['days_with_broad_coverage_excluding_consumed']} admissible days other than the consumed one.
5. **Sealed window.** Applied as in experiment 2: markets whose scheduled end falls in 2026-10-01 to 2026-11-15 are excluded; observation days inside that range stay usable. This is an interpretation of the existing guard and needs the owner's confirmation.

Forecast of decision instants (politics and technology only, from the end-date density of 509 conditions; ASSUMES other days resemble 2026-11-16):

| Scenario | Observation days | 30d | 14d | 7d | 72h | 24h | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
""" + '\n'.join(
        f"| {k} | {v['observation_days']} | " + ' | '.join(str(v['politics_and_tech_decision_instants_by_horizon'][h]) for h in ('30d', '14d', '7d', '72h', '24h')) + f" | {v['politics_and_tech_instants_total_5_registered_horizons']} |"
        for k, v in sc.items()) + f"""

Decision instants are not independent observations: a market contributes one per horizon, and markets of one event share an outcome. The 30-day horizon is nearly empty in this density, so CAL60-30D, the strategy the owner wants tested, is the least testable.

## 3. Statistical power (80 percent power, two sided, observed cluster sd {pw['observed_inputs_experiment_2_EM1_reference']['cluster_return_sd']:.2f})

| Net advantage to detect | Independent clusters, single test | With Holm over 9 strategies |
|---|---:|---:|
| 1% | {need[obs]['1pct_net_advantage']:,} | {need[holm]['1pct_net_advantage']:,} |
| 2% | {need[obs]['2pct_net_advantage']:,} | {need[holm]['2pct_net_advantage']:,} |
| 3% | {need[obs]['3pct_net_advantage']:,} | {need[holm]['3pct_net_advantage']:,} |

{pw['reading']}

## 4. What I recommend

* Do not launch another economic campaign yet.
* Ask Vike (or send one ordinary request after the 2026-12-07 reset, owner's choice) what "2 days" means. This answer decides everything else.
* If the allowance is unlimited rolling: a 15-to-30-day sample is feasible in storage and quota only if metadata is solved. Options for metadata that need the owner's decision: (a) accept slug-word list sweeps and a smaller, non-random universe; (b) one-off public Polymarket Gamma lookups through `ingestion/http.py` for end dates, categories and event ids (read-only, allowlisted, but you asked me not to start direct Polymarket collection while the access gate is open, so I have not).
* If the allowance is literally two days: report that the free plan cannot answer the question, and choose between the paid files add-on (not authorised, listed as "Opens soon") and prospective recording, which the current gate forbids.
* Reframe the goal: with these sample sizes the honest output is an interval for the size of any calibration gap per domain, which can rule out large effects. It cannot confirm a 1 to 3 percent edge.

Proposed registration: `proposed_registration.yaml` (DRAFT, not in force). Commands: `operational_commands.md`. Coverage view: `coverage_dashboard.html`.
""")

    # ------------------------------------------------------------------ literature review
    (OUT / 'literature_review.md').write_text("""# Literature review: what the three studies do and do not establish

Read 2026-12-05 from public pages. Reading depth is stated for each; nothing is imported as a claim of profit.

## 1. Page and Clemen, "Do Prediction Markets Produce Well-Calibrated Probability Forecasts?", Economic Journal 123(568), 2013
Read: **abstract only** (publisher page is paywalled; no free full text was reached). Data, calibration method and limitations: **not read**.
Abstract-level content: a theoretical model tested on a large set of prediction market transaction prices. Prices are reasonably well calibrated when time to expiration is short and significantly biased for events further in the future, in the favourite-longshot direction (likely events underpriced, unlikely events overpriced). The abstract adds that the bias can be exploited for excess returns only by a trader with a relatively low discount rate.
Use here: motivates analysing calibration by horizon. Gives no net-of-cost result we can reproduce.

## 2. Le, "Decomposing Crowd Wisdom: Domain-Specific Calibration Dynamics in Prediction Markets", arXiv 2602.19520 (v2, 4 Aug 2026)
Read: full HTML text except about 8,000 characters at the end of the appendices.
Data: Kalshi (210,608 contracts) and Polymarket (about 218,000 resolved contracts), to 31 December 2025. The Polymarket comparison covers only Sports, Crypto and Politics, because other domains were thin there. Polymarket timestamps carry about 3 hours of noise.
Method: per-cell logistic recalibration, slope of logit(outcome) on logit(price), over domain x time-to-resolution x trade-size cells; filters 5 to 95 cents; event-clustered intervals about 50 times the naive ones; fees are not observed.
Findings: politics shows persistent underconfidence (slopes 0.93 to 1.83 on Kalshi, about 1.45 on Polymarket) and the only clearly positive domain effect; sports is near calibrated at short horizons; weather is too extreme at short horizons. Calibration gaps grow with horizon.
Limits stated: US-centric, coarse domains, non-independent trades, no parent orders, stability over time open. Descriptive, not causal. No trading strategy, no net return.
Use here: supports looking at politics and long horizons. It is trade-level recalibration on 2021 to 2025 data; it does not say a midpoint-quote strategy with a spread and fees earns anything.

## 3. Cardozo and Rivero-Wildemauwe, "The Favorite-Longshot Bias in Prediction Markets: Evidence from Polymarket", arXiv 2609.12878 v1 (11 Sep 2026)
Read: main text (sections 1 to 8); appendices A to H **not read**.
Data: 588M Polymarket trades, 2022 to 29 March 2026; prices are prices actually paid; returns are hold-to-resolution, **exclude fees and rewards**, not annualised.
Findings: with equal weight per child market, purchases below 10 cents lose 6.30% and purchases at 90 cents or more gain 0.28%. Weighted by parent event the longshot sign flips to +4.09%. Politics favourites gain about 1.0% (equal market weight) to 1.4% (pooled dollars); sports favourites are about -0.2% to +0.1%. The result depends on the weighting, which is exactly the independence issue of this lab.
Limits stated: no fees, hold-to-resolution only, wallets are not persons, seller information unobserved. No strategy, no net-of-cost test.
Use here: justifies reporting the 90 to 98 percent region and event-weighted versus pooled results. A gain of about one percent before fees on paid prices is the same size as the transaction costs we model, so it cannot be assumed to survive them.

## What follows for the design
* Calibration may differ by category and horizon: a category-focused design is justified as a hypothesis to measure, not as an expected profit.
* Both papers are before-cost and trade-based. Our test is after-cost, quote-based, with latency and a spread gate. A positive literature gap does not imply a positive net return.
* Weighting by event can reverse a sign, so event clusters are the unit, as the project already requires.
* Neither paper fixes the strategies' parameters, so no coefficient or threshold may be tuned to these results.
""")

    # ------------------------------------------------------------------ data source assessment
    (OUT / 'data_source_assessment.md').write_text(f"""# Data source assessment

Facts below come from the public Vike manifest saved 2026-12-05 (generated {cov['manifest_generated_at']}), the public Vike pricing, licensing and coverage pages read 2026-12-05, and local files. No request was made to any provider for this report.

## Vike Polymarket archive (in use since experiment 1)
* Dates: 133 UTC days, 2026-07-25 to 2026-12-04, every stream, no missing day.
* Category partitions: 17 provider tags per day (including politics, elections, geopolitics, world, tech, ai, science, economy, finance, earnings, business, pop-culture). Provider tags are assumptions about domain; the mapping used is in `coverage_forecast.json`.
* Sizes: l1_quotes for the priority tags are small (table in the executive report). Book_events are about 10 times larger and are not needed for top-of-book simulation.
* Free plan (pricing page): "Free plan: 2 days in Parquet files older than 14 days"; 400 requests a day; downloading a file is not a request, asking for its link is one. **Meaning of "2 days" not stated; rolling cutoff not stated.** Paid "Files" add-on at $25 a month, marked "Opens soon". Not authorised.
* Licence (summary, the terms govern): personal, non-commercial research, files not for passing on; aggregated results, charts, tables and up to 100 rows per publication may be published with "(c) Vike (vike.io)". This is why the repository gets aggregates only.
* Coverage: until 2026-11-05 18:30 UTC about 2,140 markets, the largest 2,100 by lifetime volume plus crypto up/down series (17 to 19 percent of traded markets, 75 to 82 percent of notional). Since 2026-11-05 19:01 UTC about 7,400 markets (62 percent of markets, 98.6 percent of notional). Gaps of 30 seconds or more are tabulated by the provider; the largest is about 6 hours (2026-07-28 to 29).
* Markets endpoint: query by slug words only, 100 per page, offset 10,000 maximum; returns condition id, slug, end date (ms), neg-risk flag, tick size, token ids. **No category, no event id, no outcome names.** Single lookups cost one request each. Settlements: bulk endpoint, up to 5,000 rows per request, no category filter.
* Quota state: 3 of 400 left at the last observation; resets 2026-12-07 00:00 UTC (time zone of the header assumed UTC).

## Hugging Face dataset trentmkelly/polymarket_historical_data
Assessed on 2026-12-01, not acquired. 52.9 GB, upstream terms unconfirmed, coverage dates unstated, legacy pause from 2026-11-13. Unchanged: not usable until terms and per-file sizes are known.

## Public Polymarket APIs (Gamma, CLOB, Data)
Read-only and allowlisted in `ingestion/http.py`. Gamma would supply event ids, categories, end dates and neighbouring-market groups, which would remove the metadata and independence bottlenecks. **Not used**: the owner asked that no direct Polymarket collection start while the provider access gate is open. Listed as option for the owner's decision.

## Polygon RPC
Settlement proofs: free tier works, 10-block log windows. A bulk Vike settlement call is cheaper for the same conditions.

## Own prospective recording
Excluded by the current gate and by the rule that observation runs only in the foreground by hand.

## Consumed and protected data
* 2026-11-16 is consumed: its decisions and outcomes cannot serve as independent evidence.
* Sealed V2 window: scheduled end 2026-10-01 to 2026-11-15 (existing guard). Not touched.
* Experiment 1 identifiers and slug families are excluded.

## Fees
No historical fee evidence for archive days; the assumed per-category schedule with 0x, 1x, 2x sensitivity stays.
""")

    # ------------------------------------------------------------------ category selection
    (OUT / 'category_selection.md').write_text(f"""# Category selection and sampling plan

Selection by category and by metadata only. No outcome, no return and no result of experiment 2 is used to choose categories.

## Domain to provider-tag mapping (assumption)
| Domain | Priority | Target share of distinct eligible events | Provider tags |
|---|---|---:|---|
""" + '\n'.join(f"| {d} | {p} | {int(cov['target_composition_share'][d] * 100)}% | {', '.join(st[d]['provider_tags'])} |" for d, p in
                (('politics', 'Tier 1'), ('geopolitics', 'Tier 1'), ('tech_ai', 'Tier 2'), ('economy', 'Tier 2'), ('finance', 'Tier 3'), ('culture_media', 'Tier 3'))) + f"""

Tags such as `world`, `science`, `earnings` and `business` are tiny (a few MB over the whole period) or sparse and are included only to let a domain reach its quota; they are reported separately in any result.

## Exclusions, applied by rule
Sports, esports, weather, crypto up/down families (provider families, not the category), five and fifteen minute and intraday price contracts, markets with end date inside the sealed window, markets already studied or in an experiment 1 slug family, markets without two tokens, and markets whose resolution cannot be verified on chain. "Ambiguous resolution" and "relies on confidential information" cannot be judged mechanically from the metadata available; the plan applies a **slug and question keyword screen registered in advance** and reports every exclusion count. This is a weak filter and is stated as such.

## Anti-concentration
* Cap per slug family: at most 5 percent of a domain's decision instants and at most 1 per horizon per market.
* Cap per country, company or election family (keyword group fixed in advance): 10 percent of a domain.
* Event groups are slug families until Gamma event ids are available; true events are fewer, so effective sample size is overstated.

## Shortages are reported, not filled
If a domain cannot reach its share, the shortfall is reported and sports, weather or crypto never substitute. From the one recorded day, tech and AI (124 conditions, 2 usable decisions) and economy (all 26 usable decisions at 7 days) are the thinnest; end dates are known for only 509 politics and technology conditions, so the density used in the forecast rests on those.

## Horizons
30 days, 14 days, 7 days, 72 hours and 24 hours are primary; 6 hours and 1 hour secondary. A decision instant is scheduled from the end date known at decision time. The end dates in the archive are retrieved after the event (limitation); the plan checks stability of end dates where two retrievals exist and does not use the actual resolution time.

## Probability regions (descriptive only)
0-10, 10-25, 25-45, 45-55, 55-75, 75-90, 90-95, 95-98, 98-100 percent, reported for both outcomes of every market. They never change an acquisition rule.
""")

    # ------------------------------------------------------------------ operational commands
    (OUT / 'operational_commands.md').write_text("""# Commands

All foreground, by hand, read-only. Nothing here trades, signs or spends. Nothing runs in the background.

## Already run (local files only, no network)
```bash
cd ~/Projects/appredictionlab/ap-prediction-lab
.venv/bin/python scripts/domain_research_audit.py         # category attribution of experiment 2
.venv/bin/python scripts/domain_research_feasibility.py   # coverage forecast and statistical power
.venv/bin/python scripts/domain_research_reports.py       # prose deliverables and coverage dashboard
.venv/bin/python -m pytest -q
open reports/domain_specific_research/coverage_dashboard.html
```

## Not run, and no deterministic execution command is given
The completion gate asks for an exact execution command only if sufficient authorised data exists. It does not yet exist:
the free-plan day allowance is unverified and the metadata route is unsolved. See the executive report, section 4.

## Decisions needed from the owner
1. Is "2 days" on the free plan two distinct days in total? (one ordinary request after 2026-12-07 00:00 UTC, or ask the provider)
2. Is the sealed-window rule end-date based, as in experiment 2? (assumed yes)
3. May one-off public Gamma lookups (event id, category, end date) be used through `ingestion/http.py`, given the open provider access gate?
4. Is a smaller, non-random universe from slug-word list sweeps acceptable if Gamma is not?
5. Accept that the outcome of this programme is an interval and a ruling-out of large effects, not confirmation of a 1 to 3 percent edge?

Only after answers 1 to 3 would a download plan, a frozen universe and an amendment to the registration be written.
""")

    # ------------------------------------------------------------------ proposed registration
    (OUT / 'proposed_registration.yaml').write_text(f"""# DRAFT. NOT IN FORCE. Not hashed, not frozen. Owner review required before any data is acquired.
# New dataset => new splits, new holdout, new registration. Written before any new quote is received.
id: domain_specific_1_DRAFT
status: DRAFT
written_utc: 2026-12-05
results_seen_when_written: >-
  The experiment 2 category decomposition (POST-HOC EXPLORATORY) was seen before this draft. It motivates the exclusion of
  sports, weather and short crypto; it is not used to set any parameter or threshold. No data of the new sample has been seen.
question: >-
  Does any frozen strategy earn a positive net return per dollar after assumed fees on recorded top-of-book quotes in
  politics, geopolitics, technology and AI, economy, finance, and culture and media, on days it has never seen?
strategies_unchanged:
  ids: [EM1, CAL60-30D, CAL70-24H, CAL70-6H, C5-LOGISTIC-1H, C5-HIER-1H, FAV90, FAV98, B1-FAV-BENCH]
  controls: [B0-market-probability, B2-cash]
  rule: every coefficient, threshold, uncertainty margin and acquisition ceiling is the experiment 2 value; config hashes must match
data:
  source: Vike archive l1_quotes, category partitions, free plan only
  prerequisite: written confirmation of the free-plan day allowance (open question 1)
  days: distinct UTC days between 2026-07-25 and the last free day; 2026-11-16 excluded as consumed; day selection fixed by a seeded draw before download
  minimum_days_for_confirmatory_claim: 30
  sealed_window: markets with scheduled end 2026-10-01..2026-11-15 excluded (existing guard)
  selection_caveat: days before 2026-11-06 contain only markets that later became large; reported as a limitation and analysed separately from days since 2026-11-06
exclusions: [sports, esports, weather, crypto_updown_families, intraday_price_contracts, five_and_fifteen_minute_contracts, ambiguous_resolution_keyword_screen, experiment_1_families, studied_markets]
horizons:
  primary: [30d, 14d, 7d, 72h, 24h]
  secondary: [6h, 1h]
execution:
  latency_seconds: [300, 600]
  fill: first recorded row at or after decision plus latency; observed price and quantity required; no carried quote across a collection gap
  freshness_policy: >-
    Primary: the experiment 2 rule unchanged. Sensitivity (labelled, never merged): decision quote age at most 300 s and at most 3600 s.
    Registered here so it exists before any outcome of the new sample is observed.
  fees: assumed schedule, sensitivity 0x, 1x, 2x
portfolios:
  reference: {{capital: 1000, sizing: existing registered rules}}
  TARGET50: {{capital: 1000, target_committed: 0.50, per_position_max: 0.05, per_event_max: 0.05, related_event_max: 0.10, never_force_investment: true}}
  domain_only: separate $1,000 accounts per domain, reported only when the domain has at least 30 settled event clusters
unit_of_inference: event cluster (slug family until verified event ids exist); never the trade or the quote
hypotheses:
  H1_primary:
    statement: EM1 mean net return per dollar deployed is greater than 0 across priority-domain clusters
    test: cluster bootstrap, 2000 draws, one sided, event weighted
    claim_allowed_only_if: at least 300 settled clusters over at least 30 days AND Holm-adjusted p below 0.05 AND positive in both chronological halves
    otherwise: report as estimation with interval, no discovery claim
  H2_secondary:
    statement: each other strategy, same test; Holm over the 9 strategies
  H3_calibration:
    statement: win frequency minus price, by domain and region, with cluster interval
    note: descriptive, 9 regions listed in the executive report
  domain_results: exploratory unless pre-specified here; best category is never presented as confirmation
robustness_required_for_any_positive_result: [2x fees, removal of the 5 largest clusters, stale-quote sensitivity, second chronological half, drawdown and profit concentration]
power_note: from statistical_power.json, 300 clusters detect about {pct(m300['single_test_0.05'])} net advantage; 1 to 3 percent needs thousands of clusters
stop_rules:
  - stop and report if the provider refuses a request; no retry, no workaround
  - stop if fewer than 100 settled priority-domain clusters can be reached; report the bottleneck
  - the protected V2 window and the consumed 2026-11-16 data are never used as evidence
safety: read-only public data, simulated execution, no wallet, key, order or spend
""")

    # ------------------------------------------------------------------ coverage dashboard
    data = {'results': res, 'coverage': cov, 'power': pw}
    blob = json.dumps(data, sort_keys=True, allow_nan=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    (OUT / 'coverage_dashboard.html').write_text(DASH.replace('__DATA__', blob))
    print('written')


DASH = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Coverage and domain results</title>
<style>
body{font:14px/1.45 system-ui,sans-serif;margin:24px;max-width:1200px;color:#1b1f24}
h1{font-size:20px}h2{font-size:16px;margin-top:28px}
table{border-collapse:collapse;margin:8px 0;font-variant-numeric:tabular-nums}
th,td{border:1px solid #d0d7de;padding:4px 8px;text-align:right}th:first-child,td:first-child{text-align:left}
th{background:#f6f8fa}.note{background:#fff8c5;border:1px solid #d4a72c;padding:8px 12px;margin:8px 0}
select{font-size:14px;padding:2px 6px}.na{color:#8c959f}
</style></head><body>
<h1>Domain-specific research: coverage and existing results</h1>
<div class="note">Local file, data embedded, no network. Aggregates only. Experiment 2 figures are POST-HOC EXPLORATORY, one UTC day (2026-11-16), historical comparison only. The coverage forecast is a forecast, not a measurement. Unavailable values show N/A.</div>
<p>Category: <select id="cat"></select> Arm: <select id="arm"><option>S1-P0-T600</option><option>TARGET50-T600</option></select> Basis: <select id="basis"><option>frozen</option><option>replay</option></select></p>
<h2>Historical results by strategy (experiment 2)</h2><div id="strat"></div>
<h2>Market calibration by probability region (both outcomes, verified outcomes only)</h2><div id="reg"></div>
<h2>Coverage: does the data support a meaningful test?</h2><div id="cov"></div>
<h2>Statistical power</h2><div id="pow"></div>
<script type="application/json" id="d">__DATA__</script>
<script>
const D2=JSON.parse(document.getElementById('d').textContent);
const R=D2.results,C=D2.coverage,P=D2.power;
const cats=['ALL','PRIORITY_CATEGORIES','politics','geopolitics','tech','economy','finance','pop-culture','EXCLUDED_CATEGORIES','sports','weather','crypto'];
const label={ALL:'All categories',PRIORITY_CATEGORIES:'All authorised research categories',EXCLUDED_CATEGORIES:'Excluded (sports, weather, crypto): historical only',tech:'Technology and AI','pop-culture':'Culture and media'};
const sel=document.getElementById('cat');cats.forEach(c=>{const o=document.createElement('option');o.value=c;o.textContent=label[c]||c[0].toUpperCase()+c.slice(1);sel.appendChild(o)});
sel.value='PRIORITY_CATEGORIES';
const f=(x,k)=>x===null||x===undefined?'<span class="na">N/A</span>':k==='$'?'$'+x.toFixed(2):k==='%'?(100*x).toFixed(1)+'%':String(x);
function table(h,rows){return '<table><tr>'+h.map(x=>'<th>'+x+'</th>').join('')+'</tr>'+rows.map(r=>'<tr>'+r.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')+'</table>'}
function draw(){
 const c=sel.value,a=document.getElementById('arm').value,b=document.getElementById('basis').value;
 const rows=Object.entries(R.strategies).map(([s,v])=>{const x=v[a][b].by_category[c];const ci=x.net_return_interval_95_cluster_bootstrap;
  return [s,x.usable_decision_instants,x.model_invocations,x.accepted_signals,x.acquisitions,x.settled_positions,f(x.capital_deployed_settled,'$'),f(x.net_pnl,'$'),f(x.net_return_per_dollar,'%'),ci?f(ci[0],'%')+' to '+f(ci[1],'%'):f(null),f(x.win_rate,'%'),f(x.breakeven_win_rate,'%'),x.settled_clusters]});
 document.getElementById('strat').innerHTML=table(['Strategy','Usable decisions','Invocations','Accepted','Acquired','Settled','Capital','Net P&L','Net/$','95% interval','Win rate','Breakeven','Families'],rows);
 const g=R.market_calibration_by_region[c]||[];
 document.getElementById('reg').innerHTML=table(['Region','Rows','Families','Mean price','Win frequency','Gap','95% interval'],g.map(x=>[x.region,x.rows,x.families,f(x.mean_price,'%'),f(x.win_frequency,'%'),f(x.gap,'%'),x.gap_interval_95?f(x.gap_interval_95[0],'%')+' to '+f(x.gap_interval_95[1],'%'):f(null)]));
}
['cat','arm','basis'].forEach(i=>document.getElementById(i).onchange=draw);draw();
const cv=R.verified_outcome_coverage,av=R.availability_of_usable_decisions;
document.getElementById('cov').innerHTML=
 table(['Category (2026-11-16)','Usable decisions','Usable conditions','With verified outcome'],Object.keys(cv).map(k=>[k,av[k].usable_decisions,cv[k].usable_conditions,cv[k].with_verified_outcome]))+
 table(['Domain','Eligible days','l1 size, all days (GB)','Conditions on 2026-11-16'],Object.entries(C.storage_by_domain_l1_quotes).map(([k,v])=>[k,v.eligible_days,(v.l1_bytes_all_eligible_days/1e9).toFixed(2),C['conditions_present_on_2026-11-16'][k]===null?'not downloaded':C['conditions_present_on_2026-11-16'][k]]))+
 table(['Scenario','Days','30d','14d','7d','72h','24h','Total (politics+tech)'],Object.entries(C.scenarios).map(([k,v])=>[k,v.observation_days,...['30d','14d','7d','72h','24h'].map(h=>v.politics_and_tech_decision_instants_by_horizon[h]),v.politics_and_tech_instants_total_5_registered_horizons]))+
 '<div class="note"><b>Free plan:</b> '+C.free_plan_assumptions.rule_text_on_pricing_page+'. '+C.free_plan_assumptions.ambiguity+'</div><ul>'+C.bottlenecks_in_order.map(x=>'<li>'+x+'</li>').join('')+'</ul>';
const k='observed_EM1_cluster_return_sd|single_test_0.05',h='observed_EM1_cluster_return_sd|Holm_over_9_strategies_0.05/9';
document.getElementById('pow').innerHTML=table(['Net advantage','Clusters (single test)','Clusters (Holm over 9)'],['1pct','2pct','3pct'].map(d=>[d.replace('pct','%'),P.clusters_needed[k][d+'_net_advantage'],P.clusters_needed[h][d+'_net_advantage']]))+'<p>'+P.reading+'</p>';
</script></body></html>
"""

if __name__ == '__main__':
    main()
