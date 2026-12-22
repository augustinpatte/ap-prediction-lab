# Economic sensitivity: HYPOTHETICAL, not verified fills

Trade-derived prices plus an assumed half-spread. No quote or depth existed. One position per market, the registered conservative acquisition rule, unchanged. Nothing here is a return anybody obtained.
Decisions run from mid-2025 to September 2026. Account figures cover that whole span and are not annualised.

## Drawn instants (any time from 1 h to 30 d): base scenario, per share (the registered measure)

| Model | positions | events | win rate | break-even | net per dollar | event-weighted, 95% | G6 |
|---|---|---|---|---|---|---|---|
| CT-A | 1465 | 908 | 81.0% | 80.6% | 0.5% | 1.1% [-1.8%, 4.0%] | fail |
| CT-B | 1441 | 888 | 80.6% | 80.1% | 0.6% | 0.6% [-2.4%, 3.3%] | fail |
| CT-C | 1399 | 755 | 81.0% | 80.2% | 1.0% | -0.2% [-3.4%, 2.7%] | fail |
| CT-D | 1481 | 822 | 81.9% | 79.8% | 2.6% | 3.0% [-0.3%, 6.2%] | fail |
| S0 | 1867 | 1153 | 83.2% | 83.5% | -0.3% | -0.6% [-3.1%, 2.1%] | fail |

### USD 1,000 account, reference, base scenario

| Model | positions | deployed USD | net USD | per dollar deployed, 95% | on initial capital | max drawdown | capital used | median days held | largest event / category share | net without top 1 / 5 events |
|---|---|---|---|---|---|---|---|---|---|---|
| CT-A | 1465 | 14,650 | +125 | 0.9% [-1.8%, 3.6%] | 12.5% | 26.7% | 30.1% | 3.8 | 0.3% / 24.7% | +98 / +13 |
| CT-B | 1441 | 14,410 | +135 | 0.9% [-1.8%, 3.7%] | 13.5% | 24.3% | 30.7% | 4.2 | 0.3% / 24.6% | +98 / -7 |
| CT-C | 1399 | 13,990 | +208 | 1.5% [-1.7%, 4.3%] | 20.8% | 24.7% | 34.6% | 4.6 | 0.3% / 26.1% | +172 / +67 |
| CT-D | 1481 | 14,806 | +584 | 3.9% [0.9%, 6.8%] | 58.4% | 25.8% | 31.7% | 4.5 | 0.3% / 25.0% | +548 / +429 |
| S0 | 1867 | 18,670 | -11 | -0.1% [-2.3%, 2.2%] | -1.1% | 23.2% | 35.4% | 2.8 | 0.2% / 26.7% | -65 / -166 |

### USD 1,000 account, TARGET50, base scenario

| Model | positions | deployed USD | net USD | per dollar deployed, 95% | on initial capital | max drawdown | capital used | median days held | largest event / category share | net without top 1 / 5 events |
|---|---|---|---|---|---|---|---|---|---|---|
| CT-A | 485 | 12,892 | -237 | -1.8% [-7.6%, 3.4%] | -23.7% | 65.3% | 38.6% | 3.6 | 0.5% / 25.3% | -305 / -453 |
| CT-B | 486 | 17,439 | +107 | 0.6% [-4.8%, 5.7%] | 10.7% | 49.2% | 38.1% | 3.9 | 0.4% / 23.6% | +40 / -162 |
| CT-C | 489 | 14,930 | -168 | -1.1% [-6.3%, 4.0%] | -16.8% | 45.3% | 45.1% | 4.4 | 0.4% / 23.5% | -217 / -349 |
| CT-D | 513 | 14,693 | +72 | 0.5% [-4.5%, 5.7%] | 7.2% | 57.5% | 45.0% | 4.5 | 0.7% / 23.5% | +11 / -176 |
| S0 | 703 | 23,851 | +94 | 0.4% [-3.6%, 4.3%] | 9.4% | 47.8% | 45.5% | 2.8 | 0.3% / 27.8% | +27 / -170 |

### Reference account, net per dollar deployed by scenario

