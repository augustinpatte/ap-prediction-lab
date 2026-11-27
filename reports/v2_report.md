# AP Prediction Lab V2: extended research report

Private research. Simulation only. No order was placed, previewed or authenticated. The owner's belief that an advantage may exist carries no weight here. An apparent advantage that disappears after realistic costs, independent validation or multiple-testing correction is not a validated advantage.

Evidence labels: FACT (observed counts and frequencies), ESTIMATE (statistical, event-clustered), SENSITIVITY (hypothetical costs, no quotes exist), EXECUTION (none exists).

## Conclusion

- 584 experiments were registered (pre-registered cap 700). Families: C1_cells 177/210 executed, C2_category 39/108 executed, C3_drift 12/12 executed, C4_regimes 45/60 executed, C5_models 0/28 executed, F_models 8/8 executed, K_consistency 6/14 executed, P_management 36/36 executed, R_interaction 12/30 executed, W_wallet 63/78 executed.
- development: 390 tests with enough clusters, 34 with raw p below 0.05 (about 19.5 expected if every null were true), 4 with Benjamini-Hochberg q below 0.10.
- validation: 304 tests with enough clusters, 31 with raw p below 0.05 (about 15.2 expected if every null were true), 16 with Benjamini-Hochberg q below 0.10.
- Calibration candidates passing development and validation: 0; after the global correction: 0.
- Final holdout (2026-10-01 to 2026-11-15): **SEALED: no candidate passed development, validation and global correction**.

## 1. Statistical calibration (dataset A)

Label: ESTIMATE for differences and intervals, FACT for counts, SENSITIVITY for net returns. Accuracy and economics are always reported separately: a high success rate is not a positive expected return.

### Primary question: contracts priced near 90 cents, 72 hours before scheduled end

| variant | split | obs | events | avg price | frequency | freq minus price [95% CI] | net buy (base cost) | net buy complement (base cost) |
|---|---|---|---|---|---|---|---|---|
| primary_calibration_subset_weighted | development | 41 | 40 | 89.7% | 94.8% | +5.07c [-9.22c, +10.65c] | +3.64c | -6.49c |
| primary_calibration_subset_weighted | validation | 32 | 30 | 90.3% | 91.4% | +1.15c [-18.51c, +8.08c] | -0.08c | -2.38c |
| unweighted | development | 41 | 40 | 89.7% | 95.1% | +5.39c [-6.25c, +10.56c] | +4.00c | -6.79c |
| unweighted | validation | 32 | 30 | 90.5% | 87.5% | -3.01c [-19.72c, +6.58c] | -4.26c | +1.76c |
| one_market_per_event | development | 24 | 24 | 89.9% | 95.8% | +5.98c [-10.09c, +10.67c] | +4.57c | -7.39c |
| one_market_per_event | validation | 14 | 14 | 90.0% | 92.9% | +2.89c [-21.44c, +10.40c] | +1.60c | -4.18c |
| all_sampled_markets | development | 86 | 84 | 89.7% | 93.8% | +4.08c [-8.26c, +9.18c] | +2.66c | -5.50c |
| all_sampled_markets | validation | 62 | 53 | 90.1% | 91.6% | +1.43c [-15.87c, +7.70c] | +0.20c | -2.66c |
| excluding_stale_or_extreme | development | 41 | 40 | 89.8% | 95.2% | +5.46c [-7.80c, +10.54c] | +4.04c | -6.88c |
| excluding_stale_or_extreme | validation | 28 | 27 | 90.6% | 90.3% | -0.28c [-20.47c, +7.77c] | -1.50c | -0.95c |

Reading rule, fixed before looking: the finding counts only if the interval excludes zero in both splits AND the net return lower bound is above zero in both at the base cost.
- development: interval includes zero; net_buy lower bound not above zero; validation: interval includes zero; net_buy lower bound not above zero.

### Actual frequencies for high-probability contracts (calibration subset, event-weighted)

**Horizon 72h**

| level | split | obs | events | avg price | frequency | freq minus price [95% CI] | q | net buy | net buy complement |
|---|---|---|---|---|---|---|---|---|---|
| 0.85 | development | 40 | 39 | 84.4% | 86.9% | +2.44c [-14.80c, +13.40c] | 1.0 | +0.91c | -3.96c |
| 0.85 | validation | 20 | 20 | 85.2% | 94.1% | +8.86c [-15.81c, +15.12c] | 0.864 | +7.40c | -10.32c |
| 0.90 | development | 41 | 40 | 89.7% | 94.8% | +5.07c [-9.22c, +10.65c] | 1.0 | +3.64c | -6.49c |
| 0.90 | validation | 32 | 30 | 90.3% | 91.4% | +1.15c [-18.51c, +8.08c] | 1.0 | -0.08c | -2.38c |
| 0.95 | development | 49 | 49 | 94.0% | 86.3% | -7.74c [-23.28c, +3.66c] | 1.0 | -8.98c | +6.50c |
| 0.95 | validation | 33 | 33 | 94.2% | 93.1% | -1.12c [-19.49c, +6.18c] | 1.0 | -2.32c | -0.09c |
| 0.97 | development | 40 | 40 | 96.8% | 98.1% | +1.26c [-11.57c, +3.30c] | 1.0 | +0.14c | -2.39c |
| 0.97 | validation | 28 | 28 | 96.6% | 100.0% | +3.39c [-13.31c, +3.59c] | 1.0 | +2.27c | -4.51c |
| 0.98 | development | 40 | 38 | 98.0% | 100.0% | +1.98c [-11.02c, +2.07c] | 1.0 | +0.90c | -3.07c |
| 0.98 | validation | 26 | 26 | 98.1% | 100.0% | +1.88c [-16.10c, +1.96c] | 1.0 | +0.81c | -2.95c |
| 0.99 | development | 134 | 102 | 99.1% | 98.8% | -0.38c [-6.08c, +0.89c] | 1.0 | -1.42c | -0.65c |
| 0.99 | validation | 92 | 68 | 99.2% | 100.0% | +0.82c [-5.96c, +0.91c] | 1.0 | -0.21c | -1.85c |

**Horizon 24h**

