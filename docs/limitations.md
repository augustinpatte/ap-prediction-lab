# Limitations and disclosures

## The big ones
1. **No wallet data.** The wallet hypotheses (S05 to S09, 25 experiments) were not tested on real
   data. Wallet code has only run on synthetic data and a fake API server.
2. **Too few independent events.** 143 clusters against a target of 200. Development 86,
   validation 29, final 28.
3. **Validation is one game on about one day** (Counter-Strike). It cannot show generalization across
   categories or periods. The final holdout is the same kind of data.
4. **Low power.** The primary test can detect a net edge of about 5c per share with 80% power. An edge
   of 1c to 3c would matter and cannot be ruled out.
5. **Selection bias.** The vendor chose seven showcase chapters. Not a random sample, no long history.
   Survivorship cannot be measured: the full list of markets that existed is unknown.
6. **Execution is approximate.** No queue position, no market impact, no venue rejections, third-party
   books, stale stamps (effective delay: median about 2.2 s, 90th percentile about 6.2 s at 2 s
   nominal latency), crossed books on part of the data, minimum order size assumed.
7. **Fees** use the current schedule; historical rates are unverified; esports uses the sports rate.

## Other
- Orders with a crossed pre-trade book (about 12% overall, 14% on Bitcoin) are outside every rule.
  This is not random: crossed books cluster in fast markets. In one checked rule it moved gross by 1c.
- Splits are ordered by event resolution time, so trading windows overlap across splits. Model
  training is purged. Rules need no training. Matches on the same day may share shocks.
- Event clustering is a rule based on labels and time. It may miss correlations.
- Taker orders are inferred; two traders in one millisecond on one side are merged.
- Time to resolution is a proxy for sports and weather. The "late market" results inherit this.
- S18 (related markets) has only weather and Apple bucket sets: a handful of clusters.
- Matched controls match category, price, time and spread. Depth, volume and activity are not
  separate matching dimensions.
- Category base rates and price calibration come from few clusters in several categories.
- Portfolio simulations use one position per market and dollar stakes, a different sample and
  weighting from per-share statistics, so signs can differ. Calendar span includes gaps. Capital
  tied up in disputes or delayed settlement is not modeled beyond the recorded resolution time.
- Robustness scenarios were run for the primary rule and the top development rules, not for all 132.
  There is no systematic neighbor-parameter test per family beyond the grid itself, and no
  per-family ablation write-up: families are compared through the grid, the 2x2 table, model feature
  subsets (S19) and the audit.
- Reconciliation reaches the raw files and a Binance price tape, not Polymarket or the chain.
- The official API adapter and live paper observation never contacted the real services.
- Headline gross and net use different samples (all signals with an uncrossed execution book versus
  filled orders only). In the 2026-11-26 diagnostic, 19 of 173 rule and split pairs with 10 or more
  filled clusters had headline net above headline gross, and 1 had positive net with non-positive
  gross. No single filled trade had net above gross. Example, `S10-n3-w10` validation: on the same 64
  fills, gross +20.29c and net +17.92c; the 6 signals rejected by the price limit had gross -17.92c.
  The opposite also occurs: `S01-abs10000` development drops from +9.92c to +9.00c gross on filled
  trades because the 6 rejected signals were winners. Orders are treated as immediate-or-cancel; a
  resting limit order could fill later and behave differently.
- Specification gap: per-wallet ranking and skill persistence views are not built. The point-in-time
  wallet history and the wallet rules S05 to S09 exist and are tested on synthetic data and fixtures
  only. Without wallet data the dashboard smart money section reports that wallets are unavailable.
- The dry-run replay profit or loss is meaningless: it reuses development data.
- The hash-chained ledger and the holdout lock are tamper-evident or procedural, not tamper-proof.

## Disclosures: what changed, and when
| What | When | Effect on conclusions |
|---|---|---|
| Amendment A1: estimator weighting changed | before any real signal-vs-outcome result; found on synthetic data | removes a false-positive bias |
| Outcome-label mapping probe used all markets, including future final-split markets | before the split existed; label integrity only, no strategy | none expected; disclosed because it touched final outcomes |
| Deflated Sharpe benchmark fixed (tiny-sample trials made it meaningless) | after first real results | reporting statistic only; gates do not use it |
| Added outcome-peeking positive control and pre-trade-quote bias measurement | after first real results | extra checks; no rule or gate changed |
| Added disclosure of validation-only outliers and an esports-only follow-up | after results (post hoc, exploratory) | not evidence for or against any gate |
| HTTP retry bug fixed; unknown execution config keys now rejected; budgets enforced | after first results | no effect on numbers |
| Trades-only path fixed: `validate-data` required order books, so the documented official-API route would have crashed on first run. Report, dashboard and audit had similar assumptions, and the truncation audit was skipped without books. Earlier tests called internal functions, not the commands; a command-line end-to-end test on a fake server now covers it | after first real results | no effect on the real-data numbers; says nothing about whether the real API matches the fake one |
| Campaign run several times while building the tooling | all runs are in the registry; rules and parameters unchanged | recomputation matched with 0 differences |

