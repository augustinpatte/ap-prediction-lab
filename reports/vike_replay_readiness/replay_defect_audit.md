# Replay engine: defects found and fixed

No instant had been replayed before these fixes, so no journal or account had to be corrected. The frozen VIKE-EXP-1 decision table and signals were rebuilt offline after the changes and their hashes are identical.

| Defect | Fix | Regression test |
|---|---|---|
| Year 2026 hardcoded in the temperature slug | Year read from the slug; impossible dates refused | test_the_year_is_read_from_the_slug, test_a_new_year_market..., test_the_sixty_instants... |
| Weather and culture shared one account per model | One account per study, model and arm | test_a_weather_account_cannot_spend_culture_capital |
| Second outcome taken as the mirror of the first book | Own book for price, size and decision ask; rejected if unverified | test_the_second_outcome_is_priced..., test_an_unverified_second_book... |
| Station rules rebuilt from a mutable cache, one old description | Committed pinned rules, checked daily per city-date | test_a_changed_rule_leaves_the_series_out, test_rules_check... |
| A position without a verifiable system was marked once and never retried | Every unproven position is asked again on every run | test_pending_until_the_chain_shows_a_result... |
| Mutable state file could disagree with the journal after an interruption | Write-once journals in a hash chain; accounts recomputed from them | test_frozen_files_are_write_once..., test_a_changed_journal_breaks_the_chain |
| Snapshot and cache files could be left half written and then read | Atomic writes; torn index and log lines ignored | test_torn_lines_from_an_interrupted_run... |
| Two runs at once could double positions | Lock file | test_two_runs_cannot_overlap |
| A quota stop in the replay also cancelled settlement and the next snapshot | Steps are independent; a stopped instant is not journaled and is retried | test_a_quota_stop_during_the_replay... |
| A forecast download error aborted every model | Only W1 is lost; a refusal is latched | test_forecast_failure..., test_a_weather_data_refusal... |
| A settlement could free capital for an instant that preceded it | Capital is free only if the proof was final before the instant | test_capital_returns_only_after... |
| Culture events already scored in VIKE-EXP-1 could re-enter as new | Excluded by event id | test_events_scored_in_vike_exp_1_are_not_new |
| Nothing computed the registered statistics | Evaluation points fixed (A5), computed once, Holm over two | test_nothing_is_computed_before..., test_each_hypothesis_is_computed_once... |
| An early run could freeze a universe with no temperature market listed yet | No snapshot is written in that case | test_a_snapshot_taken_before_the_markets_are_listed... |
| Fractional payouts could drop R_C below its 100 events | The minimum is counted on binary outcomes | test_fractional_culture_payouts... |
| Bars in account names broke the status tables | Escaped | test_status_reports_concentration_without_a_test |
| Offline tests wrote into the real experiment registry (introduced and caught in this work; lines removed before commit) | Only the real campaign folder writes there | test_offline_runs_never_write_to_the_real_registry |
| The daily command started without any preflight | It makes no request without a passed preflight of the current binding | test_without_a_passed_compatible_preflight... |
| Preflight passed with a single confirmed city and a single second book | All 20 cities, 40 contracts, complete windows, paired books at decision and execution | test_all_twenty_cities..., test_preflight_fails_without... |
| A new condition of a protected event could be admitted | Parent event id checked after metadata, before admission | test_a_new_condition_of_a_protected_culture_event..., test_a_temperature_market_of_a_protected_event... |
| No limit of four culture markets per event | Registered hash order and limit, over the whole campaign | test_four_markets_of_an_event..., test_the_limit_per_event_holds... |
| A truncated quote window left an instant journaled like a complete one | Up to 20 resumable pages; otherwise journaled as partial with the markets not observed | test_a_window_that_cannot_be_completed..., test_a_paginated_window_resumes... |
| Positions opened but not settled left R_W waiting for ever | Dated settlement deadline, then a result or a shortfall | test_a_settlement_shortfall_ends..., test_an_incomplete_settlement_pass... |
| Nothing tied the replay to the frozen files | Committed binding checked before any request | test_an_incompatible_change_stops..., test_the_committed_binding_matches... |
| Chain reads were uncounted, and the evaluation asked a refused endpoint again | One budget per run, day and campaign; a refusal is latched | test_a_refused_endpoint..., test_chain_reads_are_capped... |
| The daily temperature listing overwrote the cached listing of VIKE-EXP-1, so its sample and the preflight sample would have vanished | A recorded response is never replaced | test_a_fresh_request_never_replaces... |