| level | split | obs | events | avg price | frequency | freq minus price [95% CI] | q | net buy | net buy complement |
|---|---|---|---|---|---|---|---|---|---|
| 0.85 | development | 41 | 40 | 84.5% | 89.3% | +4.82c [-11.75c, +13.93c] | 1.0 | +3.37c | -6.27c |
| 0.85 | validation | 22 | 22 | 84.1% | 60.2% | -23.86c [-48.20c, -1.96c] | 0.51 | -25.15c | +22.56c |
| 0.90 | development | 48 | 46 | 90.2% | 90.5% | +0.30c [-14.63c, +7.62c] | 1.0 | -1.06c | -1.66c |
| 0.90 | validation | 29 | 28 | 90.3% | 92.9% | +2.64c [-16.85c, +10.33c] | 1.0 | +1.35c | -3.93c |
| 0.95 | development | 44 | 44 | 94.0% | 89.5% | -4.52c [-20.05c, +6.07c] | 1.0 | -5.74c | +3.30c |
| 0.95 | validation | 29 | 29 | 94.0% | 96.8% | +2.76c [-15.67c, +6.36c] | 1.0 | +1.55c | -3.97c |
| 0.97 | development | 33 | 33 | 96.7% | 95.9% | -0.74c [-17.84c, +3.40c] | 1.0 | -1.87c | -0.39c |
| 0.97 | validation | 19 | 19 | 96.7% | 100.0% | +3.34c [-19.53c, +3.57c] | None | +2.22c | -4.46c |
| 0.98 | development | 32 | 31 | 98.1% | 100.0% | +1.93c [-13.95c, +2.05c] | 1.0 | +0.85c | -3.01c |
| 0.98 | validation | 19 | 19 | 98.1% | 100.0% | +1.94c [-21.72c, +2.11c] | None | +0.87c | -3.00c |
| 0.99 | development | 223 | 153 | 99.5% | 100.0% | +0.50c [-2.75c, +0.58c] | 1.0 | -0.51c | -1.52c |
| 0.99 | validation | 150 | 90 | 99.6% | 100.0% | +0.42c [-4.82c, +0.49c] | 1.0 | -0.60c | -1.43c |

**Horizon 7d**

| level | split | obs | events | avg price | frequency | freq minus price [95% CI] | q | net buy | net buy complement |
|---|---|---|---|---|---|---|---|---|---|
| 0.85 | development | 22 | 22 | 85.2% | 83.7% | -1.47c [-24.78c, +14.62c] | None | -2.94c | -0.00c |
| 0.85 | validation | 16 | 15 | 85.6% | 100.0% | +14.43c [-11.16c, +15.04c] | None | +12.91c | -15.96c |
| 0.90 | development | 29 | 29 | 89.6% | 92.2% | +2.64c [-16.05c, +10.79c] | None | +1.26c | -4.02c |
| 0.90 | validation | 20 | 19 | 89.4% | 82.6% | -6.76c [-33.02c, +8.37c] | None | -8.14c | +5.38c |
| 0.95 | development | 20 | 20 | 94.3% | 91.1% | -3.16c [-26.88c, +6.06c] | None | -4.38c | +1.94c |
| 0.95 | validation | 18 | 17 | 94.2% | 97.4% | +3.25c [-21.17c, +6.18c] | None | +2.10c | -4.41c |
| 0.97 | development | 16 | 16 | 96.6% | 77.8% | -18.87c [-47.50c, +3.42c] | None | -19.99c | +17.75c |
| 0.97 | validation | 9 | 8 | 96.5% | 100.0% | +3.50c [-35.65c, +3.79c] | None | +2.47c | -4.53c |
| 0.98 | development | 10 | 10 | 98.1% | 100.0% | +1.89c [-33.88c, +2.11c] | None | +0.88c | -2.91c |
| 0.98 | validation | 6 | 5 | 98.3% | 100.0% | +1.66c [-48.68c, +1.80c] | None | +0.64c | -2.68c |
| 0.99 | development | 15 | 14 | 99.1% | 100.0% | +0.85c [-26.41c, +1.14c] | None | -0.16c | -1.86c |
| 0.99 | validation | 17 | 17 | 99.2% | 100.0% | +0.81c [-22.36c, +1.04c] | None | -0.20c | -1.83c |

### All horizons, all levels: where the interval excludes zero

| cell | split | events | diff [95% CI] | BH q (calibration family) |
|---|---|---|---|---|
| C1|30d|0.20|A | development | 61 | -15.89c [-19.00c, -6.00c] | 0.164 |
| C1|30d|0.30|A | development | 44 | -17.85c [-24.94c, -3.21c] | 0.369 |
| C1|30d|0.40|A | validation | 39 | -17.88c [-29.18c, -0.45c] | 0.510 |
| C1|30d|0.60|B | development | 40 | +18.50c [+1.45c, +29.48c] | 0.326 |
| C1|30d|0.60|B | validation | 36 | +18.62c [+0.58c, +30.05c] | 0.483 |
| C1|30d|0.70|B | development | 43 | +16.40c [+1.00c, +24.10c] | 0.455 |
| C1|30d|0.80|B | development | 49 | +16.33c [+4.13c, +20.47c] | 0.303 |
| C1|7d|0.30|A | development | 116 | -10.35c [-17.16c, -1.03c] | 0.400 |
| C1|7d|0.50|B | validation | 73 | +13.33c [+0.22c, +24.68c] | 0.457 |
| C1|7d|0.70|B | development | 113 | +11.85c [+2.53c, +18.49c] | 0.356 |
| C1|72h|0.30|A | validation | 104 | -12.37c [-19.43c, -2.38c] | 0.220 |
| C1|72h|0.50|A | validation | 107 | -12.72c [-22.42c, -1.80c] | 0.301 |
| C1|72h|0.50|B | validation | 103 | +13.45c [+2.31c, +23.26c] | 0.287 |
| C1|72h|0.70|B | validation | 99 | +12.98c [+2.69c, +20.32c] | 0.212 |
| C1|24h|0.30|A | development | 175 | -10.54c [-16.31c, -3.01c] | 0.168 |
| C1|24h|0.30|A | validation | 98 | -15.61c [-22.11c, -5.91c] | 0.067 |
| C1|24h|0.85|A | validation | 22 | -23.86c [-48.20c, -1.96c] | 0.510 |
| C1|24h|0.70|B | development | 180 | +11.05c [+3.67c, +16.72c] | 0.164 |
| C1|24h|0.70|B | validation | 94 | +14.69c [+4.56c, +21.63c] | 0.141 |
| C1|6h|0.30|A | development | 151 | -9.01c [-15.37c, -0.74c] | 0.369 |
| C1|6h|0.30|A | validation | 83 | -17.41c [-23.33c, -7.35c] | 0.031 |
| C1|6h|0.70|B | development | 151 | +9.69c [+1.48c, +15.96c] | 0.369 |
| C1|6h|0.70|B | validation | 83 | +16.16c [+5.81c, +22.54c] | 0.106 |
| C1|1h|0.30|A | validation | 64 | -16.21c [-22.92c, -4.20c] | 0.124 |
| C1|1h|0.40|A | validation | 71 | -14.18c [-23.97c, -1.38c] | 0.440 |
| C1|1h|0.70|B | validation | 60 | +18.38c [+6.24c, +24.76c] | 0.099 |

