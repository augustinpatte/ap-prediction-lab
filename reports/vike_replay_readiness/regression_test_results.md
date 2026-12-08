# Regression test results

Command: `.venv/bin/python -m pytest -q`. Run 2026-12-08T09:05:30.816697-06:00.

**984 passed, 0 failed, 0 errors, 5 skipped** of 989.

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
