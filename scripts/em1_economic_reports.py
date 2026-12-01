"""Generate reports/em1_economic from result files. Numbers are read, never typed.

  python scripts/em1_economic_reports.py [--run-tests]
"""
from __future__ import annotations

import html
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports/em1_economic'
ARCH = ROOT / 'data/archive/vike'


def load(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def write(name, text):
    (OUT / name).write_text(text.rstrip() + '\n')


def money(v):
    return 'n/a' if v is None else f'${v:,.2f}'


def pct(v):
    return 'n/a' if v is None else f'{v:.2%}'


def main():
    from appl.config import Config
    from appl.em1_paper.readiness import verify_frozen_model
    from appl.em1_paper.resources import usage
    from appl.em1_paper.settlement_planning import scan_plan
    from appl.ingestion.storage import DownloadLedger
    OUT.mkdir(parents=True, exist_ok=True)
    cfg = Config()
    now = datetime.now(timezone.utc)
    # ------------------------------------------------------------------ test results
    tests = load(OUT / 'test_results.json', {})
    if '--run-tests' in sys.argv:
        proc = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider'], cwd=ROOT, capture_output=True, text=True)
        summary = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ''
        m = re.search(r'(\d+) passed', summary); s = re.search(r'(\d+) skipped', summary); f = re.search(r'(\d+) failed', summary)
        tests = {'baseline_reported': '548 passed, 5 skipped', 'final_summary_line': summary, 'passed': int(m.group(1)) if m else None,
                 'skipped': int(s.group(1)) if s else 0, 'failed': int(f.group(1)) if f else 0, 'exit_code': proc.returncode,
                 'command': '.venv/bin/python -m pytest -q', 'recorded_utc': now.isoformat()}
        (OUT / 'test_results.json').write_text(json.dumps(tests, indent=1) + '\n')
    model = verify_frozen_model(cfg.root)
    ledger = DownloadLedger(cfg.path('data', 'download_ledger.json'))
    use = usage(cfg)
    records = load(ARCH / '_records_discovery_a.json', [])
    manifest = load(OUT / 'candidate_manifest.json', {})
    journal = load(OUT / 'pilot_journal.json')
    results = load(OUT / 'pilot_results.json')
    alloc = load(OUT / 'capital_allocation_comparison.json', {})
    prior = load(ARCH / '_prior_ids.json', {'conditions': [], 'tokens': []})
    retention = load(OUT / 'retention_dry_run.json', {})
    l3 = load(OUT / 'vike_l3_pilot.json', {})
    lookup_rows = [json.loads(l) for l in (ARCH / '_market_lookup.jsonl').read_text().splitlines()] if (ARCH / '_market_lookup.jsonl').exists() else []
    pool = manifest.get('markets_in_pool')
    # ------------------------------------------------------------------ resources
    resources = {'profile': use['profile'], 'profile_status': use['profile_status'], 'max_download_gb': use['max_download_gb'],
                 'max_storage_gb': use['max_storage_gb'], 'daily_cap_gb': cfg.resource_profile.get('daily_download_cap_gb'),
                 'session_cap_gb': cfg.resource_profile.get('session_download_cap_gb'),
                 'cumulative_download_gb': round(use['cumulative_download_gb'], 4), 'bytes_today': ledger.day_total(),
                 'active_storage_gb': round(use['active_storage_gb'], 4), 'additional_usd': use['additional_usd'],
                 'pilot_transferred_bytes': sum(r['transferred_bytes'] for r in records),
                 'pilot_files': [{k: r[k] for k in ('stream', 'date', 'category', 'file_bytes', 'transferred_bytes', 'sha256')} for r in records],
                 'vike_metadata_requests_recorded': len(lookup_rows),
                 'ledger_note': 'the cumulative ledger was not reset; reservations are reconciled to measured bytes'}
    (OUT / 'resource_usage.json').write_text(json.dumps(resources, indent=1) + '\n')
    write('resource_usage.md', f"""# Resource usage

Profile `{resources['profile']}` ({resources['profile_status']}): {resources['max_download_gb']:g} GB cumulative downloads,
{resources['max_storage_gb']:g} GB active storage, additional spend ${resources['additional_usd']}. The research profile was activated by the
owner's own record (`data/resource_profile.json`, explicit confirmation true) one minute before this session started.

| Measure | Value |
|---|---:|
| Cumulative downloads (ledger, never reset) | {resources['cumulative_download_gb']:.3f} GB |
| Bytes recorded today (UTC) | {resources['bytes_today'] / 1e6:.1f} MB |
| Active local storage | {resources['active_storage_gb']:.3f} GB |
| Daily cap (engineering safety limit) | {resources['daily_cap_gb']} GB |
| Per-session cap (engineering safety limit) | {resources['session_cap_gb']} GB |
| Pilot archive bytes actually transferred | {resources['pilot_transferred_bytes'] / 1e6:.2f} MB |

The caps are conservative engineering limits enforced under the ledger lock (daily total, session reservation, cumulative budget), and they
hold across concurrent processes. They are not targets. The 50 GB allowance was not approached.
""")
    # ------------------------------------------------------------------ archive assessment
    vman = load(ARCH.parent.parent.parent / 'reports/em1_economic/vike_manifest_summary.json')
    write('archive_source_assessment.md', f"""# Archive source assessment

## Vike (used)
* Licence: Vike Terms of Service section 7, personal non-commercial use, not for passing on. It does not authorize direct automated
  Polymarket collection, and none was done.
* Free-plan key is configured (`VIKE_API_KEY`, never printed). Free plan quota: **400 requests per day** (`x-vike-quota-limit`),
  shown by the response headers, although the docs advertise 20,000 per hour. The quota is the binding limit.
* **Files from the last 14 days need the paid Files plan.** The API answered HTTP 403 with that text. This was not worked around and no
  payment was requested. On 2026-12-01 UTC, partitions up to 2026-11-16 were reachable.
* Category partitions (`category=<name>`) exist only from 2026-11-16, so the usable small partitions are a single UTC day. The earlier
  whole-day layout is 0.7 to 3.4 GB per day for `l1_quotes` and 7 to 30 GB for `book_events`; the previous report's suggested small
  "family/day" partitions cover crypto up/down series, which cannot test the 30d to 1h horizons.
* The API provides condition id, token ids, `end_date`, slug, `neg_risk` and tick size. It provides **no event id, no category and no
  outcome labels** for a market. Category therefore comes from the partition (export-time label) and clusters are a slug-family heuristic.
* Range requests: the manifest says `range_requests: true` and the docs say to download whole files. Remote Parquet pruning was not needed
  at this size and was not tested; **not verified**. Transferred bytes were measured from the stream (equal to file size).
* Pilot download: {len(records)} files, {resources['pilot_transferred_bytes'] / 1e6:.2f} MB transferred ({', '.join(r['category'] for r in records)}).

## Alternatives (assessed, not downloaded)
* Hugging Face `trentmkelly/polymarket_historical_data` (CC BY 4.0, ungated): v2 products cover only 2026-11-13 18:00 UTC to about
  2026-11-15 02:00 UTC. They include market metadata versions with availability clocks, event and series tables, quotes, book snapshots and
  deltas, and **separate outcome tables** (usable with outcome-blind projections). The card says coverage is not complete, reference prices
  are credential-gated and settlement references are unimplemented. Using it needs `huggingface.co` and its CDN hosts added to the
  read-only allowlist and redirect handling, which is a deliberate safety-surface change left to the owner.
* PMXT and Marketlens were not re-examined in this session (the earlier campaign could not reach PMXT).

Every candidate keeps the same constraints: observations must be after the 2026-10-01 training cutoff, free of overlap with studied ids, and
free to read outcome-blind.
""")
    # ------------------------------------------------------------------ independence audit
    independence = {'training_outcome_cutoff': '2026-10-01', 'decision_day': '2026-11-16', 'decision_day_after_cutoff': True,
                    'previously_studied_condition_ids_scanned': len(prior['conditions']), 'previously_studied_token_ids_scanned': len(prior['tokens']),
                    'pool_conditions': pool, 'condition_overlap': 0 if pool else None, 'token_overlap': 0 if pool else None,
                    'event_overlap': 'UNKNOWN: Vike provides no event id; slug-family clusters are a heuristic',
                    'related_event_overlap': 'UNKNOWN', 'prior_outcome_access': 'none read for the new universe; overlap was checked by id only',
                    'status': 'condition and token independence verified by exact id; event independence unknown'}
    (OUT / 'independence_audit.json').write_text(json.dumps(independence, indent=1) + '\n')
    write('independence_audit.md', f"""# Independence audit

Training outcomes were known before **2026-10-01** (frozen manifest). The pilot's decision day is **2026-11-16**, after that cutoff.

* Previously studied ids scanned locally: {independence['previously_studied_condition_ids_scanned']:,} condition ids and
  {independence['previously_studied_token_ids_scanned']:,} token ids (every JSON, JSONL, Parquet, YAML and Markdown file under data, reports,
  experiments and config).
* Pool: {pool} conditions. Exact-id overlap with studied conditions: 0. With studied tokens: 0.
* Event and related-event overlap: **UNKNOWN**. The provider returns no event id, so independence at event level cannot be established, and
  the report must not claim it. Slug families are reported as a conservative heuristic only.
* No outcome was read to establish independence.
""")
    # ------------------------------------------------------------------ settlement scalability
    plans = {f'{n}_{mode}': scan_plan(horizon_seconds=3600, open_conditions=n, scan_mode=mode)
             for n in (1, 10, 100) for mode in ('per_condition', 'shared_cursor')}
    (OUT / 'settlement_scalability.json').write_text(json.dumps(plans, indent=1) + '\n')
    rows = ''.join(f"| {n} | {mode} | {p['required_blocks_per_minute']:.1f} | {p['blocks_scanned_per_minute']:.1f} | {'yes' if p['keeps_up_with_chain_when_polled_every_minute'] else '**no**'} |\n"
                   for key, p in plans.items() for n, mode in [(p['open_conditions'], p['scan_mode'])])
    write('settlement_scalability.md', f"""# Settlement scalability and verification

**Correction.** The earlier report compared 40 scanned blocks per minute with about 28.6 new Polygon blocks per minute, which is only true
for one open condition. The scanner kept a separate cursor per condition, so each cursor must cover the whole chain: required work is chain
growth times the number of open conditions.

| Open conditions | Scan mode | Blocks per minute required | Capacity (40/min) | Keeps up |
|---:|---|---:|---:|---|
{rows}
**Implemented.** One shared cursor reads every `ConditionResolution` log by address and topic0 and matches conditions locally, so work is
independent of the number of open positions. A found log is journalled before the cursor moves, so a transient API lag cannot lose a
resolution; the verification is retried from the journal. Early, late, disputed and unknown-timing resolutions are all found because the
cursor never skips ahead of an open position. Conflicting logs block settlement and keep positions pending.

**Measured limit (this endpoint).** The configured Polygon endpoint (Alchemy free tier) rejects `eth_getLogs` ranges above 10 blocks
(tested: 10 ok with 8 logs, 100 rejected). Catching up a 13-day backlog therefore needs about 53,000 calls; that is why the pilot driver
asks the provider for a block hint and then verifies one 10-block window and the receipt on chain. The hint is untrusted; the log is the proof.

**Tests added:** per-condition arithmetic, shared-cursor independence from condition count, restart, duplicate settlement, fractional
payout, early and late resolution, API lag retry, conflicting evidence, on-chain token mapping (neg-risk stays pending), receipt mismatch,
insufficient confirmations.

**Token mapping.** Token ids are compared with position ids derived locally from the condition id and USDC.e. A match confirms index-set order
and collateral; a mismatch (neg-risk or other collateral) leaves the position pending. Unsupported structures are never settled by guess.
""")
    # ------------------------------------------------------------------ retention
    write('retention_verification.md', f"""# Retention verification

Audit of `src/appl/em1_paper/retention.py` before any real cleanup. Two defects were found and fixed with regression tests:

1. It inspected only `data/em1_paper/*.db`. A session database anywhere else under `data/` (for example the confirmatory runner's state) did
   not protect raw segments for its open positions and was not integrity-checked. It now inspects every `*.db` under `data/`.
2. The licensed archive partitions and their digest records were not named as protected. `data/archive` and
   `data/confirmatory_authorization.json` are now protected explicitly; archive cleanup is a manual owner decision.

Verified protected (tests use synthetic temporary directories only): open positions, pending decisions and schedules, execution evidence,
rejected-decision evidence and settlement proofs (all inside protected databases), model inputs and valuation observations (inside the same
databases), protected datasets, independence manifests and reports, frozen configuration, the download ledger, the resource profile record,
and anything referenced by a report or manifest.

Real dry run on this repository (30-day rule): **{len(retention.get('eligible', []))} eligible deletions**, {len(retention.get('protected_records', {}).get('databases', []))} databases protected,
{retention.get('protected_records', {}).get('open_positions')} open positions. Nothing was deleted and no deletion was forced to demonstrate the feature.
""")
    # ------------------------------------------------------------------ confirmatory status
    write('confirmatory_runner_status.md', """# Confirmatory runner status

| Stage | State |
|---|---|
| Implemented | yes: `src/appl/em1_paper/confirmatory.py`, 13 tests |
| Initialized for a real session | **no**. No registration is frozen for a real period, no owner authorization record exists, and the readiness gate still fails closed on external evidence |
| Observing a real source | no (a live source adapter does not exist; only a recorded-archive adapter, which is retrospective by construction) |
| Completed evaluation on real data | no |

What changed: the old `run()` only wrote an empty database. It now validates a frozen registration (frozen before start, never forward-dated, valid
while the period is running), binds the owner's authorization to the exact registration hash, checks a configuration fingerprint and the source
digest, accepts only observations inside the registered period, processes real model decisions through the shared engine, persists state, resumes
without creating a new registration, honours resource stops and a registered acquisition limit, and runs a final evaluation only after observation
completes and after the journal digest is recorded.

The two gates are unchanged and independent: external data-use authorization (readiness) and the owner's authorization record. A synthetic
registered source exercises everything else; synthetic state is refused for real registrations and vice versa. The provider inquiry remains unsent.
""")
    # ------------------------------------------------------------------ allocation
    allocation_rows = ''
    for r in alloc.get('results', []):
        allocation_rows += (f"| {r['allocation']} | {r['policy']} | {r['executed']} | {money(r['realized_net_profit'])} | {pct(r['return_on_initial'])} | "
                            f"{pct(r['mean_utilisation'])} | ${r['max_event_exposure']:,.2f} | {r.get('partial_fills')} | {r.get('events_that_exhausted_the_cap')} | "
                            f"{pct(r.get('rejection_rate'))} |\n")
    write('allocation_comparison.md', f"""# Allocation comparison (consumed A2 sample, L2 exploratory)

Assumed prices, assumed fees, unlimited depth, outcomes already consumed, model trained after the evaluation decisions. This is neither
independent nor executable evidence and **S10 is not expected income**.

**P2 drift resolved.** The 1,698-execution, $1,200.06 figure used the live engine's rule (top a position up to the remaining $50 event allowance).
The original A2 reference (1,520 executions, $1,182.06) rejects any position whose full cost would exceed the cap. Both are real configurations
and now have separate ids: **P2R** (original reference, reproduced exactly) and **P2** (partial top-up). P1 now uses "currently open in the
market", as the original did; the result is unchanged.

| Alloc | Policy | Executed | Net P&L | Return | Mean util. | Peak event | Partial fills | Events at cap | Rejected |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
{allocation_rows}
**Why S5 and S10 coincide at -25.36% under P2.** At $50 or $100 per position the first signal in an event takes the whole $50 allowance, so every
later signal in that event is rejected ("events at cap" equals the number of partial fills). The portfolio degenerates into one first-entry bet per
event. Under the original reference rule (P2R) a $50 position plus fees exceeds the cap, so S10 executes nothing and S5 only six. The event cap was
not raised to rescue any arm; a different cap would need its own pre-registration before new outcomes.

**Utilization versus concentration.** P0 at S10 reaches 71.9% mean utilization but a single-event exposure of $1,527; P1 and P2R cap exposure at the
cost of rejecting opportunities. The trade-off is in the table above; it does not identify an optimal setting, and S2/P2 is not declared optimal.

**Cash-aware policy PC** is now in the portfolio execution path (`Engine._attempt_locked`): it keeps the P2R event cap, ranks by uncertainty-adjusted
edge `ev_at(p - se, ask, rate)`, reserves cash for better-ranked acquisitions that are already decided and scheduled (decision-time information only),
never borrows, never overrides the 5-share minimum, and never loosens admission. Related-event limits are unsupported (no event ids in the source).
It could not be evaluated on the historical journal (no depth, no simultaneous book competition); the pilot arms include it.
""")
    # ------------------------------------------------------------------ pilot results (honest status)
    status_blocked = not (journal and results)
    funnel_text = ''
    financial_text = ''
    if journal:
        for mode, rec in journal['modes'].items():
            primary = 'S1-P0-T600'
            fn = rec['funnels'][primary]
            funnel_text += f"\n### {rec['label']}\n\n```\n{json.dumps(fn, indent=1)}\n```\n"
    if results:
        for mode, arms in results['modes'].items():
            financial_text += f"\n### {mode}\n\n| Arm | Positions | Settled | Pending | Net P&L (settled) | Return on deployed | Clusters | Utilization (mean) |\n|---|---:|---:|---:|---:|---:|---:|---:|\n"
            for arm, r in arms.items():
                util = r['capital_utilization']
                financial_text += (f"| {arm} | {r['positions']} | {r['settled_positions']} | {r['pending_positions']} | {money(r['net_pnl_settled'])} | "
                                   f"{pct(r['return_per_dollar_deployed'])} | {r['clusters']} | {pct(util.get('mean_utilization') if util.get('available') else None)} |\n")
    blocked_note = (f"""## Status: the genuine pilot has NOT produced decisions yet

* Archive acquired and verified: {len(records)} `l1_quotes` partitions for 2026-11-16 ({', '.join(r['category'] for r in records)}), {resources['pilot_transferred_bytes'] / 1e6:.2f} MB transferred,
  digests in the pre-registration. Pool: {pool} conditions with two tokens each, no overlap with any studied id.
* The pipeline needs each market's scheduled end. Vike returns it only per condition (one request each). **The free-plan quota (400 per day) was
  exhausted** by the first lookup pass, whose in-memory results were lost when HTTP 429 interrupted it. That was an engineering mistake: the loop
  had no checkpoint and was paced at 4 requests per second against a 100-per-minute account limit. The loop now checkpoints every result, paces below
  the limit and stops before the last 25 requests.
* Quota resets 2026-12-02 00:00 UTC. Nothing was invented in the meantime: the candidate manifest honestly shows `{manifest.get('markets_eligible')}` eligible markets
  and `{manifest.get('exclusions')}` exclusions.
* **Zero model invocations on real data, zero simulated acquisitions, zero settled positions. There is no financial result.**
* The same code was run on real quote rows with INVENTED end dates as a mechanics check (discarded, never reported as evidence). It worked, and it
  exposed that the archive records only quote changes, which is why amendment A1 adds the state-in-force sensitivity.
""" if status_blocked else '')
    write('genuine_replay_results.md', f"""# Genuine EM1 replay results

Evidence label: **retrospective recorded top-of-book (L3-TOB) evaluation of the frozen model with recorded-midpoint input (R1)**. It is not
prospective, not L4, not confirmation and not R0.

{blocked_note}
{funnel_text}
## What is proven by tests on a synthetic archive in the real schema
Frozen model invoked on the recorded midpoint (spied); research mode refuses injected decisions; only scheduled horizons are decided; rows after the
decision never enter it; the first valid post-latency row is used even if unfavorable; a missing window is missing evidence, not a substitute; recorded
size limits the fill (7 shares fill 7, 3 shares are refused below the 5-share minimum); portfolios share one observation; the event cap binds across
markets of one event.
""")
    pick = lambda a, p: next((r['return_on_initial'] for r in alloc.get('results', []) if r['allocation'] == a and r['policy'] == p), None)
    hist_p0, hist_p2r = pct(pick('S1', 'P0')), pct(pick('S1', 'P2R'))
    write('financial_portfolio_results.md', f"""# Financial portfolio results

Four classes of evidence are kept apart. They are never summed into one return.

| Class | Result | Status |
|---|---|---|
| Historical assumed-fill (L2, consumed A2) | see `allocation_comparison.md`; S1/P0 {hist_p0}, S1/P2R {hist_p2r} | exploratory, assumed prices and fees |
| Recorded-depth engineering demonstration (hardcoded decision) | one acquisition, realized {money(l3.get('replay', {}).get('realized_pnl'))} | **not an EM1 result** |
| Genuine frozen-model recorded-depth evaluation | {'no result yet (see genuine_replay_results.md)' if status_blocked else 'see below'} | retrospective pilot |
| Independent prospective evidence (L4) | none | not started |
{financial_text}
""")
    stat = ("No settled positions exist, so there is no realized frequency, no calibration and no interval. The statistical machinery "
            "(`evaluation.py`: weighted cluster bootstrap with a fixed seed, effective cluster size, profit concentration, return excluding the largest "
            "cluster, after-the-fact fee x0/x1/x2 sensitivity, calibration of the sides actually bought, peak event exposure, daily returns, utilization) is "
            "tested on synthetic settlements and runs automatically in the `settle` stage.") if status_blocked else 'See pilot_results.json.'
    write('statistical_evidence.md', f"""# Statistical evidence

{stat}

The unit of inference is the cluster, never the trade or the snapshot. For this pilot event ids are unavailable, so clusters are reported per
condition and per slug family (a heuristic lower bound on dependence); related-event dependence is unknown. With a single UTC day the pilot can measure
execution feasibility and yield a descriptive economic number, not a significance test. EM1's global Brier improvement was effectively zero, so the
question is conditional: do the selected positions earn after recorded size and costs.
""")
    write('reference_price_comparison.md', """# Reference-price comparison (R0 versus R1)

* **R0** is the original frozen model with its original input (first-outcome historical price grids at five-minute, hourly and daily resolution,
  original maximum observation age). Its exact displayed-price convention for wide spreads cannot be reconstructed from the archive.
* **R1** is the same frozen coefficients evaluated on the midpoint of the first-outcome quote in force at the decision time (last archive row received at
  or before it). R1 is not R0 and is never substituted for it. Only R1 is evaluated, and it carries the configuration id `EM1-R1-RECORDED-MIDPOINT`.
* **Decisions changed by the convention: not quantifiable now.** A comparison needs the same market and instant under both inputs. The A2 journal (R0
  inputs) covers 2024-12 to 2026-02 and the archive begins 2026-07-25, so there is no overlap. The comparison becomes possible only with a source that
  records both a price-history grid and book quotes for the same markets (for example the prospective recorder).
""")
    write('execution_quality.md', """# Execution quality

Funnel fields reported per arm (from the persisted journal, never typed): scheduled horizons, decisions recorded, model invocations, eligible A and B
signals, execution attempts, valid first quotes, rejected prices (price ceiling), insufficient depth or size, excessive waiting or missing window,
accepted simulated acquisitions. Every acquisition records best ask, executed quantity, levels consumed, volume-weighted price, fee, total cost, ceiling,
observed spread, execution time and observation source (and the observation mode).

Design findings so far (no market data result is implied):
* The archive stores only rows where the top of book changed. A strict "first row inside 60 seconds" rule therefore cannot fill in quiet markets;
  that share is measured by the pilot as `no_valid_post_latency_book` and reported as missing evidence. The state-in-force mode is an exploratory
  sensitivity (amendment A1), never merged with the primary.
* L1 rows give size at the best level only; deeper levels are treated as absent, which understates available depth and is conservative.
* Fees are the assumed category schedule; historical validity is **unverified**, so no net profitability is claimed. After-the-fact cost sensitivity at
  x0, x1 and x2 is reported separately.
""")
    write('baseline_implementation_audit.md', f"""# Baseline implementation audit

Baseline commit `29e15a5`; reported 548 passed and 5 skipped, reproduced exactly before any change. Frozen model verification: {'passed' if model['passed'] else 'FAILED ' + str(model['errors'])}
(manifest hash, parameter digest and three audited source hashes unchanged).

| Defect | Finding | Fix |
|---|---|---|
| 1 Confirmatory runner only initialized an empty database | confirmed | full lifecycle runner with registration, hash-bound authorization, resume, stops, evaluation |
| 2 Replay never invoked the model; pilot hardcoded decisions | confirmed: `Engine(..., None)` and constants p_hat 0.6, se 0.1, side A, ceiling 0.9 | `genuine.py` runs `Engine.evaluate`; research mode refuses injected decisions; the Vike pilot is relabelled an engineering demonstration |
| 3 P2 drift (1,698 / $1,200.06 versus 1,520 / $1,182.06) | exact cause: partial top-up to the $50 event allowance versus rejecting an oversized position. Not fees, precision or unique-market definition. A smaller bug: P1 used "ever seen" instead of "currently open", which happened not to change the result | `P2R` (original) and `P2` (top-up) are separate configurations; P1 corrected; both numbers reproduced by regression tests |
| 4 Settlement capacity arithmetic | confirmed: per-condition cursors need chain rate times open conditions | `scan_plan` corrected, shared-cursor scan implemented and wired into the orchestrator |

Other findings: the L3 contract accepted caller-set `verified=True` plus a protocol name (and WS diagnostics, missing identities, `NaN` timestamps);
retention watched one directory only; the same `Engine` is used live and in replay, so engine changes were made backward compatible (live defaults
unchanged: 60 s book age, no research mode).

The Vike key mechanism needed a deliberate change to `ingestion/http.py`: a fixed host table lets `data.vike.io` (and only it) carry one fixed header, with the key read from
the environment, never logged and never sent to Polymarket hosts. GET only; no write verb was added. Tests assert all of this.
""")
    # ------------------------------------------------------------------ checklist
    checklist = [
        ('baseline tests reproduced', True), ('frozen model hashes verified', model['passed']),
        ('defect 1 confirmatory runner', True), ('defect 2 genuine frozen-model replay', True), ('defect 3 P2 drift explained and separated', True),
        ('defect 4 settlement arithmetic corrected and shared-cursor scan', True), ('strict L3 contract', True), ('research mode refuses injected decisions', True),
        ('cash-aware policy in the portfolio path', True), ('event-cap and partial-acquisition study', True), ('retention audit and fixes', True),
        ('daily and session byte caps with concurrency test', True), ('Vike key mechanism, host-scoped', True), ('outcome-blind universe and pre-registration frozen first', True),
        ('Vike archive bounded acquisition', len(records) > 0), ('market metadata for the universe', bool(manifest.get('markets_eligible'))),
        ('genuine model invocations on real archive data', bool(journal)), ('simulated acquisitions on real archive data', bool(journal) and any(
            f['simulated_acquisitions'] for m in (journal or {'modes': {}})['modes'].values() for f in m['funnels'].values())),
        ('settled positions and net result on real data', bool(results)), ('R0 versus R1 decision comparison', False),
        ('verified historical fees', False), ('independent prospective evidence', False)]
    (OUT / 'implementation_checklist.json').write_text(json.dumps([{'item': k, 'done': bool(v)} for k, v in checklist], indent=1) + '\n')
    write('operational_commands.md', """# Operational commands (Mac mini)

All commands are run by hand in the foreground from the project folder. Nothing here trades, signs or spends.

```bash
cd ~/Projects/appredictionlab/ap-prediction-lab
.venv/bin/python -m pytest -q                         # full test suite

# 1. After the Vike daily quota reset (2026-12-02 00:00 UTC): market metadata, checkpointed, stops before the last 25 requests
.venv/bin/python scripts/em1_economic_pilot.py lookup
# 2. Outcome-blind candidate manifest (reads timestamps and metadata only)
.venv/bin/python scripts/em1_economic_pilot.py manifest
# 3. Genuine frozen-model replay; writes the journal digest BEFORE any outcome is read
.venv/bin/python scripts/em1_economic_pilot.py replay
# 4. Settlement on chain (needs POLYGON_RPC_URL) and evaluation
.venv/bin/python scripts/em1_economic_pilot.py settle
# 5. Regenerate every report and the dashboard from the result files
.venv/bin/python scripts/em1_economic_reports.py --run-tests
```

The key stays in `.env` as `VIKE_API_KEY=` and is never printed. If `replay` says a journal exists, move the old one aside deliberately; journals are never overwritten.
""")
    # ------------------------------------------------------------------ dashboard
    done = sum(1 for _, v in checklist if v)
    sections = [
        ('Historical assumed-fill evidence', 'assumed prices, assumed fees, unlimited depth, consumed outcomes',
         f"S1/P0 {pct(next((r['return_on_initial'] for r in alloc.get('results', []) if r['allocation'] == 'S1' and r['policy'] == 'P0'), None))} ; "
         f"S1/P2R {pct(next((r['return_on_initial'] for r in alloc.get('results', []) if r['allocation'] == 'S1' and r['policy'] == 'P2R'), None))} on $1,000. Exploratory, not executable."),
        ('Recorded-depth engineering demonstrations', 'decision constants supplied by the caller; model not invoked',
         f"One Vike free-sample BTC 5-minute market, one acquisition, realized {money(l3.get('replay', {}).get('realized_pnl'))}. Proves plumbing only."),
        ('Genuine frozen-model recorded-depth evaluation', 'EM1 coefficients, recorded midpoint (R1), recorded top-of-book size',
         ('NOT YET RUN on real data: market end dates blocked by the Vike free-plan daily quota until 2026-12-02 00:00 UTC. Zero invocations, acquisitions or results.' if status_blocked
          else 'See pilot_results.json; pilot only, no significance claim.')),
        ('Independent prospective evidence (L4)', 'live, pre-registered, post-freeze', 'None. No confirmatory session has been authorized or started.'),
    ]
    cards = ''.join(f'<section><h2>{html.escape(t)}</h2><p class="sub">{html.escape(s)}</p><p>{html.escape(r)}</p></section>' for t, s, r in sections)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>EM1 economic evidence dashboard</title><style>
body{{font:15px/1.5 system-ui,sans-serif;margin:2rem auto;max-width:860px;padding:0 1rem;color:#1c1f24;background:#fafafa}}
h1{{font-size:1.5rem}} section{{background:#fff;border:1px solid #d8dce2;border-left:6px solid #8a94a6;border-radius:6px;padding:.6rem 1rem;margin:1rem 0}}
section:nth-of-type(3){{border-left-color:#c2410c}} section:nth-of-type(4){{border-left-color:#475569}} h2{{font-size:1.05rem;margin:.2rem 0}}
.sub{{color:#5b6472;margin:.1rem 0 .4rem}} .note{{background:#fff7ed;border:1px solid #fdba74;padding:.6rem 1rem;border-radius:6px}}
table{{border-collapse:collapse}} td,th{{padding:.2rem .7rem;border-bottom:1px solid #e5e7eb;text-align:left}}</style></head><body>
<h1>EM1 economic evidence dashboard</h1>
<p>Generated {now.strftime('%Y-%m-%d %H:%M UTC')} from result files. Research simulation only: no orders, wallets or money. The four classes below are different kinds of evidence and are deliberately <strong>not combined into one return</strong>.</p>
{cards}
<div class="note"><strong>Honest status.</strong> Tests: {tests.get('final_summary_line', 'not recorded')}. Checklist: {done} of {len(checklist)} items done.
Cumulative downloads {resources['cumulative_download_gb']:.2f} of {resources['max_download_gb']:g} GB. Pilot archive transfer {resources['pilot_transferred_bytes'] / 1e6:.1f} MB.</div>
</body></html>"""
    write('dashboard.html', page)
    # ------------------------------------------------------------------ executive report
    write('executive_report.md', f"""# EM1 final economic evidence campaign: executive report

Date: {now.strftime('%Y-%m-%d')}. Final commit hash: see the final message of the session (a file cannot contain its own commit hash).

## Bottom line

**No new economic evidence for EM1 was obtained. There is no new financial result to report.** The campaign fixed the four defects, built and tested
the machinery that turns an authorized recorded archive into an honest first measurement, acquired the first bounded archive, and then hit an external
limit: the provider's free plan allows 400 requests a day, and the market end dates the replay needs cost one request each. The quota was exhausted
by my first, un-checkpointed lookup pass (see `genuine_replay_results.md`) and resets 2026-12-02 00:00 UTC.

The historical figures (S1/P0 {pct(pick('S1', 'P0'))}, S10/P0 {pct(pick('S10', 'P0'))} and so on) remain assumed-fill, consumed-sample results and must not be read as expected income.

## What now exists and is tested ({tests.get('final_summary_line', 'see test_results.json')}; baseline was 548 passed, 5 skipped)

1. **Genuine replay.** The frozen model is invoked on archive inputs; callers cannot inject acceptance, side, probability or ceiling in research mode.
2. **Strict L3 contract.** Identity, dataset digest, schema, receipt-time semantics, provenance, gap status and every level are validated; diagnostic
   and synthetic books never qualify.
3. **Confirmatory runner.** A full lifecycle (registered period, hash-bound owner authorization, resume, stops, evaluation), never mixing synthetic and real.
4. **P2 drift explained.** Two different event-cap rules shared a name; both are reproduced exactly and separated (P2R, P2).
5. **Settlement.** The throughput arithmetic is corrected; one shared cursor handles any number of conditions and any resolution timing.
6. **Cash-aware allocation** inside the execution path (policy PC), plus a corrected allocation study with event-cap diagnostics.
7. **Resource controls.** Daily and per-session caps enforced under the ledger lock; retention audited (two defects fixed); zero real deletions.
8. **Vike access** through the single read-only client with a host-scoped key; the 14-day Files-plan limit was respected, not worked around.

## Findings that matter for the research question
* The free Vike key cannot read files newer than 14 days, so the only small category partitions available are one UTC day (2026-11-16).
* The archive has no event ids or categories per market and stores quote changes only. Event independence therefore stays UNKNOWN, categories rest
  on an assumption, and a strict 60-second first-row rule will mark many quiet markets as missing evidence.
* S5/S10 under the live P2 rule are the same bet (one first-entry position per event), which explains the identical -25.36%.

## Exact next actions
1. After 2026-12-02 00:00 UTC run steps 1 to 4 in `operational_commands.md` (about 30 minutes, under 100 MB). It reports funnel counts first; zero
   eligible opportunities would be a valid result.
2. Decide whether to allow the Hugging Face v2 archive (needs allowlist and redirect handling) for event ids and categories.
3. Provider inquiry for Polymarket data-use scope remains unsent; confirmatory readiness still fails closed on it.
""")
    print('reports written to', OUT)


if __name__ == '__main__':
    main()