### Frozen candidates

0 cells passed the development screen (q below 0.10, net above zero, at least 30 events); 0 also passed validation (same sign, p below 0.05, net above zero, at least 20 events).

### Calibration models (fitted on development, scored on validation, lower loss than the market price is better)

| model | events | Brier difference vs market [95% CI] | log loss difference vs market [95% CI] |
|---|---|---|---|
| C5|30d|logistic | 179 | -0.00683 [-0.01425, +0.00072] | -0.01667 [-0.03477, +0.00243] |
| C5|30d|isotonic | 179 | -0.00973 [-0.01844, -0.00065] | -0.01999 [-0.04831, +0.00929] |
| C5|30d|hierarchical | 179 | -0.00684 [-0.01436, +0.00069] | -0.01693 [-0.03493, +0.00215] |
| C5|30d|regime | 179 | -0.00747 [-0.01576, +0.00088] | -0.01554 [-0.03676, +0.00526] |
| C5|14d|logistic | 251 | -0.00216 [-0.00579, +0.00148] | -0.00747 [-0.01615, +0.00118] |
| C5|14d|isotonic | 251 | -0.00020 [-0.00386, +0.00373] | +0.00772 [-0.00914, +0.02902] |
| C5|14d|hierarchical | 251 | -0.00050 [-0.00455, +0.00353] | -0.00320 [-0.01347, +0.00674] |
| C5|14d|regime | 251 | +0.00089 [-0.00370, +0.00551] | -0.00052 [-0.01122, +0.01048] |
| C5|7d|logistic | 404 | -0.00123 [-0.00298, +0.00058] | -0.00378 [-0.00814, +0.00095] |
| C5|7d|isotonic | 404 | +0.00099 [-0.00148, +0.00374] | +0.00071 [-0.00621, +0.00845] |
| C5|7d|hierarchical | 404 | -0.00108 [-0.00278, +0.00069] | -0.00353 [-0.00775, +0.00117] |
| C5|7d|regime | 404 | +0.00123 [-0.00153, +0.00425] | +0.00319 [-0.00405, +0.01086] |
| C5|72h|logistic | 615 | -0.00096 [-0.00165, -0.00023] | -0.00118 [-0.00412, +0.00188] |
| C5|72h|isotonic | 615 | -0.00052 [-0.00218, +0.00121] | +0.00029 [-0.00537, +0.00591] |
| C5|72h|hierarchical | 615 | -0.00079 [-0.00150, -0.00008] | -0.00085 [-0.00368, +0.00206] |
| C5|72h|regime | 615 | -0.00068 [-0.00207, +0.00072] | +0.00192 [-0.00316, +0.00738] |
| C5|24h|logistic | 678 | -0.00090 [-0.00173, +0.00003] | -0.00185 [-0.00467, +0.00136] |
| C5|24h|isotonic | 678 | +0.00026 [-0.00134, +0.00197] | +0.00016 [-0.00485, +0.00560] |
| C5|24h|hierarchical | 678 | -0.00086 [-0.00168, +0.00005] | -0.00176 [-0.00450, +0.00149] |
| C5|24h|regime | 678 | -0.00134 [-0.00266, +0.00005] | -0.00272 [-0.00696, +0.00208] |
| C5|6h|logistic | 651 | -0.00112 [-0.00205, -0.00020] | -0.00336 [-0.00555, -0.00117] |
| C5|6h|isotonic | 651 | -0.00047 [-0.00232, +0.00142] | -0.00246 [-0.00720, +0.00207] |
| C5|6h|hierarchical | 651 | -0.00115 [-0.00207, -0.00023] | -0.00347 [-0.00568, -0.00135] |
| C5|6h|regime | 651 | -0.00059 [-0.00193, +0.00083] | -0.00172 [-0.00571, +0.00235] |
| C5|1h|logistic | 607 | -0.00189 [-0.00287, -0.00087] | -0.00514 [-0.00729, -0.00280] |
| C5|1h|isotonic | 607 | -0.00220 [-0.00386, -0.00053] | -0.00817 [-0.01303, -0.00349] |
| C5|1h|hierarchical | 607 | -0.00190 [-0.00289, -0.00085] | -0.00521 [-0.00745, -0.00284] |
| C5|1h|regime | 607 | -0.00150 [-0.00301, +0.00001] | -0.00298 [-0.00798, +0.00294] |

### Category and time dependence

Showing the 12 smallest development p-values of 51 executed category and drift tests. Most of these are expected to be noise at this test count.

| test | dev events | dev diff [95% CI] | dev p | dev q | val diff [95% CI] |
|---|---|---|---|---|---|
| C2|7d|middle|pop-culture | 32 | -19.94c [-31.30c, -1.88c] | 0.0338 | 0.455 | +2.61c [-16.99c, +23.67c] |
| C3|7d|heavy_favorite | 44 | +8.45c [-0.02c, +16.46c] | 0.0673 | 0.688 | -0.11c [-0.79c, +0.53c] |
| C3|72h|middle | 664 | +1.34c [-0.23c, +2.79c] | 0.0972 | 0.862 | +2.30c [-2.70c, +6.61c] |
| C2|24h|longshot|politics | 189 | -1.81c [-2.64c, +0.95c] | 0.142 | 0.904 | +1.33c [-0.99c, +7.17c] |
| C3|24h|favorite | 89 | +3.38c [-0.97c, +8.19c] | 0.155 | 0.904 | +0.05c [-2.30c, +9.61c] |
| C2|7d|longshot|sports | 72 | -3.81c [-4.65c, +2.14c] | 0.176 | 0.925 | -1.71c [-3.72c, +9.88c] |
| C2|7d|middle|politics | 74 | -6.34c [-16.85c, +6.02c] | 0.304 | 1.000 | +2.43c [-12.03c, +17.09c] |
| C2|7d|middle|sports | 176 | -3.89c [-10.92c, +3.64c] | 0.351 | 1.000 | -10.41c [-19.72c, +0.27c] |
| C3|24h|heavy_favorite | 212 | +0.84c [-0.42c, +2.88c] | 0.365 | 1.000 | +0.08c [-0.42c, +0.57c] |
| C3|72h|favorite | 96 | +1.99c [-2.29c, +6.72c] | 0.37 | 1.000 | -0.56c [-2.41c, +5.50c] |
| C2|24h|middle|sports | 149 | -3.55c [-11.13c, +4.61c] | 0.4 | 1.000 | -7.34c [-16.99c, +3.86c] |
| C2|72h|middle|weather | 40 | +5.28c [-9.76c, +22.92c] | 0.44 | 1.000 | +16.11c [-8.09c, +37.76c] |

### Calibration curves

