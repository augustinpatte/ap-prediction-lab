# Domain-specific research: feasibility gate

Status: **gate report for owner review. No new data was acquired, no strategy parameter changed, no experiment launched.**
Everything below that uses experiment 2 outcomes is POST-HOC EXPLORATORY and is not fresh independent validation.

## Answer in four lines

1. EM1's loss in experiment 2 came from **sports**: -$114.06 on 77 of 101 acquisitions (76.4% of capital). Without sports, EM1 made $14.72 (6.3% on capital), from weather and one crypto position: too few families to say anything.
2. The hypothesis (EM1 works in politics, geopolitics, technology, economy) is **untested, not refuted**. In those four categories experiment 2 has 47 usable decisions, zero acquisitions and 2 of 44 conditions with a verified outcome.
3. The next experiment **cannot realistically test it at the requested strength with the free plan**. Several independent blockers are set out below. The largest is that the free plan page reads "2 days in Parquet files older than 14 days", which, if it means two distinct days in total, ends the plan.
4. Even with ideal data, 300 independent event groups detect a net advantage of about 7.3% to 9.5% of capital, not 1 to 3 percent. Detecting 1 to 3 percent needs 1,794 to 16,141 independent clusters.

## 1. Existing experiment, by category (POST-HOC EXPLORATORY)

EM1, reference portfolio, frozen basis, S1-P0-T600:

| Category | Usable decisions | Model invocations | Accepted signals | Acquisitions | Settled | Capital deployed | Gross P&L | Fees | Net P&L | Net per dollar | 95% interval (family bootstrap) | Win rate | Breakeven | Settled families |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| politics | 9 | 2 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 |
| geopolitics | 10 | 5 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 |
| tech | 2 | 2 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 |
| economy | 26 | 26 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 |
| finance | 92 | 65 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 |
| pop-culture | 58 | 30 | 8 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 |
| sports | 2090 | 1997 | 814 | 77 | 77 | $763.49 | -$104.53 | $9.53 | -$114.06 | -14.9% | -25.8% to -0.0% | 67.5% | 72.6% | 26 |
| weather | 867 | 530 | 48 | 23 | 23 | $225.17 | $13.92 | $0.31 | $13.61 | 6.0% | -11.3% to 17.8% | 91.3% | 85.7% | 19 |
| crypto | 480 | 382 | 17 | 1 | 1 | $10.05 | $1.16 | $0.05 | $1.11 | 11.0% | N/A | 100.0% | 90.1% | 1 |
| PRIORITY_CATEGORIES | 197 | 130 | 8 | 0 | 0 | N/A | N/A | N/A | N/A | N/A | N/A | N/A | N/A | 0 |
| EXCLUDED_CATEGORIES | 3437 | 2909 | 879 | 101 | 101 | $998.71 | -$89.45 | $9.89 | -$99.34 | -9.9% | -20.0% to 1.7% | 73.3% | 75.4% | 46 |
| ALL | 3634 | 3039 | 887 | 101 | 101 | $998.71 | -$89.45 | $9.89 | -$99.34 | -9.9% | -20.0% to 1.7% | 73.3% | 75.4% | 46 |

Distribution of observations versus acquisitions versus loss (EM1, same basis):

| Category | Share of usable decisions | Share of accepted signals | Share of acquisitions | Share of capital | Net P&L | Share of net P&L | Mean model probability (side bought) | Win rate | Win rate minus mean price |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| politics | 0.2% | 0.0% | 0.0% | N/A | N/A | N/A | N/A | N/A | N/A |
| geopolitics | 0.3% | 0.0% | 0.0% | N/A | N/A | N/A | N/A | N/A | N/A |
| tech | 0.1% | 0.0% | 0.0% | N/A | N/A | N/A | N/A | N/A | N/A |
| economy | 0.7% | 0.0% | 0.0% | N/A | N/A | N/A | N/A | N/A | N/A |
| finance | 2.5% | 0.0% | 0.0% | N/A | N/A | N/A | N/A | N/A | N/A |
| pop-culture | 1.6% | 0.9% | 0.0% | N/A | N/A | N/A | N/A | N/A | N/A |
| sports | 57.5% | 91.8% | 76.2% | 76.4% | -$114.06 | 114.8% | 79.1% | 67.5% | -7.0% |
| weather | 23.9% | 5.4% | 22.8% | 22.5% | $13.61 | -13.7% | 88.6% | 91.3% | 4.7% |
| crypto | 13.2% | 1.9% | 1.0% | 1.0% | $1.11 | -1.1% | 93.7% | 100.0% | 10.4% |