| Scenario | CT-A | CT-B | CT-C | CT-D | S0 |
|---|---|---|---|---|---|
| base | 0.9% [-1.8%, 3.6%] (1465) | 0.9% [-1.8%, 3.7%] (1441) | 1.5% [-1.7%, 4.3%] (1399) | 3.9% [0.9%, 6.8%] (1481) | -0.1% [-2.3%, 2.2%] (1867) |
| delayed_1h | 1.2% [-1.7%, 4.2%] (1420) | 1.2% [-1.7%, 4.2%] (1395) | 2.1% [-1.1%, 5.3%] (1350) | 3.7% [0.7%, 6.8%] (1413) | 0.9% [-1.6%, 3.3%] (1767) |
| fees_x2 | -0.4% [-3.4%, 2.5%] (1093) | 0.3% [-2.9%, 3.6%] (1075) | 1.1% [-1.9%, 4.2%] (1201) | 3.3% [0.3%, 6.2%] (1301) | 0.1% [-2.5%, 2.7%] (1441) |
| spread_10c_vike_median | no position (0) | no position (0) | no position (0) | -12.1% [-76.1%, 51.9%] (5) | no position (0) |
| spread_2c | -2.7% [-7.4%, 2.0%] (488) | 0.1% [-5.3%, 5.5%] (464) | 1.1% [-3.1%, 5.3%] (683) | 4.7% [0.7%, 8.7%] (840) | 1.1% [-3.3%, 5.5%] (548) |
| spread_5c | -5.5% [-24.3%, 11.5%] (39) | -4.9% [-21.9%, 10.9%] (42) | -0.5% [-11.3%, 8.8%] (125) | 3.6% [-5.0%, 11.9%] (164) | -2.5% [-33.4%, 20.9%] (16) |
| spread_v3_bands | -2.1% [-5.0%, 0.7%] (446) | -2.0% [-5.0%, 0.8%] (430) | -2.6% [-5.1%, -0.2%] (557) | -0.7% [-3.1%, 1.4%] (598) | -0.3% [-2.5%, 1.7%] (635) |
| thin_20_shares | 0.9% [-1.8%, 3.6%] (1465) | 1.1% [-1.6%, 3.9%] (1441) | 1.7% [-1.5%, 4.4%] (1399) | 4.0% [0.9%, 6.8%] (1481) | -0.1% [-2.2%, 2.1%] (1867) |

## Exact horizons: base scenario, per share (the registered measure)

| Model | positions | events | win rate | break-even | net per dollar | event-weighted, 95% | G6 |
|---|---|---|---|---|---|---|---|
| C1-WF | 223 | 99 | 86.5% | 81.6% | 6.0% | 4.7% [-2.7%, 12.0%] | fail |
| CT-A | 1216 | 777 | 81.2% | 79.8% | 1.7% | 1.7% [-1.4%, 5.0%] | fail |
| CT-B | 1207 | 764 | 80.9% | 79.4% | 1.9% | 0.9% [-2.5%, 4.2%] | fail |
| CT-C | 1236 | 677 | 81.3% | 79.3% | 2.5% | 1.8% [-1.6%, 5.2%] | fail |
| CT-D | 1308 | 721 | 81.9% | 79.2% | 3.4% | 2.1% [-1.2%, 5.5%] | fail |
| EM1-WF | 1570 | 940 | 83.9% | 81.6% | 2.9% | 2.2% [-0.4%, 4.8%] | fail |
| EM2-MF-0 | 1883 | 1122 | 83.5% | 81.7% | 2.3% | 1.9% [-0.4%, 4.4%] | fail |
| S0 | 1490 | 958 | 84.0% | 82.7% | 1.6% | 0.3% [-2.3%, 3.0%] | fail |

### USD 1,000 account, reference, base scenario

