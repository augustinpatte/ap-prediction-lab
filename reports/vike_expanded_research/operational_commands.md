# Commands

Run from the project folder. Nothing runs by itself: no daemon, no scheduler.

## The daily replay (one command)

**When:** once a day, between 00:00 and 13:45 UTC (in Paris in winter: 01:00 to 14:45).

```
.venv/bin/python scripts/vike_research.py replay
```

It does three things: replays yesterday's 14:00 UTC decision from yesterday's snapshot, tries to settle open positions, and takes
today's snapshot. A day you skip is recorded as missed; it is never filled in later. Running it twice changes nothing.

Expected use of the 400 daily requests: about 40 listings, up to 60 market descriptions, a few quote windows, then settlements.

**How to read the answer**

| You see | It means |
|---|---|
| `'verdict': 'replay'` | yesterday was processed |
| `missed_no_universe_snapshot_before_the_instant` | no run happened before that instant (normal on the first day) |
| `'stopped': 'quota exhausted ...'` | wait until after 00:00 UTC and run it again |
| `'stopped': '...refused...'` | the provider refused: stop, do not retry, tell Claude |

## Looking at the paper accounts (no request)

```
.venv/bin/python scripts/vike_research.py replay-status
```

`pending_with_provider_result_unverified` counts positions on new-system temperature markets. Their result is shown separately and
is **not** counted in the account until you decide how to verify them (see `replay_registration.yaml`, `blocked_by`).

## Rebuilding the reports from local files (no request)

```
.venv/bin/python scripts/vike_research.py evaluate
.venv/bin/python scripts/vike_research.py report
.venv/bin/python -m pytest -q
```

## The order the historical study was run in

`discover-weather`, `weather-data`, `quotes-weather`, `discover-culture`, `metadata-culture 130`, `quotes-culture`, `freeze`,
`settle`, `verify-onchain`, `evaluate`, `report`. The culture extension of amendment A1 was run from Python
(`culture.extend`). These steps are done; their answers are cached under `data/vike_expanded/`.