Reliability curves by category and horizon are in `reports/v2_calibration_curves.html` (interactive).

### Liquidity and volatility regimes (activity proxy, not order-book liquidity)

Dataset A has prices only. The 'activity' axis is the fraction of hourly steps with a price change in the previous 72 hours, which is an ACTIVITY PROXY. Spread, depth and price impact are not observable here. Cuts are development medians within horizon and coarse price region.

| test | dev events | dev diff [95% CI] | dev p | val diff [95% CI] |
|---|---|---|---|---|
| C4|7d|favorite|interaction | 53 | +36.01c [+5.42c, +65.85c] | 0.0201 | -15.03c [-92.07c, +28.76c] |
| C4|24h|longshot|high_act_high_vol | 418 | -1.99c [-2.99c, +0.12c] | 0.0463 | +0.77c [-1.86c, +5.01c] |
| C4|72h|heavy_favorite|interaction | 152 | +8.97c [+1.60c, +19.67c] | 0.0543 | +0.56c [-0.63c, +1.56c] |
| C4|7d|heavy_favorite|interaction | 41 | -34.65c [-68.69c, -0.12c] | 0.0688 | n/a |
| C4|7d|longshot|high_act_high_vol | 169 | -3.16c [-5.00c, +0.91c] | 0.125 | -0.22c [-2.96c, +5.70c] |
| C4|7d|middle|high_act_high_vol | 168 | -6.81c [-14.51c, +1.59c] | 0.141 | -3.04c [-12.18c, +6.70c] |
| C4|72h|longshot|high_act_high_vol | 354 | -1.99c [-3.62c, +0.82c] | 0.142 | +0.54c [-2.13c, +5.45c] |
| C4|24h|middle|high_act_high_vol | 277 | -4.73c [-11.13c, +2.06c] | 0.162 | -7.31c [-15.59c, +1.97c] |
| C4|24h|longshot|low_act_low_vol | 414 | -0.58c [-0.86c, +0.71c] | 0.185 | -0.25c [-0.67c, +1.86c] |
| C4|72h|middle|low_act_high_vol | 98 | -7.46c [-17.59c, +3.87c] | 0.202 | -2.58c [-12.56c, +7.80c] |
| C4|7d|middle|high_act_low_vol | 70 | -7.97c [-19.72c, +5.54c] | 0.214 | -10.12c [-25.24c, +9.45c] |
| C4|24h|longshot|interaction | 736 | +1.68c [-0.84c, +4.60c] | 0.228 | -0.18c [-5.50c, +5.79c] |

## 2. Abnormal wallet activity (dataset B, taker side only)

Label: ESTIMATE. Coverage (FACT): 202,475 trades, 49,844 wallets, 252 markets, 231 event clusters; 100,345 trades have at least 5 earlier trades of the same wallet in the sample. Wallet history exists only inside this sample, so every 'relative to the wallet's own behaviour' feature is relative to a thin, partial history. Maker fills are invisible. No wallet wealth is inferred.

Frozen thresholds from development trades: {"size_z_p95": 1.833, "conc_event_p95": 1.0, "freq_ratio_p95": 27.879}. Assumptions: information lag 2000 ms and latency 2000 ms (ASSUMED), fill = first later trade (not an executable book). Spread and depth are not matched.

### Abnormal behaviour versus matched ordinary trades: gross edge to resolution

| feature group | split | flagged trades | events | flagged edge | matched control edge | flagged minus control [95% CI] | q | flagged net of fee x1 and 1c slippage (SENSITIVITY) |
|---|---|---|---|---|---|---|---|---|
| W1_size | development | 1978 | 30 | -11.40c | -2.94c | -8.46c [-28.77c, +9.47c] | 1.000 | -2.01c |
| W1_size | validation | 421 | 5 | +17.32c | +3.52c | +13.81c [-12.32c, +34.99c] | n/a | -1.07c |
| W2_size_new_exposure | development | 1426 | 28 | -13.77c | -5.06c | -8.71c [-30.51c, +13.42c] | 1.000 | -3.71c |
| W2_size_new_exposure | validation | 232 | 4 | +21.60c | -1.99c | +23.58c [-18.92c, +75.24c] | n/a | -3.23c |
| W3_size_reduction | development | 552 | 21 | -7.72c | +0.83c | -8.55c [-29.52c, +12.81c] | 1.000 | -0.54c |
| W3_size_reduction | validation | 189 | 3 | +14.92c | +11.54c | +3.38c [-11.43c, +19.67c] | n/a | +4.28c |
| W4_event_concentration | development | 20410 | 36 | -2.21c | +0.56c | -2.77c [-13.52c, +7.97c] | 1.000 | -2.32c |
| W4_event_concentration | validation | 3253 | 7 | +6.40c | -7.32c | +13.72c [-4.53c, +36.61c] | n/a | +3.96c |
| W5_direction_change | development | 7491 | 36 | +0.93c | -0.90c | +1.83c [-2.61c, +6.26c] | 1.000 | -2.73c |
| W5_direction_change | validation | 1598 | 8 | +5.99c | -4.02c | +10.01c [-0.52c, +27.72c] | n/a | +0.90c |
| W6_frequency_jump | development | 2010 | 8 | -14.25c | -1.28c | -12.97c [-46.47c, +2.89c] | n/a | -25.91c |
| W6_frequency_jump | validation | 1121 | 3 | -6.94c | +4.89c | -11.82c [-13.61c, +70.09c] | n/a | -23.68c |

### Temporary versus persistent price impact

Immediate impact is the trade's own mechanical move. P(h) is displacement still present after h. D(h) is movement after the trade's own impact (negative D means the impact reversed). Association only: market making, hedging, inventory rebalancing and manipulation cannot be separated from these data.

**W1_size** (flagged minus matched controls)

| outcome | dev events | development [95% CI] | validation [95% CI] |
|---|---|---|---|
| P_1m | 35 | +0.10c [-0.36c, +0.69c] | -0.34c [-0.75c, +0.81c] |
| P_15m | 35 | -0.08c [-1.45c, +1.48c] | -0.28c [-3.69c, +1.93c] |
| P_1h | 34 | -1.14c [-4.22c, +2.02c] | -0.35c [-9.38c, +4.46c] |
| P_24h | 23 | -2.84c [-13.32c, +5.82c] | -1.82c [-4.79c, +12.01c] |
| D_1m | 35 | -0.06c [-0.40c, +0.40c] | +0.23c [-0.13c, +0.68c] |
| D_15m | 35 | -0.25c [-1.54c, +1.15c] | +0.29c [-3.45c, +2.36c] |
| D_1h | 34 | -1.29c [-4.31c, +1.74c] | +0.22c [-9.42c, +5.15c] |
| D_24h | 23 | -2.89c [-13.03c, +5.41c] | -1.04c [-4.01c, +13.15c] |