Reading: sports are 57.5% of usable decisions but 91.8% of accepted signals, because EM1 fires almost only on sports. In sports the model's mean probability for the side it bought was 79.1% while the win rate was 67.5% and the breakeven was 72.6%: the loss is overconfidence plus costs, not a bad draw of fees. Weather made $13.61 on 19 families; its interval (-11.3% to 17.8%) contains zero. The sports interval is -25.8% to -0.0%. One observation day: none of this supports a significance claim.

All nine strategies, priority categories only (politics, geopolitics, technology, economy, finance, culture and media):

| Strategy | Accepted signals | Acquisitions | Settled | Capital | Net P&L | Net per dollar | Win rate | Breakeven |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1-FAV-BENCH | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A |
| C5-HIER-1H | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A |
| C5-LOGISTIC-1H | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A |
| CAL60-30D | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A |
| CAL70-24H | 1 | 0 | 0 | N/A | N/A | N/A | N/A | N/A |
| CAL70-6H | 1 | 0 | 0 | N/A | N/A | N/A | N/A | N/A |
| EM1 | 8 | 0 | 0 | N/A | N/A | N/A | N/A | N/A |
| FAV90 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A |
| FAV98 | 0 | 0 | 0 | N/A | N/A | N/A | N/A | N/A |

Zero acquisitions across the board: the priority categories supplied almost no accepted signals, and no strategy was tested there. The full per-strategy, per-category, TARGET50 and replay tables are in `existing_results_by_category.json`; the loss decomposition and leave-one-category-out figures are in `existing_losses_attribution.json`.

Limits of this audit: Brier scores use only decisions whose market was verified on chain (lookups were prioritised by held positions, so the subset is not random); slug families proxy for events; every number comes from ONE UTC day, 2026-11-16.

## 2. Feasibility

| Domain | Provider tags | Eligible days | l1_quotes size, all eligible days | Mean per day before 2026-11-06 | Mean per day since | Conditions on 2026-11-16 |
|---|---|---:|---:|---:|---:|---|
| culture_media | pop-culture | 119 | 2.04 GB | 5.9 MB | 95.3 MB | 1078 |
| economy | economy | 119 | 1.05 GB | 4.5 MB | 38.8 MB | 528 |
| finance | finance, earnings, business | 119 | 1.91 GB | 6.4 MB | 82.8 MB | 682 |
| geopolitics | geopolitics, world | 119 | 2.28 GB | 15.9 MB | 42.0 MB | 774 |
| politics | politics, elections | 119 | 4.35 GB | 22.3 MB | 135.1 MB | 385 |
| tech_ai | tech, ai, science | 119 | 1.36 GB | 5.7 MB | 50.6 MB | 124 |

Size is not the constraint: every priority tag over every eligible day is a few GB, and the research profile allows 50 GB cumulative (5.28 GB used). The constraints are:

