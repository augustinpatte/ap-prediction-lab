# AP Prediction Lab: permanent rules

Private research lab. Question: does public prediction market data contain a significant,
reproducible, economically meaningful advantage? A negative answer is a valid result.

## Safety (never negotiable)
- Read-only public data and simulated execution only. No real orders, wallets, keys or funded accounts.
- `ingestion/http.py` is the only HTTP client for APIs: GET only, allowlist only. Do not add write verbs.
- Owner decision 2026-11-27: `ingestion/rpc.py` is a read-only Polygon JSON-RPC client.
  JSON-RPC is carried by POST, so it lives apart from http.py. It may call only eth_blockNumber, eth_getLogs,
  eth_getBlockByNumber, eth_getTransactionReceipt, only on the endpoint in POLYGON_RPC_URL, with no key, signing or
  wallet. A test proves it refuses every other method.
- Owner brief 2026-12-08 (Protocol V2 settlement verification): `RpcClient.contract_read` may send `eth_call` only for the view functions listed in
  `CONTRACT_READS` (`PositionManager.getPayout` and `moduleById`; `getResult` and the `result` getter of BinaryModule and NegRiskModule), on those
  addresses, with checked arguments, at a numbered block, with no sender, value or gas. `RpcClient.call` still refuses `eth_call`. No arbitrary contract
  or function. Tests prove the refusals. A settlement needs this chain evidence (or the legacy resolution log); a provider answer alone never settles.
- Owner decision 2026-11-28: `ingestion/ws.py` may connect only to
  `wss://ws-subscriptions-clob.polymarket.com/ws/market`, for public market subscriptions only. It may send only
  public subscribe, unsubscribe and PING messages. No credentials, user channels, signing or financial operations.
  Run foreground only. REST requests remain restricted to `ingestion/http.py`.
- Owner decision 2026-12-06: `huggingface.co` is allowlisted in `ingestion/http.py` for METADATA endpoints of five named datasets only (repository info and
  file tree; no `resolve/` path, redirects never followed, no credential). Any download is a separate owner decision.
- Owner decision 2026-12-06: the scheduled-snapshot collector (`src/appl/prospective/`, run via `scripts/prospective.py`) may poll public Gamma and CLOB read
  endpoints through `ReadOnlyClient` ONLY while all three gates are open: provider-permission record valid, registration FROZEN, no refusal latch. It is
  foreground and started by hand. A launchd template exists but is NOT installed; installing it conflicts with "No background daemons" and needs an explicit
  owner exception recorded here first.
- Owner decision 2026-12-07: Vike replied that the free key covers non-Parquet data by REST or MCP, with its limitations. The read-only routes
  `/v1/polymarket/orderbook`, `/events` and `/market_stats` are allowlisted, and a one-off pilot (at most 50 requests, 50 MB) was authorised
  (`reports/vike_rest/`). No continuous or unattended Vike collection until the provider confirms its conditions.
- Owner record 2026-12-07 (second Vike reply, summarised, the message itself is not stored): the free key reads the whole recorded history of
  `/v1/polymarket/events` and `/orderbook` from 2026-07-25; one events request takes up to 100 tokens, 24 hours and 50,000 rows a page; a small automated
  daily collection script is permitted; 400 requests a UTC day and 100 a minute, every page and orderbook call counted, shared by all accounts on one IP;
  two historical Parquet dates a month, each over 14 days old. Details and limits: `config/vike_access_policy.yaml`. The permission covers Vike only. The
  direct Polymarket collection gate stays closed, and nothing here authorises a background daemon.
- Owner brief 2026-12-07 (section 9, external weather data "with a documented permitted-use assessment, budgets and a registered protocol"):
  `previous-runs-api.open-meteo.com` (`/v1/forecast`, non-commercial free tier, CC BY 4.0) and `mesonet.agron.iastate.edu` (`/cgi-bin/request/asos.py`,
  public domain) are allowlisted GET only, no key. Assessment: `reports/vike_expanded_research/weather_data_source_assessment.md`. Quota is read from the
  response headers; no account route is allowlisted.
- Owner decision 2026-12-22 (REPLAY-1-A18): the existing macOS LaunchAgent `com.ap.predictionlab.replay`
  (`~/Library/LaunchAgents/com.ap.predictionlab.replay.plist`) is authorised for the VIKE-REPLAY-1 paper-research campaign. It starts one command,
  `scripts/vike_research.py replay`, once a day at 13:00 local time (Europe/Paris while the Mac is in France), and the process exits. This was the
  only exception to "No background daemons" and "started by hand" until the decision of 2026-12-23 below. No KeepAlive, no retry loop, no second scheduler, no persistent or trading
  process, no other command, and the collectors named above stay uninstalled.
