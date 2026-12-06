# Category selection and sampling plan

Selection by category and by metadata only. No outcome, no return and no result of experiment 2 is used to choose categories.

## Domain to provider-tag mapping (assumption)
| Domain | Priority | Target share of distinct eligible events | Provider tags |
|---|---|---:|---|
| politics | Tier 1 | 30% | politics, elections |
| geopolitics | Tier 1 | 25% | geopolitics, world |
| tech_ai | Tier 2 | 20% | tech, ai, science |
| economy | Tier 2 | 15% | economy |
| finance | Tier 3 | 5% | finance, earnings, business |
| culture_media | Tier 3 | 5% | pop-culture |

Tags such as `world`, `science`, `earnings` and `business` are tiny (a few MB over the whole period) or sparse and are included only to let a domain reach its quota; they are reported separately in any result.

## Exclusions, applied by rule
Sports, esports, weather, crypto up/down families (provider families, not the category), five and fifteen minute and intraday price contracts, markets with end date inside the sealed window, markets already studied or in an experiment 1 slug family, markets without two tokens, and markets whose resolution cannot be verified on chain. "Ambiguous resolution" and "relies on confidential information" cannot be judged mechanically from the metadata available; the plan applies a **slug and question keyword screen registered in advance** and reports every exclusion count. This is a weak filter and is stated as such.

## Anti-concentration
* Cap per slug family: at most 5 percent of a domain's decision instants and at most 1 per horizon per market.
* Cap per country, company or election family (keyword group fixed in advance): 10 percent of a domain.
* Event groups are slug families until Gamma event ids are available; true events are fewer, so effective sample size is overstated.

## Shortages are reported, not filled
If a domain cannot reach its share, the shortfall is reported and sports, weather or crypto never substitute. From the one recorded day, tech and AI (124 conditions, 2 usable decisions) and economy (all 26 usable decisions at 7 days) are the thinnest; end dates are known for only 509 politics and technology conditions, so the density used in the forecast rests on those.

## Horizons
30 days, 14 days, 7 days, 72 hours and 24 hours are primary; 6 hours and 1 hour secondary. A decision instant is scheduled from the end date known at decision time. The end dates in the archive are retrieved after the event (limitation); the plan checks stability of end dates where two retrievals exist and does not use the actual resolution time.

## Probability regions (descriptive only)
0-10, 10-25, 25-45, 45-55, 55-75, 75-90, 90-95, 95-98, 98-100 percent, reported for both outcomes of every market. They never change an acquisition rule.
