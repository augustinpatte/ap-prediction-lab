# Execution quality

Funnel fields reported per arm (from the persisted journal, never typed): scheduled horizons, decisions recorded, model invocations, eligible A and B
signals, execution attempts, valid first quotes, rejected prices (price ceiling), insufficient depth or size, excessive waiting or missing window,
accepted simulated acquisitions. Every acquisition records best ask, executed quantity, levels consumed, volume-weighted price, fee, total cost, ceiling,
observed spread, execution time and observation source (and the observation mode).

Design findings so far (no market data result is implied):
* The archive stores only rows where the top of book changed. A strict "first row inside 60 seconds" rule therefore cannot fill in quiet markets;
  that share is measured by the pilot as `no_valid_post_latency_book` and reported as missing evidence. The state-in-force mode is an exploratory
  sensitivity (amendment A1), never merged with the primary.
* L1 rows give size at the best level only; deeper levels are treated as absent, which understates available depth and is conservative.
* Fees are the assumed category schedule; historical validity is **unverified**, so no net profitability is claimed. After-the-fact cost sensitivity at
  x0, x1 and x2 is reported separately.
