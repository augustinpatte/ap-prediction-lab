# Genuine EM1 replay results

Evidence label: **retrospective recorded top-of-book (L3-TOB) evaluation of the frozen model with recorded-midpoint input (R1)**. It is not
prospective, not L4, not confirmation and not R0.

## Status: the genuine pilot has NOT produced decisions yet

* Archive acquired and verified: 2 `l1_quotes` partitions for 2026-11-16 (politics, tech), 30.53 MB transferred,
  digests in the pre-registration. Pool: 509 conditions with two tokens each, no overlap with any studied id.
* The pipeline needs each market's scheduled end. Vike returns it only per condition (one request each). **The free-plan quota (400 per day) was
  exhausted** by the first lookup pass, whose in-memory results were lost when HTTP 429 interrupted it. That was an engineering mistake: the loop
  had no checkpoint and was paced at 4 requests per second against a 100-per-minute account limit. The loop now checkpoints every result, paces below
  the limit and stops before the last 25 requests.
* Quota resets 2026-12-02 00:00 UTC. Nothing was invented in the meantime: the candidate manifest honestly shows `0` eligible markets
  and `{'not_looked_up_quota': 509}` exclusions.
* **Zero model invocations on real data, zero simulated acquisitions, zero settled positions. There is no financial result.**
* The same code was run on real quote rows with INVENTED end dates as a mechanics check (discarded, never reported as evidence). It worked, and it
  exposed that the archive records only quote changes, which is why amendment A1 adds the state-in-force sensitivity.


## What is proven by tests on a synthetic archive in the real schema
Frozen model invoked on the recorded midpoint (spied); research mode refuses injected decisions; only scheduled horizons are decided; rows after the
decision never enter it; the first valid post-latency row is used even if unfavorable; a missing window is missing evidence, not a substitute; recorded
size limits the fill (7 shares fill 7, 3 shares are refused below the 5-share minimum); portfolios share one observation; the event cap binds across
markets of one event.