## V2 (2026-11-27): limitations and disclosures

Numbers are in `reports/v2_report.md`. This section lists constraints, not results.

- **Power.** The calibration cell for the primary question (price near 90 cents, 72 hours before end) holds few
  independent events, so its interval is wide in both splits. A wide interval means "cannot tell", not "calibrated".
  The same applies to category cells (most are under-powered and registered as such) and to every wallet result:
  dataset B has about 250 markets, few wallets with history, and very few validation event clusters.
- **No quotes.** Dataset A has prices only. Net returns are hypothetical sensitivities. Nothing was validated on a
  real order book (dataset C not extended). Dataset D (prospective) was not started.
- **Price meaning is assumed** (trade-derived). Grids are forward-filled.
- **Scheduled end may have been edited** after the decision time. Close time is used only to confirm a market was open.
- **Listing bias.** First K events by ascending id within each (tag, day): related to creation time.
- **Wallets.** Taker side only, thin in-sample history (most wallets appear in very few markets), no maker fills,
  no wealth inference. Fills in the wallet event study are the next trade, not a book fill. Information lag and latency
  (2 s each) are assumed. Roles (market making, hedging, manipulation) cannot be separated.
- **Consistency screens are theoretical.** For complete exhaustive sets with exactly one winner the gross basket
  P&L equals the price-sum deviation by identity.
- **Fee schedules disagree** between the repo file and the docs read on 2026-11-27; every economic statement carries
  a fee multiplier grid.
- **Management simulation** drawdown is sequential, a lower bound. Hedge and sale are equivalent in expected value in this model.

| What | When | Effect on conclusions |
|---|---|---|
| V2-A1: named-outcome markets kept; history processed in hash order | before any V2 data | prevents silently dropping most sports markets |
| V2-A2: finest covering series used for the price at t; calibration subset for all horizons | before any V2 result | precision of decision-time price |
| V2-A3: six registered wallet feature groups, 13 outcomes each, controls from other clusters | before dataset B was downloaded | makes the new-exposure versus reduction question testable |
| V2-A4: conservative interval and p-value for binary cells | found on synthetic data before real results | only widens intervals; 9-of-9 cells are no longer reported as certain |
| V2-A5: a split enters the global correction only with at least min(family minimum, 20) clusters | **after seeing the first full run** | removes meaningless validation p-values (3 to 8 clusters); cannot create a candidate; the earlier run stays in the registry |
| HTTP client made thread-safe, history download threaded | during the download | no effect on data; byte counts verified by a test |
| Two ledger entries are estimates (the first stopped run, manual probes) | 2026-11-27 | the budget uses them as upper-ish estimates |

## V3 limitations (2026-11-27)

- **Evidence level.** Every historical economic number in V3 is L2 (trade-price sensitivity). No order book exists for any
  analysed period, depth was never observed, and the first accessible ask is an assumption (trade-derived price plus a
  half-spread measured on LIVE books in late November 2026). Under the preregistered answer rule YES is impossible at L2.
- **A2 is an earlier period** (events ending 2025-07 to 2025-12). Fee schedule effective dates are undocumented, market
  structure may differ, and the half-spread was measured later. It is independent in events, not in time order.
- **Scheduled end and close time are the latest Gamma metadata**, not historical snapshots. The purged walk-forward
  assumes the market close is the earliest moment an outcome was knowable; embargoes of 0, 2 and 7 days are the sensitivity.
- **Wallet histories.** The 0.45 GB wallet budget bought 40 wallets of the newest 3,000 rows each (median span 36 days,
  October 23 to November 27), because heavy wallets trade about 1,000 markets in five weeks. They do not overlap the
  January to September analysis period, so no wallet signal could be tested against the entry-model events. A deep
  history for every wallet with 5 or more events would need an order of magnitude more than the remaining budget.
  Accounting persistence in this sample is not forecasting skill and is not evidence of copyability.
- **Role recovery.** The API has no role field or fill id; roles come from multiset matching of two feeds. 336 of 14,058
  transactions did not balance; the cause is unestablished.
- **Chain channel.** Verified on 3 live receipts only. No working free endpoint remained; historical exchange versions
  are unverified.
- **REST polling** misses sub-interval moves and has 1-second clock resolution on the reference clock.
- **One candidate** was frozen and the A2 outcomes were opened once for it. The V2 final period was not opened.
- **Mirror cells** count once. The five V2 leads are two patterns seen at several horizons of the same events.