**W2_size_new_exposure** (flagged minus matched controls)

| outcome | dev events | development [95% CI] | validation [95% CI] |
|---|---|---|---|
| P_1m | 31 | -0.15c [-0.74c, +0.55c] | -0.37c [-0.77c, +0.32c] |
| P_15m | 31 | -0.19c [-2.09c, +1.66c] | -1.09c [-5.86c, +2.40c] |
| P_1h | 31 | -0.18c [-4.23c, +3.95c] | -1.08c [-6.09c, +2.44c] |
| P_24h | 20 | -5.44c [-19.12c, +7.41c] | +0.20c [-3.19c, +12.01c] |
| D_1m | 31 | -0.14c [-0.47c, +0.30c] | +0.53c [+0.03c, +1.11c] |
| D_15m | 31 | -0.17c [-1.99c, +1.47c] | -0.19c [-5.26c, +3.53c] |
| D_1h | 31 | -0.26c [-4.22c, +3.66c] | -0.18c [-5.54c, +3.49c] |
| D_24h | 20 | -5.31c [-18.89c, +7.19c] | +1.10c [-2.19c, +13.15c] |

**W3_size_reduction** (flagged minus matched controls)

| outcome | dev events | development [95% CI] | validation [95% CI] |
|---|---|---|---|
| P_1m | 27 | +0.16c [-0.71c, +1.33c] | -0.11c [-3.17c, +2.83c] |
| P_15m | 27 | -0.80c [-3.86c, +2.16c] | +0.99c [+0.41c, +2.83c] |
| P_1h | 26 | -3.20c [-8.72c, +1.74c] | +2.23c [-18.83c, +24.84c] |
| P_24h | 12 | +6.15c [-0.13c, +12.47c] | n/a |
| D_1m | 27 | -0.25c [-1.04c, +0.75c] | -0.15c [-4.08c, +1.17c] |
| D_15m | 27 | -1.21c [-4.17c, +1.48c] | +0.95c [+0.80c, +1.44c] |
| D_1h | 26 | -3.60c [-9.17c, +1.18c] | +2.18c [-20.50c, +23.94c] |
| D_24h | 12 | +5.63c [-0.52c, +12.21c] | n/a |

### Wallet forecasting skill versus accounting profitability (descriptive, in-sample)

wallets_with_min_events: 412; min_events: 5; spearman_skill_vs_pnl: 0.571; spearman_p: 0.0; share_positive_skill: 0.602; share_positive_pnl: 0.612; share_positive_pnl_but_nonpositive_skill: 0.097; share_positive_skill_but_nonpositive_pnl: 0.087; median_pnl_usd: 3.306; top_decile_pnl_share_of_positive_total: 0.81; caveat: taker fills only; no maker fills, fees or transfers; in-sample descriptive statistic, not a forecast test

### Wallet feature x liquidity (turnover proxy) x volatility

12 executed interaction tests. Smallest development p-values:

| test | dev events | dev diff [95% CI] | dev p | dev q | val diff [95% CI] |
|---|---|---|---|---|---|
| R|W2_size_new_exposure|interaction|edge | 50 | +41.98c [-35.27c, +134.49c] | 0.334 | 1.000 | n/a |
| R|W1_size|interaction|edge | 54 | +26.86c [-41.39c, +95.08c] | 0.445 | 1.000 | +20.34c [-18.01c, +38.84c] |
| R|W1_size|high_act_high_vol|D_1h | 20 | -2.38c [-9.29c, +4.35c] | 0.484 | 1.000 | +3.22c [-15.43c, +19.08c] |
| R|W1_size|high_act_high_vol|P_1h | 20 | -2.12c [-9.14c, +4.68c] | 0.543 | 1.000 | +3.08c [-15.75c, +19.05c] |
| R|W1_size|high_act_high_vol|edge | 21 | -8.19c [-34.00c, +16.66c] | 0.55 | 1.000 | +2.00c [-18.36c, +34.69c] |
| R|W2_size_new_exposure|interaction|P_1h | 50 | -3.32c [-14.02c, +9.05c] | 0.572 | 1.000 | n/a |
| R|W2_size_new_exposure|high_act_high_vol|edge | 20 | -7.89c [-37.08c, +19.96c] | 0.61 | 1.000 | +8.52c [-22.20c, +49.28c] |
| R|W2_size_new_exposure|interaction|D_1h | 50 | -2.52c [-12.87c, +9.57c] | 0.66 | 1.000 | n/a |
| R|W2_size_new_exposure|high_act_high_vol|P_1h | 20 | +0.74c [-10.53c, +10.42c] | 0.886 | 1.000 | -3.17c [-24.41c, +27.04c] |
| R|W1_size|interaction|P_1h | 54 | -0.49c [-8.13c, +7.22c] | 0.901 | 1.000 | -13.88c [-26.82c, +7.47c] |

## 3. Mathematical consistency (THEORETICAL only)

every observation is THEORETICAL; none is executable; none is risk-free. Without synchronized quotes and depth no observation here is executable. Costs not modelled: available quantity, partial execution, timing gaps beyond price age, capital lock-up, counterparty and platform risk, settlement-rule differences between look-alike contracts.

FACT counts: {"exhaustive_72h": {"complete_neg_risk_events_with_prices": 519, "events_with_exactly_one_winner": 519, "median_abs_S_minus_1": 0.038000000000000034, "share_abs_S_minus_1_gt_0.05": 0.4393063583815029, "median_legs": 7.0}, "exhaustive_24h": {"complete_neg_risk_events_with_prices": 621, "events_with_exactly_one_winner": 621, "median_abs_S_minus_1": 0.03600000000000003, "share_abs_S_minus_1_gt_0.05": 0.43478260869565216, "median_legs": 7.0}, "nested_pairs_built": 204, "nested_72h": {"pairs_with_prices": 66, "share_inverted_p_early_gt_p_later": 0.045454545454545456, "share_nesting_fails_ex_post_y_early_1_y_later_0": 0.0}, "nested_24h": {"pairs_with_prices": 72, "share_inverted_p_early_gt_p_later": 0.041666666666666664, "share_nesting_fails_ex_post_y_early_1_y_later_0": 0.0}}

How to read the exhaustive-set rows: every complete set in the sample had exactly one winner, so the basket's gross P&L equals the absolute deviation |sum of prices - 1| BY IDENTITY. The tiny p-values at zero spread therefore test nothing about information; they restate that last-trade prices of the legs do not add to one. Whether any of it could be captured depends on quotes, depth and quantity for every leg at one moment, which dataset A cannot show. Watch how fast the net column falls as the assumed half-spread per leg grows.

