# Predictive results

**Developmental. No independent test data exists.** Difference = model minus market; negative is better. Intervals are 95%.

## Primary comparisons (drawn instants)

| Model | log loss difference, by event | by end week | by family | Holm p | Brier difference |
|---|---|---|---|---|---|
| CT-A | +0.00044 [-0.00116, +0.00225] | +0.00044 [-0.00175, +0.00365] | +0.00044 [-0.00138, +0.00233] | 1.00 | -0.00005 |
| CT-B | +0.00050 [-0.00111, +0.00234] | +0.00050 [-0.00167, +0.00372] | +0.00050 [-0.00134, +0.00238] | 1.00 | -0.00002 |
| CT-C | +0.00079 [-0.00103, +0.00276] | +0.00079 [-0.00158, +0.00413] | +0.00079 [-0.00135, +0.00292] | 1.00 | -0.00001 |
| CT-D | +0.00058 [-0.00128, +0.00261] | +0.00058 [-0.00189, +0.00404] | +0.00058 [-0.00179, +0.00283] | 1.00 | -0.00017 |
| S0 | -0.00012 [-0.00129, +0.00121] | -0.00012 [-0.00162, +0.00182] | -0.00012 [-0.00163, +0.00125] | not tested | -0.00009 |
| CT-E | +0.00073 [-0.00096, +0.00254] | +0.00073 [-0.00126, +0.00291] | +0.00073 [-0.00137, +0.00263] | not tested | +0.00018 |

Market log loss: 0.2123.

## Gates

| Model | G1 better, Holm | G2 all periods | G3 week and family | G4 monotone | G5 sensitivities | all |
|---|---|---|---|---|---|---|
| CT-A | fail | fail | fail | pass | fail | fail |
| CT-B | fail | fail | fail | pass | fail | fail |
| CT-C | fail | fail | fail | pass | fail | fail |
| CT-D | fail | fail | fail | pass | fail | fail |

## Calibration (intercept 0 and slope 1 are perfect)

| Model | intercept | slope |
|---|---|---|
| market | -0.107 (se 0.056) | 1.102 (se 0.035) |
| CT-A | -0.118 (se 0.056) | 0.991 (se 0.032) |
| CT-B | -0.118 (se 0.056) | 0.990 (se 0.032) |
| CT-C | -0.104 (se 0.056) | 0.994 (se 0.032) |
| CT-D | -0.104 (se 0.057) | 0.995 (se 0.033) |
| CT-E | -0.075 (se 0.057) | 1.019 (se 0.031) |
| S0 | -0.110 (se 0.056) | 1.006 (se 0.032) |

The market is slightly under-confident (slope above 1). The models correct the slope; this does not lower the loss.

## Against simple horizon-specific calibration (S0)

| Model | difference against S0, by event |
|---|---|
| CT-A | +0.00056 [+0.00001, +0.00120] |
| CT-B | +0.00063 [+0.00008, +0.00127] |
| CT-C | +0.00091 [-0.00002, +0.00186] |
| CT-D | +0.00070 [-0.00030, +0.00173] |
| CT-E | +0.00086 [-0.00062, +0.00224] |

## By period and horizon (log loss difference against the market)

| Slice | CT-A | CT-B | CT-C | CT-D | S0 | CT-E |
|---|---|---|---|---|---|---|
| P1 | +0.00365 | +0.00370 | +0.00391 | +0.00397 | +0.00174 | +0.00423 |
| P2 | -0.00059 | -0.00058 | -0.00017 | -0.00050 | -0.00065 | +0.00022 |
| P3 | -0.00145 | -0.00125 | -0.00118 | -0.00155 | -0.00134 | -0.00243 |
| 1-3h | +0.00045 | +0.00031 | +0.00017 | -0.00010 | -0.00040 | -0.00017 |
| 243-720h | +0.00009 | +0.00068 | +0.00212 | +0.00125 | +0.00010 | -0.00090 |
| 27-81h | +0.00024 | +0.00040 | +0.00106 | +0.00062 | -0.00001 | +0.00083 |
| 3-9h | +0.00063 | +0.00067 | +0.00053 | +0.00023 | -0.00024 | +0.00091 |
| 81-243h | +0.00084 | +0.00089 | +0.00203 | +0.00204 | +0.00026 | +0.00144 |
| 9-27h | +0.00017 | +0.00025 | -0.00003 | +0.00010 | -0.00024 | +0.00117 |

