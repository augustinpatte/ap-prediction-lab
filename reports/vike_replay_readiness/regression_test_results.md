# Regression test results

Command: `.venv/bin/python -m pytest -q`. Run 2026-12-09T11:31:43.644053-06:00.

**1155 passed, 0 failed, 0 errors, 5 skipped** of 1160.

Offline: no test reaches the network. The actual-chain test is separate (`actual_chain_verification_results.json`).

## tests/test_rpc_client.py (14 cases)

* endpoint rules https only no credentials in url and token is redacted
* env file fallback never interprets shell
* event signatures match the topics seen in live receipts on 2026 11 27
* http client allowlist still blocks rpc and write endpoints
* httpx info log does not expose endpoint credential
* keccak matches known vectors and the documented event signature shape
* missing env variable is a clear not configured error
* only four read methods exist and everything else is refused before any io
* order filled decoder rejects an unexpected layout
* provider and transport errors do not expose endpoint credential
* refusals are not retried or routed around
* rpc stream counts and stops oversized response
* rpc stream response cap and interruption are accounted without credentials
* v2 order filled and orders matched decode

## tests/test_settlement_v2.py (34 cases)

* a contract revert is told apart from a node failure
* a derived sibling result verifies and is distinguishable
* anything inconclusive does not settle
* condition resolved log decoding
* contract read sends only a view call with no sender or value
* eth call is still not a callable method
* every other contract read is refused before any io
* identity reads the published bit layout
* identity refuses everything else
* outcome order is part of the identity
* the resolution topic is the one seen on chain on 2026 12 08
* verified payouts including fractional binary

## tests/test_vike_listing.py (80 cases)

* a client stop keeps what was complete and is reported
* a group cut by the first page edge comes back whole
* a group of the zone larger than a page is read whole by the condition id order
* a large group at the very top of the listing is flagged because the first page has no order
* a large group that is the last of the listing is complete
* a large group whose pages break the condition id order is flagged not trusted
* a listing that changes between pages is a fault
* a provider that ignores the offset is caught as a repeated page
* an empty zone and an empty listing are complete
* an identity twice in a page is a fault
* end dates out of order are a fault
* random listings are read exactly with the observed tie order quirk
* the offset limit is never exceeded
* the request budget bounds the reading and the result says incomplete
* the zone in the first page costs one request
* two large groups in a row are both read whole
* wanted rows beyond the first page are found and the old single page would have missed them

## tests/test_vike_replay.py (38 cases)

* a changed journal breaks the chain
* a changed rule leaves the series out
* a lone result needs half the alpha
* a new year market is snapshotted replayed and not confused with last year
* a quota stop during the replay journals nothing and is retried
* a quota stop during the snapshot keeps the checked cities
* a released position is never bought again
* a snapshot taken before the markets are listed is not frozen
* a weather account cannot spend culture capital
* a weather data refusal is latched and not asked again
* an unverified second book rejects the acquisition
* capital returns only after the resolution was final before the instant
* each hypothesis is computed once at the first instant that meets it
* events scored in vike exp 1 are not new
* forecast failure leaves the other models working
* fractional culture payouts do not count toward the hundred events
* frozen files are write once and tampering stops the run
* listed but inadmissible temperature markets do not block the culture snapshot
* missed days are recorded and never filled in
* no snapshot after the registered campaign
* nothing is computed before the counts are met
* offline runs never write to the real registry
* one instant separate accounts own second book and never twice
* pending until the chain shows a result then settled once
* preflight compares both books without any outcome
* rules check names the date and the source
* shortfall is reported after sixty instants instead of a test
* status reports concentration without a test
* the committed baseline has the twenty series and one text per unit
* the original spread gate is two cents on the chosen side
* the second outcome is priced from its own book not the mirror
* the sixty instants cross the year and stop
* the year is read from the slug
* torn lines from an interrupted run are ignored
* two runs cannot overlap
* waiting for settlements then grace with the unsettled reported

## tests/test_vike_replay_acceptance.py (43 cases)

* a changed portfolio constant is incompatible
* a fresh request never replaces a recorded response
* a missed instant records how many markets were never observed
* a new condition of a protected culture event is not admitted
* a paginated window resumes after a stop without asking the same page twice
* a refused endpoint is not asked again by this run or the next
* a settlement shortfall ends at the deadline
* a temperature market of a protected event is not admitted
* a transport failure ends the run but a contract answer does not
* a window that cannot be completed is journaled as partial
* all twenty cities all checks and paired books are required but not mirrors
* an incompatible change stops the run before any request
* an incomplete settlement pass only delays until the hard deadline
* chain reads are capped per run and counted across runs
* enough settlements are still tested after the deadline
* four markets of an event chosen by hash
* journals of an undeclared binding are refused
* preflight fails without observations of the second book
* preflight passes on books that are not mirrors and reports coverage
* the command says blocked and returns an error
* the committed binding matches the frozen files
* the limit per event holds over the campaign
* the other registered identity exclusions apply to new system markets
* the result is conditional on fees and shows three and seven day blocks
* without a passed compatible preflight nothing is requested

## tests/test_vike_replay_final.py (48 cases)

* a cached answer is still served at the ceiling
* a change to a research critical file stops the run
* a city date with a parent event id is still admitted
* a city whose brackets cannot be shown complete is left out not admitted in part
* a culture market behind hundreds of later ending rows is found
* a protected parent event still removes the whole city date
* a request at the ceiling is refused before it is sent
* a spent listing budget is recorded as incomplete and the snapshot is still written
* a temperature date behind many later dates is found
* a weather city date without a parent event id is rejected
* a written answer counts toward the guard
* at the ceiling the daily run collects nothing deletes nothing and says so
* culture words are read in a daily hash order so a spent budget favours no word
* every module the entry points import is bound
* pages cached from the cutoff on never enter the historical samples
* reclaimable lists only half written files and protects what decisions need
* the amendment is dated and states what had been seen
* the ceiling is the active profile but never above ten gigabytes
* the five times fee stress is added on the same acquisitions and changes nothing else
* the frozen vike exp 1 decision table and signals reproduce offline
* the guard measures again so a foreign writer cannot hide
* the guard refuses when the folder plus one answer would pass the ceiling
* the policy constants of this amendment are bound
* the previous fingerprint is retained and its journals stay acceptable
* the registered four markets per event and hash order hold with paged discovery
* the status report shows the storage use
* the stress does not enter the primary test or the acquisition rule
* the stress reaches every account summary of the registered evaluation
* weather requests are under the ceiling too
