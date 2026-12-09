# Final listing correction (amendment REPLAY-1-A17)

Written 2026-12-09, before preflight, before any replay instant and before any reserved quote or outcome was read.

## What was wrong

The daily snapshot read one page of 100 listing rows per culture word. In the technical check (67 requests, markets route only, 2026-12-09) 8 of 20 words filled the page, and 7 of them (album, box office, golden globe, grammy, nominated, song, tweets) ended the page long before the 24-hour end date: markets that qualify were never seen.

The provider documents offset pagination, but the check showed that the first page does not follow the documented tie-break among equal end dates, so a plain offset loop sees a market twice and misses another. A group of equal end dates is therefore accepted only when one page shows it between a later and an earlier end date (or at the top, or in the short page that ends the list). Order by end date held on every page: True.

Live check of the reader itself (`listing_reader_live_check.json`): 5 of 5 groups cut by the first page's edge were read whole and confirmed by an independent page or by the count of end-date positions; the largest was 129 rows of one end date (the first page alone showed 90). Complete: 5 of 5.

## What changed

* `listing.py`: bounded gallop and bisect to the zone, forward reading with one-row overlap, faults recorded, a request budget (60 listing requests for the culture words and 12 per word; 30 and 3 for weather), no page read twice. A group of 99 rows or more is read by the documented condition-id order and accepted only if the ids come out strictly ascending.
* Weather: the same reader, zone of the target date. Not a confirmed loss today (the date sat inside the first page), but the old read could not have told.
* Weather events without a parent event id are rejected; no alternative is registered.
* The binding now covers every selection, dataset, model, evaluation and settlement module and its runtime dependencies, and the policy constants of this amendment (77 bound files). Previous fingerprint retained: `4a743360d222659b2718d91d4ba150bb6e9e6e64f729306c96acd0d9d08380e7`.
* The 10 GB active-storage ceiling is checked by every request; nothing is deleted.
* Fee stress at 5% (five times the assumed 1%) on the same acquisitions, descriptive only.
* The replay daily request cap goes from 200 to 300 because listing pages are counted.

## Unchanged

Model coefficients, primary hypotheses, acquisition thresholds, portfolio allocation, the 14 paper accounts, the campaign dates and the evaluation requirements. The four-per-event limit, the identity exclusions and the hash orders.

## Verified offline

* 1155 tests pass, 0 fail, 5 skipped.
* New tests: 80 for the reader against a provider that reproduces the observed quirk, 48 for discovery in the snapshot, parent identity, storage, fee stress, binding and the historical hash.
* The frozen VIKE-EXP-1 decision table (hash 4d602b16...529bc) and its four signal hashes reproduce offline with the network blocked.

## Not done

* Preflight: not run yet. No replay. No reserved quote or outcome requested.
* The new reader has run against the real provider only in the technical check, not yet as part of a daily snapshot.