## By category

| Category | events | CT-A | CT-B | CT-C | CT-D | S0 | CT-E |
|---|---|---|---|---|---|---|---|
| crypto | 762 | +0.00157 | +0.00164 | +0.00249 | +0.00295 | +0.00100 | +0.00155 |
| economy | 141 | -0.00416 | -0.00413 | -0.00654 | -0.00741 | -0.00430 | +0.00057 |
| finance | 203 | +0.00200 | +0.00178 | +0.00634 | +0.00546 | +0.00153 | +0.00581 |
| geopolitics | 44 | +0.00000 | +0.00000 | +0.00000 | +0.00000 | +0.00000 | +0.00000 |
| politics | 539 | +0.00064 | +0.00078 | +0.00086 | +0.00055 | -0.00026 | +0.00238 |
| pop-culture | 164 | -0.00339 | -0.00316 | -0.00749 | -0.00847 | -0.00296 | -0.01249 |
| tech | 126 | -0.00131 | -0.00101 | -0.00130 | -0.00191 | -0.00237 | -0.00573 |
| weather | 342 | +0.00145 | +0.00142 | +0.00192 | +0.00153 | +0.00081 | +0.00211 |

Smallest Benjamini-Hochberg q across categories and candidates: 0.20. No category stands out. Geopolitics has no supported cell, so every model returns the market there.

## Restrictions

| Restriction | CT-A | CT-B | CT-C | CT-D | S0 | CT-E |
|---|---|---|---|---|---|---|
| equal_weight_per_event | +0.00039 | +0.00050 | +0.00069 | +0.00041 | -0.00003 | +0.00084 |
| one_instant_per_market | +0.00139 | +0.00158 | +0.00123 | +0.00101 | +0.00101 | +0.00177 |
| price_0.02_to_0.98 | +0.00041 | +0.00049 | +0.00132 | +0.00129 | -0.00029 | +0.00195 |
| supported_cells_only | +0.00045 | +0.00052 | +0.00081 | +0.00060 | -0.00013 | +0.00075 |

## Comparison with the existing models (the seven exact horizons)

29,313 rows, 2,327 events. Each line is paired on the rows that model covers.

| Model | rows | log loss difference against market | note |
|---|---|---|---|
| C1-FROZEN | 764 | -0.01170 [-0.02100, -0.00151] | LEAKY: trained on later outcomes |
| C1-WF | 672 | -0.00672 [-0.02023, +0.00717] |  |
| CT-A | 29,313 | +0.00038 [-0.00113, +0.00198] |  |
| CT-B | 29,313 | +0.00048 [-0.00104, +0.00211] |  |
| CT-C | 29,313 | +0.00073 [-0.00100, +0.00260] |  |
| CT-D | 29,313 | +0.00038 [-0.00138, +0.00232] |  |
| CT-E | 29,313 | +0.00054 [-0.00128, +0.00244] |  |
| EM1-FROZEN | 14,529 | -0.00142 [-0.00420, +0.00157] | LEAKY: trained on later outcomes |
| EM1-WF | 14,515 | +0.00250 [-0.00078, +0.00627] |  |
| EM2-MF-0 | 29,313 | +0.00074 [-0.00119, +0.00276] |  |
| EM2-MF-AX | 29,313 | +0.00026 [-0.00175, +0.00243] |  |
| S0 | 29,313 | -0.00005 [-0.00128, +0.00129] |  |

Candidates against walk-forward refits of the existing models, on common rows:

| Comparison | rows | difference, by event |
|---|---|---|
| CT-A minus C1-WF | 672 | +0.00369 [-0.00876, +0.01506] |
| CT-A minus EM1-WF | 14,515 | -0.00165 [-0.00342, -0.00008] |
| CT-A minus EM2-MF-0 | 29,313 | -0.00036 [-0.00122, +0.00051] |
| CT-A minus EM2-MF-AX | 29,313 | +0.00012 [-0.00086, +0.00112] |
| CT-B minus C1-WF | 672 | +0.00377 [-0.00867, +0.01520] |
| CT-B minus EM1-WF | 14,515 | -0.00147 [-0.00318, +0.00005] |
| CT-B minus EM2-MF-0 | 29,313 | -0.00026 [-0.00112, +0.00060] |
| CT-B minus EM2-MF-AX | 29,313 | +0.00022 [-0.00076, +0.00120] |
| CT-C minus C1-WF | 672 | -0.00028 [-0.00826, +0.00688] |
| CT-C minus EM1-WF | 14,515 | -0.00077 [-0.00267, +0.00108] |
| CT-C minus EM2-MF-0 | 29,313 | -0.00001 [-0.00058, +0.00052] |
| CT-C minus EM2-MF-AX | 29,313 | +0.00047 [-0.00022, +0.00118] |
| CT-D minus C1-WF | 672 | -0.00077 [-0.00855, +0.00639] |
| CT-D minus EM1-WF | 14,515 | -0.00104 [-0.00295, +0.00087] |
| CT-D minus EM2-MF-0 | 29,313 | -0.00036 [-0.00095, +0.00020] |
| CT-D minus EM2-MF-AX | 29,313 | +0.00012 [-0.00049, +0.00072] |
| CT-E minus C1-WF | 672 | +0.00088 [-0.00808, +0.00970] |
| CT-E minus EM1-WF | 14,515 | -0.00037 [-0.00339, +0.00252] |
| CT-E minus EM2-MF-0 | 29,313 | -0.00020 [-0.00174, +0.00124] |
| CT-E minus EM2-MF-AX | 29,313 | +0.00028 [-0.00135, +0.00175] |

## After-the-fact diagnostic (changes no verdict)

The sensitivity runs came out slightly better than the market while the main run came out slightly worse. They skip the first weeks. The first block (2025-08-19, 702 instants, little history) scored +0.06523 for CT-A.

| Model | without the first block, by event |
|---|---|
| CT-A | -0.00069 [-0.00180, +0.00054] |
| CT-B | -0.00063 [-0.00175, +0.00059] |
| CT-C | -0.00034 [-0.00170, +0.00116] |
| CT-D | -0.00056 [-0.00201, +0.00106] |
| S0 | -0.00074 [-0.00171, +0.00032] |

Even so, every interval includes zero.

| Variant | Model | main run on the same blocks | variant |
|---|---|---|---|
| embargo_7d | CT-A | -0.00069 | -0.00051 |
| embargo_7d | CT-B | -0.00063 | -0.00046 |
| embargo_7d | CT-C | -0.00034 | -0.00025 |
| embargo_7d | CT-D | -0.00056 | -0.00056 |
| family_excluded | CT-A | -0.00065 | -0.00052 |
| family_excluded | CT-B | -0.00060 | -0.00044 |
| family_excluded | CT-C | -0.00036 | -0.00019 |
| family_excluded | CT-D | -0.00062 | -0.00047 |
| lagged_price | CT-A | +0.00044 | +0.00045 |
| lagged_price | CT-B | +0.00050 | +0.00049 |
| lagged_price | CT-C | +0.00079 | +0.00072 |
| lagged_price | CT-D | +0.00058 | +0.00053 |

## What this study could have seen

With this many events, a real improvement of about 0.0027 in log loss (1.3% of the market's) had an 80% chance of being detected. Smaller effects cannot be ruled out. Detecting 0.0010 would need about 17,300 events.