- Owner decision 2026-12-23 (CONTINUOUS-4): a second macOS LaunchAgent, `com.ap.predictionlab.continuous4`, is authorised for prospective paper
  research only. It runs from the `continuous-scanner` worktree, starts one command, `scripts/continuous4.py run`, once a day at 14:00 local time,
  and the process exits. It reads the campaign folder and never writes, locks or changes anything in it. It uses the campaign's Vike key and
  Polygon endpoint under its own cap (60 Vike requests a day, trade history only, after the campaign's run, inside the shared quota and reserve).
  No KeepAlive, no retry loop, no persistent or trading process, no other command. It is the second and last exception to "No background daemons".
  Registration: `config/preregistration_continuous_4.yaml`. Its frozen models, rules and binding change only by a dated amendment.
- Never route around a block (403/451, geoblock, terms, rate limit). No VPN or proxy tricks.
- No paid services. Zero spend.
- Resource budget: the owner activated the `research` profile (`config/resource_profiles.yaml`, record `data/resource_profile.json`,
  2026-12-05): cumulative downloads at most 50 GB, active research storage at most 10 GB, at most 5 GB a UTC day and 2 GB a session, temporary raw data
  older than 30 days eligible for review, protected records never removed by age. These are ceilings, not targets, and authorise no download or purchase
  by themselves. Without an activated record the original 5 GB profile applies.
- No background daemons. Paper observation runs in the foreground and is started by hand (two exceptions: the replay LaunchAgent, 2026-12-22, and the
  CONTINUOUS-4 LaunchAgent, 2026-12-23).
- Do not publish the project or create a remote repository without being asked.
- Never call a wallet an insider. Say "abnormal activity" or "potentially informed trading".
- Never write "guaranteed", "risk-free", "proven income" or "passive income".

## Science
- Outcomes enter only through `validation/evaluate.py`, model training and wallet history, the last two
  restricted to markets resolved strictly before the decision.
- A fill uses the first book stamped at or after decision time + latency. Never the last known book.
- The unit of inference is the event cluster, never the trade.
- Weights must be known when the signal fires: w = 10/(10+earlier signals in the cluster).
  Never divide by a count that includes later signals.
- Write hypotheses and thresholds in `config/preregistration.yaml` BEFORE looking. Changes are
  appended as dated amendments that state whether results had been seen.
- Every run is appended to `experiments/results/registry.jsonl`. Never delete failures.
- The final holdout is opened once, only for frozen candidates. A new idea needs new data.
- `audit/` runs before any holdout access and its criteria are not edited to make a result pass.
- New dataset => new splits, new holdout, new pre-registration.
- Do not use `volume_usd` from the sample's markets.csv (it contradicts the trade tape).
- Do not read outcome columns with type-guessing CSV readers ("Yes"/"No" become booleans).

## Daily replay (VIKE-REPLAY-1)
- One command, `scripts/vike_research.py replay`, started by hand or by the one authorised LaunchAgent. Universes and instant journals are write-once. Never backfill a missed day.
- A listing format the parser cannot read is recorded and flagged, never guessed. A new form needs a dated amendment, and is admitted only if
  the rule text shows the contract is unchanged (A18).
- Do not change a bound file while a replay is running. After a new binding, the owner runs the preflight; Claude does not without being asked.
- Amendments: `reports/vike_replay_readiness/registration_amendments.yaml`. Weather and culture accounts stay separate. No coefficient, threshold,
  portfolio parameter or probability band changes on interim results. R_W and R_C are computed once, at the registered points.
- Temperature series are admitted only through `config/weather_series_rules.json`; a rule change needs a dated amendment.
- Listing discovery (culture and weather) goes through `vike_research/listing.py` only (A17): never rely on a bare first page or on the provider's tie-break
  at offset 0; a word or city not shown complete is recorded, never guessed. A weather city-date without a parent event id is not admitted.
- The 10 GB active-storage ceiling is checked by every request (`vike_research/storage.py`). The replay never deletes data; at the ceiling it stops and the owner decides.

## Engineering
- Every bug found gets a regression test. Run `.venv/bin/python -m pytest -q` before committing.
- Numbers in reports are generated from result files, not typed.
- Unverified API behaviour is labelled as an assumption in the code and docs.
- No em-dashes in written content.

## Working with the owner
- He does not code: explain changes and commands in plain language.
- Before building a large new structure, ask about scope and architecture choices.
- Be direct. Challenge weak reasoning. No flattery.