| test | split | n | events | net basket P&L per basket [95% CI] | gross mean | class |
|---|---|---|---|---|---|---|
| K|exhaustive|72h|hs0.0 | development | 316 | 316 | +0.0888 [+0.0615, +0.1208] | +0.1109 | THEORETICAL: |
| K|exhaustive|72h|hs0.0 | validation | 203 | 203 | +0.1057 [+0.0767, +0.1437] | +0.1255 | THEORETICAL: |
| K|exhaustive|72h|hs0.005 | development | 316 | 316 | +0.0531 [+0.0262, +0.0843] | +0.1109 | THEORETICAL: |
| K|exhaustive|72h|hs0.005 | validation | 203 | 203 | +0.0688 [+0.0400, +0.1064] | +0.1255 | THEORETICAL: |
| K|exhaustive|72h|hs0.01 | development | 316 | 316 | +0.0175 [-0.0099, +0.0491] | +0.1109 | THEORETICAL: |
| K|exhaustive|72h|hs0.01 | validation | 203 | 203 | +0.0318 [+0.0033, +0.0694] | +0.1255 | THEORETICAL: |
| K|exhaustive|24h|hs0.0 | development | 381 | 381 | +0.0888 [+0.0678, +0.1154] | +0.1059 | THEORETICAL: |
| K|exhaustive|24h|hs0.0 | validation | 240 | 240 | +0.0703 [+0.0533, +0.0916] | +0.0846 | THEORETICAL: |
| K|exhaustive|24h|hs0.005 | development | 381 | 381 | +0.0517 [+0.0311, +0.0787] | +0.1059 | THEORETICAL: |
| K|exhaustive|24h|hs0.005 | validation | 240 | 240 | +0.0305 [+0.0138, +0.0518] | +0.0846 | THEORETICAL: |
| K|exhaustive|24h|hs0.01 | development | 381 | 381 | +0.0147 [-0.0056, +0.0419] | +0.1059 | THEORETICAL: |
| K|exhaustive|24h|hs0.01 | validation | 240 | 240 | -0.0093 [-0.0263, +0.0117] | +0.0846 | THEORETICAL: |

Not testable here: cross-venue equivalents (no second venue on the allowlist).

## 4. Simulated position management (identical entries under every policy)

Label: SENSITIVITY. No real quotes exist; costs are an assumed half-spread plus the documented fee formula. Positions per set: {"E1": {"development": 3048, "validation": 1826}, "E2": {"development": 1250, "validation": 164}}. Drawdown is sequential by close time (no concurrency model), a lower bound.

Reading note: the complement hedge and the sale have identical expected value in this model (symmetric fee, same post-trigger price); they differ in capital tied up (extra capital column) and in the cash flows, not in expected P&L.

**Entry set E1** (change in net expected value per share versus hold)

| policy | split | positions | events | EV change [95% CI] | turnover | exit failed | profit given up | extra capital/share | ES 5% (USD, policy vs hold) | max drawdown (USD, policy vs hold) |
|---|---|---|---|---|---|---|---|---|---|---|
| full_exit | development | 3048 | 1051 | -1.25c [-2.17c, -0.40c] | 0.23 | 0.01 | +21.59c | 0.000 | -10.01 vs -10.00 | 631.7 vs 429.1 |
| full_exit | validation | 1826 | 615 | -2.37c [-3.32c, -1.29c] | 0.27 | 0.00 | +21.95c | 0.000 | -9.95 vs -10.00 | 539.9 vs 183.0 |
| half_exit | development | 3048 | 1051 | -0.62c [-1.09c, -0.20c] | 0.23 | 0.01 | +10.80c | 0.000 | -10.00 vs -10.00 | 494.9 vs 429.1 |
| half_exit | validation | 1826 | 615 | -1.18c [-1.66c, -0.64c] | 0.27 | 0.00 | +10.97c | 0.000 | -9.97 vs -10.00 | 319.8 vs 183.0 |
| hedge_full | development | 3048 | 1051 | -1.25c [-2.17c, -0.40c] | 0.23 | 0.01 | +21.59c | 0.091 | -10.01 vs -10.00 | 631.7 vs 429.1 |
| hedge_full | validation | 1826 | 615 | -2.37c [-3.32c, -1.29c] | 0.27 | 0.00 | +21.95c | 0.109 | -9.95 vs -10.00 | 539.9 vs 183.0 |
| hedge_half | development | 3048 | 1051 | -0.62c [-1.09c, -0.20c] | 0.23 | 0.01 | +10.80c | 0.046 | -10.00 vs -10.00 | 494.9 vs 429.1 |
| hedge_half | validation | 1826 | 615 | -1.18c [-1.66c, -0.64c] | 0.27 | 0.00 | +10.97c | 0.054 | -9.97 vs -10.00 | 319.8 vs 183.0 |
| stop_loss | development | 3048 | 1051 | -1.01c [-1.69c, -0.38c] | 0.14 | 0.01 | +21.77c | 0.000 | -10.01 vs -10.00 | 558.6 vs 429.1 |
| stop_loss | validation | 1826 | 615 | -1.59c [-2.34c, -0.69c] | 0.19 | 0.00 | +21.97c | 0.000 | -10.01 vs -10.00 | 388.6 vs 183.0 |
| risk_cap | development | 3048 | 1051 | +0.08c [-0.28c, +0.43c] | 0.00 | 0.00 | +0.00c | 0.000 | -9.03 vs -10.00 | 371.2 vs 429.1 |
| risk_cap | validation | 1826 | 615 | +0.12c [-0.34c, +0.62c] | 0.00 | 0.00 | +0.00c | 0.000 | -9.19 vs -10.00 | 138.5 vs 183.0 |

**Entry set E2** (change in net expected value per share versus hold)