## The two outcome books on Protocol V2

**NOT RUN.** The Vike account was at its daily reserve (resets 00:00 UTC on 2026-12-09). Until it runs, nothing is known about the two books or the rule text of Protocol V2 temperature markets.

Whatever that check shows, the engine does not use the mirror relation: it reads the bought side from its own book.

## Spread rules: two different ones

* Daily replay (registered, unchanged): a market is scored when the FIRST token has ask minus bid of at most 10 cents. This is the VIKE-EXP-1 rule.
* Original EM1 economic pilot (`config/preregistration_em1_economic.yaml`, `half_spread_gate: 0.01`): an acquisition was also rejected when the CHOSEN side had ask minus bid above 2 cents at the decision.
* The VIKE-EXP-1 weather figures were therefore produced under a looser spread rule than the one EM1 was first tested with. The strict rule now runs as the separately registered sensitivity S1 (accounts `EM1-SPREAD1`), outside the tested family.

## Correlated weather positions

Cities on one date share weather systems, and the allocation rule (frozen) does not know it. The status report shows, for each weather account, the number of dates and cities and the largest share of cost in one date, city and region. R_W resamples whole dates, which keeps same-day correlation inside one block. Beside it, and without a p-value, the final result shows the return with blocks of 3 and 7 consecutive days. With 60 instants there are at most 9 blocks of 7 days: read them as rough.

## Historical findings, preserved (exploratory, not independently demonstrated)

| Account (weather, retrospective) | Positions | Event groups | Cumulative cost | Net | Per dollar | On 1000 initial |
|---|---:|---:|---:|---:|---:|---:|
| EM1 reference | 143 | 108 | $1,249.63 | $63.70 | +5.10% | +6.37% |
| EM1 TARGET50 | 127 | 102 | $3,518.06 | $332.27 | +9.44% | +33.23% |
| EM2-MF-0 reference | 138 | 106 | $1,220.54 | $74.66 | +6.12% | +7.47% |
| EM2-MF-0 TARGET50 | 114 | 97 | $3,418.55 | $274.68 | +8.04% | +27.47% |
| W1 reference | 655 | 233 | $4,392.21 | $-603.82 | -13.75% | -60.38% |
| W1 TARGET50 | 170 | 106 | $2,581.75 | $-715.10 | -27.70% | -71.51% |

Midpoint 5 to 15 cents: 228 observations, mean price 9.21%, weighted observed frequency 4.71%.
Registered verdicts, unchanged: W1 NOT_DEMONSTRATED, W2 NOT_DEMONSTRATED.

## Limits that remain

* Delayed replay: no order could have been placed; fills are the first recorded book 10 minutes after the decision.
* Fees are assumed; see `fee_assumption_audit.md`.
* NOT FIXED, owner decision: culture discovery reads only the first 100 active listing rows of each word. Listing pages come newest end date first (observed on closed listings, assumed for active ones), so a word with more than 100 active markets can hide those ending tomorrow or in 7 days. R_C could fall short for that reason alone.
* A resumed paginated window assumes the provider cursor stays valid between runs (not verified). If not, the day is missed.
* One market description per city-date is checked; siblings of the event are assumed to share its rules.
* The rules baseline comes from legacy-system descriptions of November 2026.
* Capital of a settled position is freed from the time the chain was read, so it can lag by a day and depends on the hour of the run. This affects mostly the TARGET50 accounts. Running late in the daily window settles more of the morning.
* `Open-Meteo` and station data are fetched after the instant; the values are those that existed 48 hours before each hour.
* R_W has 60 instants at most. Missed days (2026-12-08 is one) reduce what can be reached.
