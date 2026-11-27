# Data dictionary

All times are UTC epoch milliseconds. All prices are probabilities in the YES point of view.
"Observed" = present in the source. "Inferred" = computed or assumed by this project.

## markets.parquet
| Column | Meaning | Origin |
|---|---|---|
| market_id, condition_id | stable ids | observed |
| source, chapter, series | provenance | observed |
| category | crypto, sports, esports, weather, finance, ... | inferred from chapter or tags |
| event_label, question | text | observed |
| cluster_id | unit of statistical independence | inferred |
| group_id | related-market group | inferred |
| yes_label, no_label | first outcome label is YES | observed order, mapping checked |
| open_ms | market open | observed |
| scheduled_close_ms | real schedule for Bitcoin and Apple; placeholder for sports and weather | observed, unreliable |

## outcomes (outcomes_research.parquet, data/protected/outcomes_final.parquet)
market_id, y (1 YES, 0 NO, null otherwise), resolved_ms, status (resolved, non_binary, unresolved).
Only `resolved` is scored.

## orders_*.parquet (one row per reconstructed taker order)
| Column | Meaning | Origin |
|---|---|---|
| t_ms, seq | time and order within market | observed / inferred |
| side | +1 buy YES, -1 sell YES | observed trade side, read as taker side (validated against books) |
| n_fills, shares, vwap, last_px | aggregated fills | inferred grouping |
| notional | capital at risk in the traded direction (USD) | inferred |
| pre_bid, pre_ask, pre_depth5_* , pre_crossed | book before the order | observed (previous trade price for API data) |
| wallet, tx_hash | empty in the sample; present from the official API | observed |

For API data one order = (transaction, wallet, direction). One wallet is not one person.

## obs_*.parquet (book observations, sample only)
t_ms, bid, ask, depth5_bid, depth5_ask, crossed, bid_px/bid_sz/ask_px/ask_sz (10 levels).

## Features (features_<version>.parquet)
All use information available before or at the order.
| Feature | Meaning |
|---|---|
| mid_pre, spread_pre, book_imbalance, rel_depth | pre-order book state; order size over displayed depth |
| size_med_prior, size_rel_median, size_pct | size against that market's previous orders |
| rel_volume_1h | size against the previous hour's volume |
| rv_W, range_W, nord_W | volatility, price range, order count over window W seconds |
| rvpct_W, rangepct_1800 | rank against strictly earlier observations in the category |
| mom_W | mid change over W |
| ofi_W, ofi_n_W | signed flow imbalance and count |
| cluster_n_W, cluster_notional_W | same-direction orders in a short window |
| secs_to_sched_close | proxy only, see scheduled_close_ms |
| is_grid | one row per market per 10 minutes, for unconditional studies and models |
| w_rel_size, w_prior_trades, w_skill, w_events, w_cat_skill, w_cat_events | wallet history from markets resolved before t (API data only) |

## Banned fields
`volume_usd` (contradicts the trade tape: for example about 61k USD listed against about 11.3M USD
traded on the Bitcoin chapter), `y`, `resolved_ms`, `status`, `winning_outcome`, `split`.

## Experiment registry (experiments/results/registry.jsonl)
Append-only. One line per experiment per run: ids and versions, config hash, seed, parameters,
training and validation periods, execution assumptions, observation counts, results, q-values,
compute seconds, limitations, status (FAILED, INCONCLUSIVE, PROMISING_RESEARCH, INVALID_DATA).
"executed": false marks registered experiments that could not run.