1. **Day allowance (decisive, unverified).** Pricing page: "Free plan: 2 days in Parquet files older than 14 days". The page does not say whether "2 days" means two distinct days in total, two per period, or a 2-day-wide window. If it means two distinct days in total, only one more day than the consumed 2026-11-16 can ever be obtained on the free plan. Verification: one ordinary request after the quota reset (2026-12-07 00:00 UTC) asking for a 2026-11-17 partition, or the written answer of the provider; NOT attempted.
2. **Metadata cost.** End dates (needed to schedule decisions and horizons) cost one request per condition; `/markets` cannot filter by category, event or end date. About 9.5 days of the 400-request quota per recorded day of priority conditions. Experiment 2 obtained end dates for 7 of 774 geopolitics conditions. Event identity is also missing (slug families only).
3. **Resolution.** A 30d decision on day D needs a scheduled end near D+30 that has RESOLVED before evaluation (today 2026-12-05) and is outside the sealed window (end 2026-10-01..2026-11-15). Usable D for 30d: 2026-07-25..2026-08-31 and 2026-10-16..2026-11-05 (ends 2026-11-16..2026-12-05). Days after 2026-11-05 cannot yield resolved 30d decisions yet. Politics, geopolitics and economy markets resolve late: 2 of 44 had a verified outcome 19 days later.
4. **Selection.** Before 2026-11-05 18:30 UTC the recorder held only the ~2,100 markets with the largest LIFETIME volume. That selection uses information not known at the time (a market that later became large). Results on those days describe markets that later became large. Broad coverage exists only from 2026-11-06: 15 admissible days other than the consumed one.
5. **Sealed window.** Applied as in experiment 2: markets whose scheduled end falls in 2026-10-01 to 2026-11-15 are excluded; observation days inside that range stay usable. This is an interpretation of the existing guard and needs the owner's confirmation.

Forecast of decision instants (politics and technology only, from the end-date density of 509 conditions; ASSUMES other days resemble 2026-11-16):

| Scenario | Observation days | 30d | 14d | 7d | 72h | 24h | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| literal_two_day_plan | 1 | 0.1 | 6.0 | 2.7 | 8.0 | 7.0 | 23.9 |
| rolling_cutoff_10_days | 10 | 1.4 | 60.0 | 27.1 | 80.0 | 70.0 | 238.6 |
| rolling_cutoff_30_days | 30 | 4.3 | 180.0 | 81.4 | 240.0 | 210.0 | 715.7 |

Decision instants are not independent observations: a market contributes one per horizon, and markets of one event share an outcome. The 30-day horizon is nearly empty in this density, so CAL60-30D, the strategy the owner wants tested, is the least testable.

## 3. Statistical power (80 percent power, two sided, observed cluster sd 0.45)

| Net advantage to detect | Independent clusters, single test | With Holm over 9 strategies |
|---|---:|---:|
| 1% | 16,141 | 26,867 |
| 2% | 4,036 | 6,717 |
| 3% | 1,794 | 2,986 |

With the observed cluster sd, 300 independent event groups detect a net advantage of about 7.3% (single test) to 9.5% (Holm over 9 strategies) of capital deployed, not 1 to 3 percent. Detecting 1 to 3 percent needs the cluster counts in clusters_needed (thousands). A free-plan archive cannot supply that for politics or geopolitics; the project can estimate the size of a gap with a wide interval and can rule out large advantages, but cannot confirm a small one.

## 4. What I recommend

* Do not launch another economic campaign yet.
* Ask Vike (or send one ordinary request after the 2026-12-07 reset, owner's choice) what "2 days" means. This answer decides everything else.
* If the allowance is unlimited rolling: a 15-to-30-day sample is feasible in storage and quota only if metadata is solved. Options for metadata that need the owner's decision: (a) accept slug-word list sweeps and a smaller, non-random universe; (b) one-off public Polymarket Gamma lookups through `ingestion/http.py` for end dates, categories and event ids (read-only, allowlisted, but you asked me not to start direct Polymarket collection while the access gate is open, so I have not).
* If the allowance is literally two days: report that the free plan cannot answer the question, and choose between the paid files add-on (not authorised, listed as "Opens soon") and prospective recording, which the current gate forbids.
* Reframe the goal: with these sample sizes the honest output is an interval for the size of any calibration gap per domain, which can rule out large effects. It cannot confirm a 1 to 3 percent edge.

Proposed registration: `proposed_registration.yaml` (DRAFT, not in force). Commands: `operational_commands.md`. Coverage view: `coverage_dashboard.html`.