| policy | split | positions | events | EV change [95% CI] | turnover | exit failed | profit given up | extra capital/share | ES 5% (USD, policy vs hold) | max drawdown (USD, policy vs hold) |
|---|---|---|---|---|---|---|---|---|---|---|
| full_exit | development | 1250 | 52 | -1.55c [-5.70c, +3.15c] | 0.90 | 0.00 | +16.27c | 0.000 | -8.66 vs -10.00 | 1111.1 vs 699.0 |
| full_exit | validation | 164 | 24 | +1.51c [-4.39c, +7.59c] | 0.78 | 0.00 | +18.20c | 0.000 | -9.00 vs -10.00 | 94.3 vs 235.2 |
| half_exit | development | 1250 | 52 | -0.78c [-2.85c, +1.57c] | 0.90 | 0.00 | +8.14c | 0.000 | -9.33 vs -10.00 | 675.5 vs 699.0 |
| half_exit | validation | 164 | 24 | +0.75c [-2.19c, +3.79c] | 0.78 | 0.00 | +9.10c | 0.000 | -9.50 vs -10.00 | 162.3 vs 235.2 |
| hedge_full | development | 1250 | 52 | -1.55c [-5.70c, +3.15c] | 0.90 | 0.00 | +16.27c | 0.291 | -8.66 vs -10.00 | 1111.1 vs 699.0 |
| hedge_full | validation | 164 | 24 | +1.51c [-4.39c, +7.59c] | 0.78 | 0.00 | +18.20c | 0.358 | -9.00 vs -10.00 | 94.3 vs 235.2 |
| hedge_half | development | 1250 | 52 | -0.78c [-2.85c, +1.57c] | 0.90 | 0.00 | +8.14c | 0.145 | -9.33 vs -10.00 | 675.5 vs 699.0 |
| hedge_half | validation | 164 | 24 | +0.75c [-2.19c, +3.79c] | 0.78 | 0.00 | +9.10c | 0.179 | -9.50 vs -10.00 | 162.3 vs 235.2 |
| stop_loss | development | 1250 | 52 | +0.80c [-4.30c, +6.86c] | 0.27 | 0.00 | +18.41c | 0.000 | -10.04 vs -10.00 | 833.6 vs 699.0 |
| stop_loss | validation | 164 | 24 | -0.52c [-7.95c, +6.74c] | 0.47 | 0.00 | +17.69c | 0.000 | -10.01 vs -10.00 | 209.1 vs 235.2 |
| risk_cap | development | 1250 | 52 | +0.31c [-1.95c, +3.34c] | 0.00 | 0.00 | +0.00c | 0.000 | -10.00 vs -10.00 | 700.8 vs 699.0 |
| risk_cap | validation | 164 | 24 | -0.08c [-2.48c, +2.72c] | 0.00 | 0.00 | +0.00c | 0.000 | -10.00 vs -10.00 | 172.6 vs 235.2 |

Exit-cost stress (E1, development), change in EV per share when exits cost 1x, 2x, 4x the entry half-spread: {"exit_spread_x1.0": {"full_exit": "-1.25c", "stop_loss": "-1.01c", "hedge_full": "-1.25c"}, "exit_spread_x2.0": {"full_exit": "-1.49c", "stop_loss": "-1.15c", "hedge_full": "-1.49c"}, "exit_spread_x4.0": {"full_exit": "-1.96c", "stop_loss": "-1.44c", "hedge_full": "-1.96c"}}

## 5. Portfolio safeguards (controlled comparison on identical signals, SENSITIVITY)

**development** (3048 signals)

| safeguard | positions | P&L (USD) | max drawdown | worst day | P&L change vs none [95% CI] | drawdown change vs none [95% CI] | refused |
|---|---|---|---|---|---|---|---|
| none | 3014 | -215.1 | 433.0 | -97.8 | base | base | {"no_cash": 34} |
| event_limit | 1848 | -180.3 | 406.6 | -64.6 | +34.8 [-228.2, +452.3] | -26.4 [-291.8, +190.0] | {"event_limit": 1200} |
| category_limit | 2930 | -199.5 | 426.7 | -97.8 | +15.6 [-131.5, +297.7] | -6.3 [-176.4, +60.2] | {"category_limit": 86, "no_cash": 32} |
| correlated_limit | 3012 | -214.9 | 433.2 | -97.8 | +0.2 [-144.4, +333.6] | +0.2 [-227.9, +82.1] | {"correlated_limit": 4, "no_cash": 32} |
| quote_freshness | 2886 | -208.2 | 406.1 | -97.8 | +6.9 [-151.5, +208.7] | -26.9 [-158.0, +104.3] | {"stale_quote": 144, "no_cash": 18} |
| complete_features | 2840 | -78.6 | 370.4 | -97.8 | +136.5 [+14.8, +367.8] | -62.7 [-229.0, +8.7] | {"missing_features": 208} |
| thin_activity | 2668 | -84.7 | 343.2 | -87.8 | +130.4 [-23.6, +381.4] | -89.8 [-287.4, +10.7] | {"thin_activity": 380} |
| drawdown_halt | 139 | -83.8 | 116.6 | -46.4 | +131.3 [-262.3, +730.6] | -316.5 [-771.7, -160.3] | {"drawdown_halt": 2909} |
| all_safeguards | 121 | -28.7 | 62.7 | -31.5 | +186.3 [-193.2, +774.2] | -370.4 [-791.8, -214.5] | {"missing_features": 139, "event_limit": 60, "thin_activity": 170, "drawdown_halt": 2414, "stale_quote": 144} |

Stress (P&L / drawdown, no safeguards versus all): {"rare_adverse_outcome": {"none": -974.8, "all_safeguards": -57.9, "max_drawdown_none": 980.5, "max_drawdown_all": 76.3}, "correlated_loss_one_category": {"none": -1000.0, "all_safeguards": -113.7, "max_drawdown_none": 1022.9, "max_drawdown_all": 126.8}, "price_gap_everywhere": {"none": -996.5, "all_safeguards": -50.4, "max_drawdown_none": 1004.2, "max_drawdown_all": 61.1}}

**validation** (1826 signals)

| safeguard | positions | P&L (USD) | max drawdown | worst day | P&L change vs none [95% CI] | drawdown change vs none [95% CI] | refused |
|---|---|---|---|---|---|---|---|
| none | 1826 | -16.5 | 183.4 | -64.1 | base | base | {} |
| event_limit | 1096 | -16.1 | 156.2 | -44.8 | +0.4 [-202.0, +225.3] | -27.2 [-151.2, +64.5] | {"event_limit": 730} |
| category_limit | 1777 | -21.0 | 188.2 | -64.1 | -4.5 [-91.6, +143.2] | +4.7 [-94.1, +55.8] | {"category_limit": 49} |
| correlated_limit | 1824 | -6.4 | 183.4 | -64.1 | +10.1 [-178.0, +152.8] | +0.0 [-116.1, +76.0] | {"correlated_limit": 2} |
| quote_freshness | 1811 | +1.2 | 182.9 | -64.1 | +17.7 [-8.0, +53.1] | -0.5 [-31.1, +5.5] | {"stale_quote": 15} |
| complete_features | 1809 | -41.5 | 187.7 | -64.1 | -25.0 [-67.9, +21.6] | +4.3 [-24.1, +42.9] | {"missing_features": 17} |
| thin_activity | 1663 | +4.2 | 175.7 | -64.0 | +20.7 [-81.6, +138.0] | -7.7 [-98.8, +39.2] | {"thin_activity": 163} |
| drawdown_halt | 232 | -1.4 | 76.6 | -39.8 | +15.1 [-294.5, +325.8] | -106.8 [-407.7, -31.1] | {"drawdown_halt": 1594} |
| all_safeguards | 280 | -16.8 | 73.4 | -36.4 | -0.3 [-274.7, +366.2] | -110.1 [-418.7, -54.8] | {"thin_activity": 145, "event_limit": 170, "missing_features": 16, "drawdown_halt": 1200, "stale_quote": 15} |

