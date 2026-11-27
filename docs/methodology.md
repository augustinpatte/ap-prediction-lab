# Methodology

## Pipeline
raw files -> canonical tables (YES point of view) -> point-in-time features -> signals ->
simulated fills -> outcome scoring -> statistics -> gates -> independent audit -> holdout (if earned).

Outcomes are stored apart from market metadata. The feature builder refuses outcome columns, so a
strategy rule cannot see them.

## Taker orders and "large"
Consecutive fills in one market, same millisecond, same side form one taker order. This is an
inference: without wallet ids two traders can be merged. Large (primary): size percentile >= 0.95
against that market's previous 500 orders, at least 50 prior orders.

## Stable and volatile
Realized volatility of the mid over the previous 1800 s, ranked against strictly earlier
observations in the same category. Stable: bottom third. Volatile: top third. Filters: at least 10
orders in the window, spread <= 5c, mid in [0.05, 0.95].

Two filters follow from needing a valid mid: an order whose PRE-trade book was crossed matches no
rule (no mid), and gross edge is left blank when the book at execution time is crossed. In an
independent recomputation of `S01-abs10000`, keeping such rows moved development gross from +9.9c to
+8.9c. `scripts/independent_check.py` reproduces that rule without the project's strategy, execution
or statistics code and matches gross and net to floating-point precision.

## Execution
Decision at the signal timestamp. Fill on the first book observed at or after decision + latency
(2 s base). Rejected if: no book within 300 s, crossed book, spread > 10c, price beyond a limit
(signal's last price + 5c), or too few shares. The order walks displayed depth. Taker fee:
rate x p x (1 - p). Positions are held to settlement.

Why "first book after" and not "last known book": in this sample, book changes are stamped with the
time of the NEXT trade, so right after a large order the last known book is still the old one.
Measured effect of filling at the quote shown before the signal order: about -0.2c to +0.3c per share
on average for the rules checked. Smaller than feared here; the causal rule is kept.

## Accounting layers (per share)
1. gross: payoff minus token mid at the first causal observation (not tradeable)
2. after fees at mid
3. after execution: payoff minus simulated fill price
4. net: after execution minus taker fee
Platform rewards are excluded. Operating costs are applied in the portfolio simulation.

## The weighting, and the bias it fixes (Amendment A1)
The first pre-registered estimator averaged inside each event, then gave every event equal weight.
That divides each signal by its event's total signal count, which includes LATER signals. Later
signals depend on the price path, so weights were correlated with results. On synthetic efficient
markets the momentum rule showed +2.47c (t = 16.9 across 60 seeds) and was "significant" in 58% of
seeds. The replacement w = 10/(10 + earlier signals in the same event) uses only the past:
+0.03c (t = 0.2). After the change, 100 null seeds gave 2% to 7% false positives on the seven
calibration rules. The change was made before any strategy result on real data.

## Inference
- Estimate: sum(w x) / sum(w).
- 95% CI: bootstrap over whole event clusters.
- p-value: sign-flip permutation on cluster sums (net: one-sided; gross: two-sided).
- Multiplicity: Benjamini-Hochberg over every executed experiment, per metric and split.
- Overfitting: probability of backtest overfitting (CSCV) and Deflated Sharpe.
- Matched controls: orders no larger than their prior median, matched on category, price, time to
  scheduled close and spread, leaving the signal's own event out. Liquidity, volume and activity are
  handled by the activity filter and spread stratum only: a weaker match than requested.

## Splits and holdout
Event clusters sorted by resolution time: 60% development, 20% validation, 20% final, by cluster
count. Final outcomes are written to `data/protected/` and removed from the research table. Release
needs a non-empty frozen candidate file with a matching hash and works once. This is a procedural
guard: whoever owns the files can bypass it.

## Candidate gates (in `config/preregistration.yaml`)
Development: BH q < 0.10 on net, net > 0, at least 20 filled clusters. Validation: net > 0, gross > 0,
at least 10 filled clusters. At most 5 candidates. The audit can only downgrade.
Gates map to the brief: A data integrity, B predictive value, C independent validation, D economic
robustness, E statistical reliability, F concentration resistance, G prospective (not reached).

## Models (S19, S20)
Logistic regression, shallow trees, a small forest and small LightGBM. Development predictions come
from expanding chronological cluster folds; training labels must be resolved before the first
decision of the test block. A trade needs |model - mid| >= 3c.

## Stack choices
Polars + Parquet cover every query, so DuckDB and pandas are not dependencies. Optuna is not used:
the grid is fixed in advance, because tuning on 86 development clusters mostly buys overfitting.

## Synthetic checks
`synthetic/` builds markets whose true probability is known, with optional planted informed orders or
skilled wallets. Used only to test the instrument. It detected planted size effects reliably
(S01, S02), the planted skilled-wallet effect 70% of the time (S06), and was weak for the primary
rule (25% power) and the consensus rule (15%).
