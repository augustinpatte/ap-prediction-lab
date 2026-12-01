# Statistical evidence

No settled positions exist, so there is no realized frequency, no calibration and no interval. The statistical machinery (`evaluation.py`: weighted cluster bootstrap with a fixed seed, effective cluster size, profit concentration, return excluding the largest cluster, after-the-fact fee x0/x1/x2 sensitivity, calibration of the sides actually bought, peak event exposure, daily returns, utilization) is tested on synthetic settlements and runs automatically in the `settle` stage.

The unit of inference is the cluster, never the trade or the snapshot. For this pilot event ids are unavailable, so clusters are reported per
condition and per slug family (a heuristic lower bound on dependence); related-event dependence is unknown. With a single UTC day the pilot can measure
execution feasibility and yield a descriptive economic number, not a significance test. EM1's global Brier improvement was effectively zero, so the
question is conditional: do the selected positions earn after recorded size and costs.