| Model | positions | deployed USD | net USD | per dollar deployed, 95% | on initial capital | max drawdown | capital used | median days held | largest event / category share | net without top 1 / 5 events |
|---|---|---|---|---|---|---|---|---|---|---|
| C1-WF | 223 | 2,230 | +195 | 8.8% [2.0%, 15.7%] | 19.5% | 4.2% | 4.5% | 7.5 | 1.8% / 100.0% | +167 / +87 |
| CT-A | 1216 | 12,140 | +279 | 2.3% [-0.5%, 5.3%] | 27.9% | 13.1% | 23.0% | 3.1 | 0.3% / 27.0% | +229 / +148 |
| CT-B | 1207 | 12,059 | +231 | 1.9% [-1.2%, 5.0%] | 23.1% | 12.7% | 24.1% | 3.3 | 0.3% / 27.8% | +181 / +95 |
| CT-C | 1236 | 12,349 | +368 | 3.0% [-0.4%, 6.1%] | 36.8% | 14.6% | 27.5% | 4.3 | 0.3% / 26.2% | +318 / +208 |
| CT-D | 1308 | 13,069 | +567 | 4.3% [1.2%, 7.4%] | 56.7% | 16.4% | 26.8% | 3.8 | 0.3% / 25.0% | +532 / +421 |
| EM1-WF | 1570 | 15,687 | +499 | 3.2% [0.7%, 5.8%] | 49.9% | 12.2% | 39.1% | 3.6 | 0.3% / 28.7% | +469 / +365 |
| EM2-MF-0 | 1883 | 18,811 | +537 | 2.9% [0.5%, 5.2%] | 53.7% | 16.8% | 42.1% | 3.1 | 0.2% / 25.4% | +487 / +376 |
| S0 | 1490 | 14,900 | +221 | 1.5% [-0.9%, 3.8%] | 22.1% | 13.1% | 25.8% | 3.1 | 0.3% / 24.9% | +195 / +125 |

### USD 1,000 account, TARGET50, base scenario

| Model | positions | deployed USD | net USD | per dollar deployed, 95% | on initial capital | max drawdown | capital used | median days held | largest event / category share | net without top 1 / 5 events |
|---|---|---|---|---|---|---|---|---|---|---|
| C1-WF | 102 | 5,101 | +213 | 4.2% [-5.7%, 13.7%] | 21.3% | 14.2% | 11.4% | 7.5 | 1.3% / 100.0% | +158 / -36 |
| CT-A | 448 | 19,740 | +525 | 2.7% [-2.9%, 7.8%] | 52.5% | 47.6% | 37.4% | 3.1 | 0.5% / 26.1% | +441 / +257 |
| CT-B | 480 | 25,777 | +1,134 | 4.4% [-0.2%, 8.8%] | 113.4% | 31.9% | 36.3% | 3.1 | 0.5% / 25.7% | +1,050 / +827 |
| CT-C | 467 | 20,172 | +619 | 3.1% [-1.8%, 7.9%] | 61.9% | 32.4% | 43.4% | 3.7 | 0.5% / 23.8% | +549 / +351 |
| CT-D | 489 | 21,436 | +1,146 | 5.3% [0.4%, 10.2%] | 114.6% | 28.8% | 42.6% | 3.6 | 0.7% / 23.3% | +1,086 / +878 |
| EM1-WF | 497 | 19,301 | +731 | 3.8% [-0.6%, 8.1%] | 73.1% | 30.7% | 46.7% | 2.6 | 0.5% / 25.4% | +666 / +455 |
| EM2-MF-0 | 592 | 28,509 | +1,332 | 4.7% [0.9%, 8.2%] | 133.2% | 23.6% | 47.3% | 3.1 | 0.5% / 22.7% | +1,265 / +1,030 |
| S0 | 548 | 20,927 | +78 | 0.4% [-3.9%, 4.8%] | 7.8% | 38.1% | 42.8% | 3.2 | 0.3% / 26.3% | +6 / -190 |

### Reference account, net per dollar deployed by scenario

