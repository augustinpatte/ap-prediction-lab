# Vike access: what changed on 7 December 2026

Summary of the provider's reply to the owner. The message itself is private and is not stored here. Machine-readable version:
`config/vike_access_policy.yaml`. Data © Vike (vike.io).

| Topic | Confirmed |
|---|---|
| History on `/events` and `/orderbook` | full recorded history from 25 July 2026, no 30-day limit |
| One events request | up to 100 tokens, 24 hours, 50,000 rows a page |
| Automation | a small daily script is permitted |
| Quota | 400 requests a UTC day, 100 a minute; every page counts; shared by accounts on one IP |
| Parquet | two dates a month, each over 14 days old |
| Recorded markets | up to 6,000 by 24h volume, large lifetime volume, crypto up/down, new listings |
| Coverage estimate | 98-99% of traded dollars, about 96% of fills. Not coverage of all listed markets |
| Market metadata | question, rules text, outcomes in token order, category, tags, event id, slug and title |

What it does **not** change:

* the direct Polymarket collection gate stays closed;
* no background daemon: the daily replay is started by hand;
* licence: personal, non-commercial. Only aggregates are committed;
* the sealed holdout (observations of 1 October to 15 November, and protected events) stays sealed.

The public documentation adds one fact that matters a lot here: before 5 November 2026 only about 2,140 markets were recorded
(75-82% of dollars traded), about 7,400 (98.6%) afterwards. The long history is therefore thin before November, and almost
empty for daily temperature contracts.

## Parquet allowance

Not used. The response headers report the daily request quota only, and the usage route (read once during the pilot, then removed
from the allowlist) reports no Parquet counter. The 16 November date was already downloaded on 1 and 6 December, so at most one
December date remains, and that is not verified. A 17 November request was refused on 6 December. Nothing in this campaign needed
a file: the REST windows cover the sample.
