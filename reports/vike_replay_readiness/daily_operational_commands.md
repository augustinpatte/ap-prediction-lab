# Daily operation

Everything runs only when you start it. No background program, no scheduler, no order, no wallet.
Open Terminal and go to the project folder first:

```
cd ~/Projects/appredictionlab/ap-prediction-lab
```

## Once, before the first daily run

After the registration amendment REPLAY-1-A17 (any time; the quota reset of 2026-12-09 has passed):

```
.venv/bin/python scripts/vike_research.py preflight
```

About 25 Vike requests. It looks at both books and the rule text of new-system temperature markets from days that are not part of the study. It reads no result. You want `"passed": true` and an empty `"failures"` list. If not, the daily command refuses to start: paste the answer to Claude. A rule change needs a dated amendment before any day is collected.

## Every day

Between **00:00 and 13:45 UTC** (Paris in winter: 01:00 to 14:45). Preferably late in that window, and at about the same hour each day:

```
.venv/bin/python scripts/vike_research.py replay
```

It settles what the blockchain can prove, replays yesterday, takes today's list of markets, and prints a status report (also saved in `data/vike_expanded/replay/status.md`). It usually takes a few minutes. Running it twice does nothing the second time. A day you skip is lost and is never filled in.

| You see | What it means | What to do |
|---|---|---|
| `REPLAY BLOCKED` | no passed preflight, or a frozen file or setting differs; nothing was requested | run preflight; if it persists, tell Claude |
| `"verdict": "replay"` | yesterday was processed | nothing |
| `"partial": true` | some quotes of that day could not be read in full; the day is kept and marked | tell Claude if it repeats |
| `RPC ... cap reached` | the blockchain reading budget of the run or day is used up | run again later |
| `Polygon endpoint refused` | the blockchain endpoint said no; it is not asked again | tell Claude |
| `missed_...` | that day has no usable market list (normal for 2026-12-08) | nothing |
| `"stopped": ... quota` | the 400 daily requests are used up | run again after 00:00 UTC |
| `"stopped": ... refused` or `BLOCKED` | a data provider said no | do not retry; tell Claude |
| `"errors"` | something broke in one step | paste it to Claude; the other steps still ran |
| `NOT written: no temperature market is listed yet` | run too early for that day | run again later, before 13:45 UTC |
| `Temperature series left out` | a contract rule changed, or the market has no parent event yet (`parent_identity_missing`), or its list could not be shown complete (`listing_incomplete`) | nothing if only a few; tell Claude if many cities, day after day |
| `NOT shown complete` (listing discovery) | for some culture words the list could not be read to the 24-hour and 7-day dates within the request budget; the day is kept and the gap is recorded | tell Claude if it repeats |
| `active storage ceiling` | the data folder is within 64 MB of the 10 GB limit; nothing more is requested and nothing is deleted | tell Claude; you decide what may be freed |
| `changed or removed` / `differs from the snapshot` | a frozen file was altered | stop and tell Claude |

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
