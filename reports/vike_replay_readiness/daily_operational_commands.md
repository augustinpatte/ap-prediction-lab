# Daily operation

Paper only: no order and no wallet exists. One scheduled program is authorised (owner decision 2026-12-22, see CLAUDE.md): macOS starts the daily replay once a day at **13:00 Mac local time** (Paris while the Mac is in France), and it exits when done. Nothing else runs in the background.

Open Terminal and go to the project folder first:

```
cd ~/Projects/appredictionlab/ap-prediction-lab
```

## Once, after a change of the frozen files (now: amendment REPLAY-1-A18, 2026-12-22)

Review the amendment (end of `reports/vike_replay_readiness/registration_amendments.yaml`), then:

```
.venv/bin/python scripts/vike_research.py preflight
```

This is your approval of the new version. Its 22 answers are already stored on the Mac, so it should use no Vike request. It reads no result and it does not test the new temperature slug form (the automatic tests do). You want `"passed": true` and an empty `"failures"` list. Until then every run, scheduled or by hand, says `REPLAY BLOCKED` and requests nothing.

## Every day

The scheduled run does it: 13:00 Paris is 12:00 UTC in winter. To run it by hand instead, between **00:00 and 13:45 UTC** (Paris in winter: 01:00 to 14:45):

```
.venv/bin/python scripts/vike_research.py replay
```

It settles what the blockchain can prove, replays yesterday, takes today's list of markets, and prints a status report (also saved in `data/vike_expanded/replay/status.md`). Running it twice does nothing the second time, apart from checking the positions still waiting for settlement. A day that is skipped is lost and is never filled in.

The Mac must be on. If it is asleep at 13:00, macOS starts the run when it wakes; if that is after 14:45 Paris, the day's list of markets is missed. If it is switched off or you are logged out, that run does not happen.

## The scheduled run

```
tail -40 ~/Library/Logs/AP-Prediction-Lab/replay.log     # what it printed
tail -20 ~/Library/Logs/AP-Prediction-Lab/errors.log     # only runs that need attention
launchctl print gui/$(id -u)/com.ap.predictionlab.replay | grep -E "state|last exit code"
launchctl bootout gui/$(id -u)/com.ap.predictionlab.replay                                      # switch the schedule off
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ap.predictionlab.replay.plist       # switch it on again
```

The schedule file is `~/Library/LaunchAgents/com.ap.predictionlab.replay.plist` (outside this folder). It runs `caffeinate -is .venv/bin/python scripts/vike_research.py replay`, with no restart on failure. If the Mac leaves France, 13:00 follows the Mac's new time zone.

## How a run ended

Every run prints `REPLAY START` and `REPLAY END` with the UTC time. The last line names the status and the exit code. Lines starting with `ATTENTION` say why; lines starting with `note` need nothing.

| Status | Code | Meaning | What to do |
|---|---:|---|---|
| `SUCCESSFUL_REPLAY` | 0 | a day was replayed or a market list was taken | nothing |
| `SETTLEMENT_ONLY` | 0 | only settlements (or a registered test) were handled | nothing |
| `NOTHING_TO_DO` | 0 | everything was already done | nothing |
| `UNEXPECTED_ERROR` | 1 | something broke | paste the log to Claude |
| `BLOCKED` | 3 | no passed preflight, a frozen file or setting differs, or another run is in progress | run the preflight after a change; otherwise tell Claude |
| `QUOTA_STOP` | 4 | the daily request, download or blockchain budget is used up | run again after 00:00 UTC, before 13:45 UTC |
| `PROVIDER_REFUSAL` | 5 | Vike, the weather source or the Polygon endpoint said no; it is not asked again, and every run repeats this until you decide | do not retry; tell Claude |
| `STORAGE_STOP` | 6 | the data folder is within 64 MB of 10 GB; nothing is deleted | tell Claude; you decide what may be freed |
| `INCOMPLETE` | 7 | part of the day could not be done: partial quotes, a list taken too early or too late, a connection failure, or **temperature brackets that could not be read** | read the `ATTENTION` line; tell Claude |

A refused run is never retried automatically. A stop caused by quota or storage is not retried either: the next scheduled run starts from where it stands.

## Details in the status report

| You see | What it means | What to do |
|---|---|---|
| `"partial": true` | some quotes of that day could not be read in full; the day is kept and marked | tell Claude if it repeats |
| `missed_...` | that day has no usable market list, so it is lost | nothing, unless it repeats (was the Mac on?) |
| `Temperature series left out` | a contract rule changed, or the market has no parent event yet (`parent_identity_missing`), or its list could not be shown complete (`listing_incomplete`) | nothing if only a few; tell Claude if many cities, day after day |
| `UNREADABLE temperature brackets` | the provider writes some market names in a new way; those markets are left out and recorded in the day's `universe_*.json` under `rejected_brackets` | tell Claude, the same day if possible |
| `NOT shown complete` (listing discovery) | for some culture words the list could not be read to the 24-hour and 7-day dates within the request budget; the day is kept and the gap is recorded | tell Claude if it repeats |
| `changed or removed` / `differs from the snapshot` | a frozen file was altered | stop and tell Claude |
| `Before and after the A18 bracket parser` | the same accounts split at the first day taken with the corrected reader; descriptive only | nothing |

## Looking without any request

```
.venv/bin/python scripts/vike_research.py replay-status
```

## When the tests happen

By themselves, inside the daily command, once each: R_W when the weather EM1 account has 200 positions over 30 days and they are settled; R_C when 100 new culture events are collected and resolved. That run can take up to an hour because every scored market is checked on chain, and it can take two runs. Results go to `reports/vike_replay_results/`. The money shown before then is not a result. After 5 February 2027 no new day is added; a count that was not reached is reported as a shortfall. **Run the command once on or after 7 March 2027** to close whatever is still waiting for settlements (21 March at the latest if the blockchain could not be read).

## Rebuilding these reports (no request)

```
.venv/bin/python -m pytest -q --junitxml=reports/tests.xml
.venv/bin/python scripts/vike_research.py readiness-report
```
