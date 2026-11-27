# Dataset D collector (read-only, foreground)

```bash
.venv/bin/python -m appl v3-collect --minutes 30
```

Draws about 72 open markets stratified by current price band (12 per band, fixed by a hash of the condition id, never by
outcome, volume or profit), then polls `GET /book` for each every 30 seconds through `ingestion/http.py` (allowlisted,
paced, byte-budgeted). Output: `data/prospective/books_<label>.jsonl.gz`, one JSON line per snapshot, plus heartbeats, a
checkpoint file and clock measurements at start and end. Ctrl-C stops it safely (it finishes the current request, writes the
run summary and records the downloaded bytes in the ledger). Nothing is ever sent except GET requests.

What is preserved per record: local send and receive time (wall clock, milliseconds), the exchange timestamp inside the book
payload, the book hash (unchanged books are stored as a compact row), the best ten levels per side, depth within 1, 2 and 5
cents, tick size and minimum order size, and the gap since the previous poll of the same token (gaps above 3 intervals are
flagged).

Known limits: REST polling misses sub-interval moves (a WebSocket stream would not; adding one needs a rule change). The
CLOB `/time` endpoint has 1 second resolution, so the local-to-server clock offset is known only to about half a second plus
half the round trip. The live service returns bids ascending and asks descending (best price last), contrary to the
documentation; the code never relies on list order.

## Optional launchd job (NOT installed)
`scripts/launchd/com.appl.v3collect.plist.template` runs one bounded collection every hour. To use it you would replace
`__PROJECT_DIR__`, copy it to `~/Library/LaunchAgents/` and run `launchctl load`. That is your decision, not mine. It only
runs while the Mac is on and awake: a laptop that sleeps or is shut down collects nothing, which leaves gaps that the
`gap_s` field makes visible. To remove it: `launchctl unload` and delete the file.