Stress (P&L / drawdown, no safeguards versus all): {"rare_adverse_outcome": {"none": -643.6, "all_safeguards": -54.2, "max_drawdown_none": 650.3, "max_drawdown_all": 84.9}, "correlated_loss_one_category": {"none": -999.6, "all_safeguards": -181.2, "max_drawdown_none": 1009.8, "max_drawdown_all": 190.1}, "price_gap_everywhere": {"none": -949.9, "all_safeguards": -63.7, "max_drawdown_none": 953.3, "max_drawdown_all": 74.9}}

## 6. Combined models and ablation (dataset B)

Observations: {"development": 176, "validation": 86} (events {"development": 82, "validation": 39}). Validation scores (event-weighted): 

| model | Brier | log loss |
|---|---|---|
| baseline | 0.10227 | 0.31888 |
| calibration_only | 0.10875 | 0.34467 |
| wallet_only | 0.10967 | 0.34976 |
| micro_model | 0.10106 | 0.32649 |
| combined_no_wallet | 0.10106 | 0.32649 |
| combined_logistic | 0.10648 | 0.33929 |
| nonlinear_lgbm | 0.10243 | 0.33784 |

| comparison | events | Brier difference [95% CI] | log loss difference [95% CI] | q |
|---|---|---|---|---|
| F|calibration_only|vs|baseline | 39 | +0.00648 [-0.01102, +0.02234] | +0.02579 [-0.02178, +0.06565] | 1.000 |
| F|wallet_only|vs|baseline | 39 | +0.00740 [-0.00301, +0.01565] | +0.03088 [+0.00257, +0.05334] | 0.623 |
| F|micro_model|vs|baseline | 39 | -0.00121 [-0.01698, +0.01177] | +0.00761 [-0.03206, +0.04193] | 1.000 |
| F|combined_logistic|vs|baseline | 39 | +0.00421 [-0.00778, +0.01484] | +0.02041 [-0.00976, +0.04731] | 1.000 |
| F|nonlinear_lgbm|vs|baseline | 39 | +0.00016 [-0.02923, +0.02536] | +0.01896 [-0.05025, +0.07742] | 1.000 |
| F|combined_logistic|vs|combined_no_wallet | 39 | +0.00542 [-0.00267, +0.01556] | +0.01280 [-0.00769, +0.03856] | 0.870 |
| F|combined_no_wallet|vs|calibration_only | 39 | -0.00769 [-0.02149, +0.00534] | -0.01819 [-0.04835, +0.01060] | 0.925 |
| F|nonlinear_lgbm|vs|combined_logistic | 39 | -0.00405 [-0.03212, +0.02249] | -0.00145 [-0.06803, +0.06401] | 1.000 |

Negative differences mean the first model has lower loss. Rule fixed beforehand: keep added complexity only if the upper bound of the loss difference is below zero.

## 7. Verified official API capabilities and platform compatibility

See `docs/feasibility.md` (read from the official documentation on 2026-11-27, nothing authenticated was called). Summary: both platforms offer official programmatic trading interfaces with signed authentication; the United States is close-only on the international API; Polymarket US exposes no public wallet-level data, so the wallet engine cannot be replicated there; calibration findings from the international platform are not assumed to transfer (different participants, fees, price semantics and settlement). Only simulated execution exists in this project.

## 8. Resource consumption

| download entry | bytes | note |
|---|---|---|
| ingest polymarket_smoke (killed at listing page 2860) | 2113.0 MB | ESTIMATE from the progress log (2084.7 MB at page 2822, about 0.74 MB per page). Stopped b |
| manual API probes 2026-11-27 | 100.0 MB | ESTIMATE: response-shape probes, 4000-market listing sample, 60k-trade pagination test, wa |
| priceset ingest | 175.7 MB | requests=2871 retries=0 |
| priceset history (stopped by hand to add threads) | 2.0 MB | ESTIMATE: progress line showed 1.3 MB at 144 markets; the stop did not write its own entry |
| priceset ingest | 154.3 MB | requests=39084 retries=0 |
| walletset ingest | 164.1 MB | requests=440 |
| priceset complement check | 0.1 MB |  |

Total downloaded (all runs, including two estimates): 2.71 GB of 5.0 GB. Disk under data/: 0.12 GB of 5.0 GB.

- A research raw: 39 MB
- A protected raw (sealed period): 8 MB
- A processed: 17 MB
- B raw: 13 MB
- B processed: 48 MB

## 9. Data and execution limitations

- Dataset A has prices only: no spreads, depth or quotes. All net returns are SENSITIVITY simulations under assumed costs and the fee schedules differ between sources (fee multiplier grid 0, 1, 2).
- History prices are assumed trade-derived (undocumented); grids are filled at every interval, so a flat run does not prove that no trade occurred.
- The scheduled end E is the latest value in the listing; it may have been edited after the decision time. closedTime is used only to check that a market was still open.
- Listing is the first K events by ascending event id inside each (tag, day) slice: related to creation time, assumed unrelated to outcomes.
- Dataset B is taker-only: maker wallets and fills are missing. Wallet history exists only inside the sample, so relative-size features rest on thin history.
- Fills in dataset B studies are the first later trade (proxy), not book fills. Information lag and latency are assumed (2 s each).
- No sealed holdout exists for dataset B studies; a wallet candidate would require prospective data (dataset D) or new final-period downloads.
- Consistency screens are theoretical: no synchronized quotes, depth or quantities. Nothing is risk-free.
- Dataset C (order books) is not extended in V2; real-quote validation is outstanding for anything that ever survives.
- Dataset D (prospective observation) is not started: no frozen candidate exists.

## 10. All failed hypotheses

The complete list of every registered experiment, with its status and q values, is in `experiments/results/registry.jsonl` (campaign V2) and `experiments/results/v2_*.json`. Nothing was deleted. Summary by family:

| family | registered | executed | under-powered |
|---|---|---|---|
| C1_cells | 210 | 177 | 33 |
| C2_category | 108 | 39 | 69 |
| C3_drift | 12 | 12 | 0 |
| C4_regimes | 60 | 45 | 15 |
| C5_models | 28 | 0 | 28 |
| F_models | 8 | 8 | 0 |
| K_consistency | 14 | 6 | 8 |
| P_management | 36 | 36 | 0 |
| R_interaction | 30 | 12 | 18 |
| W_wallet | 78 | 63 | 15 |