| Scenario | C1-WF | CT-A | CT-B | CT-C | CT-D | EM1-WF | EM2-MF-0 | S0 |
|---|---|---|---|---|---|---|---|---|
| base | 8.8% [2.0%, 15.7%] (223) | 2.3% [-0.5%, 5.3%] (1216) | 1.9% [-1.2%, 5.0%] (1207) | 3.0% [-0.4%, 6.1%] (1236) | 4.3% [1.2%, 7.4%] (1308) | 3.2% [0.7%, 5.8%] (1570) | 2.9% [0.5%, 5.2%] (1883) | 1.5% [-0.9%, 3.8%] (1490) |
| delayed_1h | 9.1% [2.2%, 15.9%] (217) | 2.6% [-0.6%, 5.7%] (1153) | 1.8% [-1.5%, 4.9%] (1137) | 2.8% [-0.7%, 6.1%] (1169) | 4.0% [0.7%, 7.1%] (1219) | 3.1% [0.1%, 5.8%] (1421) | 2.9% [0.4%, 5.4%] (1698) | 1.8% [-0.6%, 4.2%] (1436) |
| fees_x2 | 8.5% [1.7%, 15.5%] (221) | 0.8% [-2.5%, 4.0%] (932) | -0.1% [-3.8%, 3.4%] (912) | 2.5% [-0.8%, 5.7%] (1069) | 4.1% [0.9%, 7.2%] (1165) | 3.3% [0.8%, 5.9%] (1343) | 1.8% [-0.7%, 4.2%] (1559) | 1.6% [-0.9%, 4.3%] (1127) |
| spread_10c_vike_median | 28.2% [no interval] (1) | no position (0) | no position (0) | no position (0) | -54.5% [-100.0%, 36.5%] (3) | -21.8% [-61.2%, 18.7%] (21) | no position (0) | no position (0) |
| spread_2c | 8.8% [1.1%, 16.6%] (184) | -2.3% [-7.7%, 3.0%] (372) | -0.3% [-6.1%, 5.7%] (372) | 3.1% [-1.3%, 7.5%] (599) | 5.4% [1.0%, 9.5%] (715) | 3.3% [-1.9%, 8.3%] (560) | 1.8% [-1.7%, 5.2%] (829) | 2.2% [-2.7%, 7.0%] (444) |
| spread_5c | 7.6% [-4.5%, 19.7%] (86) | -6.9% [-31.7%, 15.1%] (31) | -4.9% [-25.8%, 15.1%] (40) | -6.2% [-18.7%, 5.0%] (111) | -0.8% [-11.3%, 9.0%] (141) | -14.1% [-29.3%, 0.1%] (93) | -0.2% [-11.5%, 10.2%] (110) | -10.4% [-49.7%, 18.9%] (13) |
| spread_v3_bands | -1.2% [-6.1%, 3.3%] (146) | -3.9% [-7.5%, -0.3%] (313) | -3.3% [-7.2%, 0.3%] (309) | -2.9% [-5.8%, -0.3%] (484) | -1.9% [-4.7%, 0.5%] (515) | -2.3% [-5.0%, 0.1%] (536) | -2.4% [-4.5%, -0.4%] (730) | -2.1% [-5.3%, 0.7%] (427) |
| thin_20_shares | 8.8% [2.1%, 15.7%] (223) | 2.2% [-0.7%, 5.0%] (1216) | 2.1% [-0.9%, 5.0%] (1207) | 3.1% [-0.0%, 6.1%] (1236) | 4.6% [1.5%, 7.7%] (1308) | 3.4% [1.0%, 5.9%] (1570) | 2.9% [0.7%, 5.2%] (1883) | 1.7% [-0.5%, 4.0%] (1490) |

## How to read this

* The result depends on the assumed spread. Under 1 or 2 cents some accounts show a positive figure whose interval excludes zero; with the spreads measured earlier by price band they turn negative; at the 10-cent median seen in the small Vike pilot there is almost nothing to buy.
* The account intervals weight each dollar; the registered measure weights each event per share. They disagree, and only the registered one decides.
* Dozens of account lines were computed and none is corrected for multiple testing.
* CT-D shows the largest figures without predicting better than the market. A likely explanation, not tested: its trend features trade on trade-price noise that no real quote would offer.
* TARGET50 results swing widely with the order of a few large positions.
* The liquidity limit (100 shares, or 20) is an assumption.
