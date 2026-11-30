"""Command line interface: python -m appl <command>"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time

from . import __version__
from .config import Config, load


def say(msg="") -> None:
    print(msg, flush=True)


def cmd_doctor(cfg: Config, args) -> int:
    ok = True
    say(f"appl {__version__}, Python {platform.python_version()} on {platform.system()} {platform.machine()}")
    if sys.version_info < (3, 11):
        say("FAIL: Python 3.11 or newer is required")
        ok = False
    for mod in ("polars", "pyarrow", "numpy", "scipy", "sklearn", "lightgbm", "httpx", "pydantic", "yaml",
                "plotly"):
        try:
            m = __import__(mod)
            say(f"  ok   {mod} {getattr(m, '__version__', '')}")
        except Exception as e:  # noqa: BLE001
            say(f"  FAIL {mod}: {e}")
            ok = False
    say(f"execution mode: {cfg.execution.mode} (only a simulated executor exists)")
    free = shutil.disk_usage(cfg.root).free / 1e9
    from .ingestion.storage import dir_size_bytes
    used = dir_size_bytes(cfg.path("data")) / 1e9 if cfg.path("data").exists() else 0.0
    say(f"disk free {free:.1f} GB; project data {used:.2f} GB of {cfg.budgets.max_storage_gb} GB budget")
    ok &= used <= cfg.budgets.max_storage_gb
    for name in ("marketlens", "polymarket"):
        present = cfg.path("data", "processed", name, "markets.parquet").exists()
        say(f"dataset {name}: {'present' if present else 'not ingested'}")
    say("OK" if ok else "PROBLEMS FOUND")
    return 0 if ok else 1


def cmd_audit_sources(cfg: Config, args) -> int:
    """One minimal request to each allowlisted official endpoint. No retries around refusals."""
    from .ingestion.http import ReadOnlyClient
    spec = cfg.sources["polymarket_public"]
    probes = {"gamma": (f"{spec['gamma']}/markets", {"limit": 1}),
              "data_v2": (f"{spec['data']}/v2/trades", {"limit": 1}),
              "clob_time": (f"{spec['clob']}/time", None)}
    client = ReadOnlyClient(1, max_retries=0)
    results = {}
    for name, (url, params) in probes.items():
        try:
            client.get_json(url, params)
            results[name] = {"reachable": True}
        except Exception as e:  # noqa: BLE001
            results[name] = {"reachable": False, "error": f"{type(e).__name__}: {e}"[:200]}
        say(f"  {name}: {results[name]}")
    out = cfg.path("reports", "source_reachability.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"checked_unix": int(time.time()), "results": results}, indent=2))
    say("Documented details for every source: docs/source_audit.md")
    return 0


def _marketlens_full(cfg: Config) -> None:
    from .ingestion import marketlens as ing
    from .normalization.marketlens import normalize
    from .validation import dataset
    from .validation.splits import build_split_manifest
    processed = cfg.path("data", "processed", "marketlens")
    if (processed / "splits.parquet").exists():
        say("  marketlens already ingested and normalized (checkpoint)")
        return
    r = ing.ingest(cfg)
    if not r["all_match"]:
        raise SystemExit("reconciliation against the publisher manifest failed: stopping")
    normalize(ing.raw_dir(cfg), processed, progress=say)
    build_split_manifest(cfg, processed, dataset.protected_dir(cfg, "marketlens"),
                         dataset.manifest_path(cfg, "marketlens"))


def cmd_ingest(cfg: Config, args) -> int:
    if args.source == "marketlens":
        _marketlens_full(cfg)
        if args.profile == "smoke":
            import polars as pl
            from .ingestion import marketlens as ing
            from .normalization.marketlens import normalize
            from .validation import dataset
            from .validation.splits import build_split_manifest
            main = cfg.path("data", "processed", "marketlens")
            # Drawn only from main DEVELOPMENT markets, so a smoke run can never reveal holdout outcomes.
            dev = pl.read_parquet(main / "splits.parquet").filter(pl.col("split") == "development")["market_id"]
            busy = (pl.concat([pl.read_parquet(p, columns=["market_id"]) for p in sorted(main.glob("orders_*.parquet"))])
                    ["market_id"].unique())
            pool = [m for m in dev.to_list() if m in set(busy.to_list())]
            pick = sorted(pool, key=lambda m: hashlib.sha256(f"{cfg.seed}:{m}".encode()).hexdigest())[:100]
            out = cfg.path("data", "processed", "marketlens_smoke")
            normalize(ing.raw_dir(cfg), out, set(pick), progress=say)
            build_split_manifest(cfg, out, dataset.protected_dir(cfg, "marketlens_smoke"),
                                 dataset.manifest_path(cfg, "marketlens_smoke"))
            say(f"  smoke dataset: {len(pick)} markets in {out}")
    else:
        from .ingestion import polymarket as api
        from .ingestion.http import AccessRefused
        from .normalization.polymarket import normalize
        from .validation import dataset
        from .validation.splits import build_split_manifest
        from .ingestion.storage import BudgetExceeded
        say("Downloading public data (read-only). Progress prints every 5 seconds. Ctrl-C is safe: "
            "run the same command again to resume.")
        try:
            raw = api.ingest(cfg, args.profile, progress=say)
        except AccessRefused as e:
            say(f"Access refused: {e}\nStopping. Do not route around this.")
            return 2
        except (BudgetExceeded, api.RuntimeBudgetExceeded) as e:
            say(f"Stopped by a budget: {e}")
            return 3
        except KeyboardInterrupt:
            say("Interrupted. Everything downloaded so far is saved. Run the same command to resume.")
            return 130
        name = raw.name
        out = cfg.path("data", "processed", name)
        normalize(raw, out, progress=say)
        build_split_manifest(cfg, out, dataset.protected_dir(cfg, name), dataset.manifest_path(cfg, name))
    return 0


def cmd_ingest_priceset(cfg: Config, args) -> int:
    """Dataset A (V2): listing by (tag, day) then price history. Foreground, resumable, byte-budgeted."""
    from .ingestion import priceset
    from .ingestion.http import AccessRefused
    from .ingestion.storage import BudgetExceeded
    say("Dataset A download (read-only GET). Progress prints every 5 seconds. Ctrl-C is safe: run again to resume.")
    try:
        priceset.ingest(cfg, progress=say, phases=tuple(args.phases.split(",")))
    except AccessRefused as e:
        say(f"Access refused: {e}\nStopping. Do not route around this.")
        return 2
    except (BudgetExceeded, priceset.RuntimeStop) as e:
        say(f"Stopped: {e}")
        return 3
    except KeyboardInterrupt:
        say("Interrupted. Everything downloaded so far is saved. Run the same command to resume.")
        return 130
    return 0


def cmd_ingest_walletset(cfg: Config, args) -> int:
    """Dataset B (V2): taker-side trades for a hash-ranked, quota-limited market sample."""
    from .ingestion import polymarket as pm
    from .ingestion import walletset
    from .ingestion.http import AccessRefused
    from .ingestion.storage import BudgetExceeded
    say("Dataset B download (read-only GET). Ctrl-C is safe: run again to resume.")
    try:
        say(json.dumps(walletset.ingest(cfg, progress=say)))
    except AccessRefused as e:
        say(f"Access refused: {e}\nStopping. Do not route around this.")
        return 2
    except (BudgetExceeded, pm.RuntimeBudgetExceeded) as e:
        say(f"Stopped: {e}")
        return 3
    except KeyboardInterrupt:
        say("Interrupted. Everything downloaded so far is saved. Run the same command to resume.")
        return 130
    return 0


def cmd_build_priceset(cfg: Config, args) -> int:
    from .calibration import observations
    from .priceset import build
    build.build(cfg, say)
    observations.build_all(cfg, say)
    return 0


def cmd_run_calibration(cfg: Config, args) -> int:
    from .calibration import run
    say("Calibration campaign (families C1 to C5) on development and validation only. The final period is not loaded.")
    c = run.Campaign(cfg, B=args.resamples)
    result = c.run()
    run.save(cfg, result)
    ex = [r for r in result["records"] if r["status"] == "executed"]
    say(f"{len(result['records'])} experiments registered, {len(ex)} with enough clusters")
    say(f"candidates after development screen: {len(result['candidates'])}; "
        f"passing validation too: {len(result['frozen_candidates_passing_both'])}")
    return 0


def cmd_run_v2(cfg: Config, args) -> int:
    """Wallet, management, consistency and model families on datasets A and B, then the global correction."""
    from . import v2
    from .wallets import dataset_b
    steps = args.steps.split(",")
    st = None
    if "build-wallets" in steps:
        dataset_b.build(cfg, say)
    if "wallet" in steps or "management" in steps or "models" in steps:
        from .validation.wallet_outcomes import load as load_outcomes
        st, res = v2.wallet_study(cfg, B=args.resamples) if "wallet" in steps else (None, None)
        if "wallet" in steps:
            say(f"wallet families: {len(res['records'])} experiments registered")
    if "consistency" in steps:
        r = v2.consistency(cfg, B=args.resamples)
        say(f"consistency: {len(r['records'])} experiments registered")
    if st is None and ("management" in steps or "models" in steps):
        raise SystemExit("management and models need the wallet step in the same run")
    if "management" in steps:
        r = v2.management(cfg, st)
        say(f"management: {len(r['records'])} experiments registered")
    if "models" in steps:
        r = v2.models(cfg, st, B=args.resamples)
        say(f"models: {len(r.get('records', []))} experiments registered")
    if "finalize" in steps:
        f = v2.finalize(cfg)
        say(f"finalized: {f['n_registered']} experiments; holdout: {f['holdout']['status']}")
    return 0


def cmd_report_v2(cfg: Config, args) -> int:
    from .reporting import report_v2
    say(f"wrote {report_v2.build(cfg)}")
    return 0


def _name(args) -> str:
    return getattr(args, "dataset", None) or "marketlens"


def cmd_validate_data(cfg: Config, args) -> int:
    from .data_quality.checks import run
    q = run(cfg.path("data", "processed", _name(args)), cfg.path("reports") if _name(args) == "marketlens"
            else cfg.path("reports", _name(args)))
    say(json.dumps({k: v for k, v in q.items() if k != "by_chapter"}, indent=2))
    say(f"Gate A (data integrity): {'PASS' if q['passes_gate_a'] else 'FAIL'}")
    if _name(args) == "marketlens":
        from .data_quality.reconcile import run as reconcile
        r = reconcile(cfg)
        say(f"reconciliation: {json.dumps(r)}")
        if r["raw_vs_processed"]["mismatching_markets"]:
            return 1
    return 0 if q["passes_gate_a"] else 1


def cmd_build_features(cfg: Config, args) -> int:
    from .validation import dataset
    ds = dataset.build(cfg, _name(args), progress=say)
    say(f"features: {ds.features.height:,} rows x {ds.features.width} columns, version {ds.feature_version}")
    return 0


def _campaign(cfg: Config, name: str):
    from .audit import auditor
    from .validation import dataset, runner
    if name == "polymarket_smoke":
        raise SystemExit("polymarket_smoke is for pipeline checks only: its date window overlaps the research "
                         "holdout, so experiments are not run on it.")
    ds = dataset.build(cfg, name, progress=say)
    camp = runner.Campaign(cfg, ds, progress=say)
    result = camp.run()
    return camp, result, auditor, runner


def cmd_run_experiments(cfg: Config, args) -> int:
    from .backtesting.viability import simulate
    from .data_quality.checks import run as quality
    name = _name(args)
    processed = cfg.path("data", "processed", name)
    if not (processed / "market_quality.parquet").exists():
        quality(processed, cfg.path("reports") if name == "marketlens" else cfg.path("reports", name))
    camp, result, auditor, runner = _campaign(cfg, name)
    say("independent audit (runs BEFORE any holdout access) ...")
    audit = auditor.run(camp, result)
    result["holdout"] = camp.final_holdout(result["experiments"], result["run_id"])
    audit["questions"] = auditor.questions(audit["checks"], result, audit["robustness"])
    result["audit"] = audit
    say("portfolio simulations ...")
    from .reporting.summary import summarize
    s = summarize(cfg, runner.clean(result))
    show = {"S03-PRIMARY": "Pre-registered primary hypothesis (chosen before any result)."}
    if s["best_dev"] and s["best_dev"]["experiment_id"] in camp.signals:
        show[s["best_dev"]["experiment_id"]] = ("Best development net edge. SELECTED AFTER LOOKING at development: "
                                                "its development column is optimistic by construction.")
    result["portfolio"] = simulate(camp, show)
    runner.save(cfg, result)
    say(f"statuses: {s['status_counts']}")
    say(f"holdout: {result['holdout']['status']}")
    say(f"audit checks: {'all passed' if audit['all_passed'] else 'FAILURES: results marked INVALID_DATA'}")
    say(f"conclusion: {s['decision']}. {s['decision_text']}")
    return 0 if audit["all_passed"] else 1


def cmd_audit_results(cfg: Config, args) -> int:
    """Recompute the campaign and the audit from data, then compare with the saved numbers.
    Writes nothing to the registry and never opens the holdout."""
    from .reporting.summary import load_campaign
    name = _name(args)
    saved = load_campaign(cfg, name)
    camp, result, auditor, runner = _campaign(cfg, name)
    audit = auditor.run(camp, result)
    fresh = {e["experiment_id"]: e for e in runner.clean(result)["experiments"]}
    diffs = []
    for e in saved["experiments"]:
        f = fresh.get(e["experiment_id"])
        if f is None:
            diffs.append(f"{e['experiment_id']}: missing")
            continue
        for split in ("development", "validation"):
            for metric in ("gross", "net"):
                a = ((e["results"].get(split) or {}).get(metric) or {}).get("mean")
                b = ((f["results"].get(split) or {}).get(metric) or {}).get("mean")
                if (a is None) != (b is None) or (a is not None and abs(a - b) > 1e-9):
                    diffs.append(f"{e['experiment_id']} {split} {metric}: saved {a} recomputed {b}")
    for k in audit["checks"]:
        say(f"  {'PASS' if k['passed'] else 'FAIL'}  {k['check']}")
    say(f"reproducibility: {len(saved['experiments'])} experiments compared, {len(diffs)} differences")
    for d in diffs[:20]:
        say(f"  {d}")
    out = {"saved_run_id": saved["run_id"], "checks": runner.clean(audit["checks"]),
           "experiments_compared": len(saved["experiments"]), "differences": diffs}
    suffix = "" if name == "marketlens" else f"_{name}"
    cfg.path("reports").mkdir(parents=True, exist_ok=True)
    cfg.path("reports", f"audit_rerun{suffix}.json").write_text(json.dumps(out, indent=2))
    return 0 if audit["all_passed"] and not diffs else 1


def cmd_generate_report(cfg: Config, args) -> int:
    from .reporting import dashboard, report
    cfg.path("reports").mkdir(parents=True, exist_ok=True)
    say(f"wrote {report.build(cfg, _name(args))}")
    say(f"wrote {dashboard.build(cfg, _name(args))}  (open it in a browser)")
    return 0


def cmd_calibrate(cfg: Config, args) -> int:
    from .synthetic.calibration import run
    run(cfg, null_seeds=args.null_seeds, effect_seeds=args.effect_seeds)
    say("wrote reports/synthetic_calibration.json")
    return 0


def cmd_paper(cfg: Config, args) -> int:
    from .paper_trading import observer
    if args.stop:
        d = cfg.path("data", "paper")
        d.mkdir(parents=True, exist_ok=True)
        (d / "STOP").touch()
        say("stop requested: a running observer will exit after its current cycle")
        return 0
    if args.dry_run:
        from .validation import dataset
        ds = dataset.build(cfg, "marketlens", progress=say)
        observer.replay(cfg, ds, cfg.path("data", "paper", "replay_ledger.jsonl"), progress=say)
        return 0
    if args.live:
        if not args.confirm_access_permitted:
            say("Live observation reads Polymarket's public international endpoints. The build did not retrieve "
                "the terms of use. Read them and the geographic restrictions yourself. If read-only access is "
                "permitted for you, add --confirm-access-permitted. This never places orders.")
            return 2
        observer.live(cfg, cfg.path("data", "paper", "live_ledger.jsonl"), args.minutes, args.markets,
                      args.poll_seconds, progress=say)
        return 0
    say("choose --dry-run, --live or --stop")
    return 2


def cmd_research_all(cfg: Config, args) -> int:
    """Whole pipeline, resumable. Finished stages are skipped."""
    t0 = time.time()
    say("[1/6] doctor")
    if cmd_doctor(cfg, args):
        return 1
    say("[2/6] ingest + normalize")
    _marketlens_full(cfg)
    say("[3/6] validate data")
    if cmd_validate_data(cfg, args):
        say("data integrity gate failed: stopping")
        return 1
    say("[4/6] features")
    cmd_build_features(cfg, args)
    say("[5/6] experiments + audit")
    from .validation import dataset
    result_file = cfg.path("experiments", "results", "campaign.json")
    skip = False
    if result_file.exists() and not args.force:
        saved = json.loads(result_file.read_text())
        ds = dataset.build(cfg, "marketlens", progress=say)
        skip = (saved["config_hash"] == cfg.config_hash() and saved["feature_version"] == ds.feature_version)
    if skip:
        say("  campaign already computed for this data, features and config (use --force to rerun)")
    elif cmd_run_experiments(cfg, args):
        return 1
    say("[6/6] report")
    cmd_generate_report(cfg, args)
    minutes = (time.time() - t0) / 60
    say(f"done in {minutes:.1f} minutes")
    return 0


def cmd_v3_collect(cfg, args) -> int:
    """Dataset D: bounded foreground REST polling of public order books. Started by hand, stops by itself."""
    import json as _j
    from .collectors import book_poller as B
    from .ingestion.http import ReadOnlyClient
    client = ReadOnlyClient(args.rps)
    out = cfg.path("data", "prospective")
    out.mkdir(parents=True, exist_ok=True)
    label = args.label or time.strftime("run_%Y%m%dT%H%M%SZ", time.gmtime())
    toks = B.select_tokens(client, cfg.seed, per_band=args.per_band)
    (out / f"tokens_{label}.json").write_text(_j.dumps(toks))
    print(f"{len(toks)} tokens selected; polling every {args.interval}s for {args.minutes} minutes. Ctrl-C stops safely.")
    res = B.Collector(client, out, interval_s=args.interval, max_bytes=int(args.max_mb * 1e6)).run(toks, args.minutes, label, progress=print)
    print(_j.dumps(res)[:800])
    return 0


def cmd_chain_check(cfg, args) -> int:
    """Read the latest Polygon block number through the read-only RPC client (POLYGON_RPC_URL)."""
    from .ingestion import rpc
    try:
        c = rpc.RpcClient()
    except rpc.RpcNotConfigured as e:
        print(str(e), "See docs/polygon_rpc_setup.md")
        return 1
    print("endpoint", c.label, "latest block", int(c.call("eth_blockNumber"), 16))
    return 0


def cmd_v31_probes(cfg, args) -> int:
    """V3.1 bounded live probes (GET only, about 11 MB). Writes data/derived/v31/probes.json."""
    from .v31 import probes
    out = probes.run_probes(cfg)
    print(f"{len(out['probes'])} probes, {out['bytes'] / 1e6:.1f} MB, {out['requests']} requests")
    return 0


def cmd_v31_orderbook(cfg, args) -> int:
    """V3.1 descriptive order-book quality sample (stratified, both outcome tokens). A fresh pool costs about 55 MB; --reuse re-reads the same
    markets at another time of day for about 3 MB."""
    from .v31 import orderbook
    if args.reuse:
        an = orderbook.rerun_saved(cfg, args.reuse, args.label)
    else:
        an = orderbook.run_sample(cfg, args.label, max_mb=args.max_mb)
    print(json.dumps({k: an[k] for k in ("label", "n_markets_sampled", "bytes", "requests")}))
    return 0


def cmd_v31_chain(cfg, args) -> int:
    """V3.1 bounded on-chain reconciliation. Needs POLYGON_RPC_URL (see docs/polygon_rpc_setup.md). Stops at the first refusal."""
    import os as _os
    from .ingestion import rpc
    from .ingestion.storage import DownloadLedger
    from .v31 import chain_campaign as C
    try:
        client = rpc.RpcClient(requests_per_second=args.rps, max_download_bytes=int(args.max_mb * 1e6))
    except rpc.RpcNotConfigured as e:
        print(str(e), "See docs/polygon_rpc_setup.md")
        return 1
    sample = C.build_sample(cfg, n_target=args.n)
    out = C.run_campaign(cfg, client, sample, max_calls=args.max_calls)
    DownloadLedger(cfg.path("data", "download_ledger.json")).add("V3.1 chain campaign", client.bytes_downloaded, f"rpc calls={client.requests_made}; endpoint={client.label}")
    d = cfg.path("data", "derived", "v31")
    d.mkdir(parents=True, exist_ok=True)
    (d / "chain_reconciliation.json").write_text(json.dumps(out))
    print(json.dumps({k: v for k, v in out.items() if k != "all_results"}, indent=1))
    return 0


def cmd_market_ws(cfg, args) -> int:
    import asyncio
    from .ingestion.ws import collect
    result = asyncio.run(collect(cfg, args.tokens, args.minutes, int(args.max_mb * 1e6), resume=args.resume))
    print(json.dumps(result, indent=2))
    return 0


def cmd_v31_report(cfg, args) -> int:
    """Rebuild reports/v3_1_quality/ from stored results (offline)."""
    from .v31 import reports
    reports.build(cfg)
    print("reports/v3_1_quality written")
    return 0


def cmd_em1_paper(cfg, args) -> int:
    from .em1_paper.orchestrator import run
    from .em1_paper.access import DiagnosticAccessUnverified
    try:
        return run(cfg, args)
    except DiagnosticAccessUnverified as exc:
        say(str(exc))
        return 2
    except KeyboardInterrupt:
        say('EM1 diagnostic interrupted; state and downloaded-byte ledger were saved.')
        return 130


def cmd_em1_readiness(cfg, args) -> int:
    from .em1_paper.readiness import check_readiness
    result=check_readiness(cfg.root)
    print(json.dumps(result,indent=2))
    return 0 if result['ready'] else 2


def cmd_em1_status(cfg, args) -> int:
    from .em1_paper.status import inspect_state
    from .em1_paper.orchestrator import render_dashboard
    result=inspect_state(args.state)
    if args.dashboard:
        from pathlib import Path
        Path(args.dashboard).write_text(render_dashboard(result))
    print(json.dumps(result,indent=2))
    return 0


def cmd_em1_audit(cfg, args) -> int:
    from .em1_paper.accounting_audit import inspect_accounting
    result=inspect_accounting(args.state)
    print(json.dumps(result,indent=2))
    return 0 if result['passed'] else 2


def cmd_em1_geoblock(cfg, args) -> int:
    from .em1_paper.access import check_geoblock
    print(json.dumps(check_geoblock(cfg),indent=2))
    return 0


def cmd_em1_retention(cfg, args) -> int:
    from .em1_paper.retention import apply_retention, plan_retention
    days = args.days
    if days is None:
        days = cfg.resource_profile.get("temporary_raw_retention_days") or 30
    plan = plan_retention(cfg.root, days=days)
    if not args.apply:
        say(json.dumps(plan, indent=2, sort_keys=True))
        return 0
    result = apply_retention(cfg.root, plan)
    say(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "applied" else 2


def cmd_em1_resources(cfg, args) -> int:
    from .em1_paper.resources import estimate_acquisition, usage
    if args.activate:
        record = cfg.activate_resource_profile(args.activate, confirm=args.confirm)
        say(json.dumps(record, indent=2, sort_keys=True))
        return 0
    if args.estimate_download_gb is not None or args.estimate_storage_gb is not None:
        result = estimate_acquisition(cfg, args.estimate_download_gb or 0,
                                      args.estimate_storage_gb or 0, purpose=args.purpose or "")
        say(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["allowed"] else 2
    say(json.dumps(usage(cfg), indent=2, sort_keys=True))
    return 0


def cmd_em1_confirmatory(cfg, args) -> int:
    from .em1_paper.confirmatory import preflight, run
    if args.preflight:
        say(json.dumps(preflight(cfg.root, args.registration), indent=2, sort_keys=True, default=str))
        return 0
    arms = args.arms.split(",") if args.arms else None
    result = run(cfg, args.registration, state_path=args.state, arms=arms,
                 initial_capital=args.initial_capital, authorize=args.authorize)
    say(json.dumps(result, indent=2, sort_keys=True))
    return 0


def cmd_em1_allocate(cfg, args) -> int:
    from .em1_paper.allocation import cash_aware_plan
    import json as _json
    from pathlib import Path
    candidates = [_json.loads(line) for line in Path(args.input).read_text().splitlines() if line.strip()]
    result = cash_aware_plan(candidates, cash=args.cash, initial_capital=args.initial_capital,
                             max_position_fraction=args.max_position_fraction,
                             event_cap_fraction=args.event_cap_fraction,
                             one_per_market=not args.allow_same_market,
                             min_shares=args.min_shares)
    say(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return 0


def cmd_em1_replay(cfg, args) -> int:
    from .em1_paper.replay import load_events, replay
    arms = args.arms.split(",") if args.arms else None
    result = replay(load_events(args.input), arms=arms, initial_capital=args.initial_capital,
                    evidence=args.evidence)
    text = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.output:
        from pathlib import Path
        Path(args.output).write_text(text)
    print(text, end="")
    return 0


def cmd_em1_reproducibility(cfg, args) -> int:
    from .em1_paper.reproducibility import build_snapshot
    result=build_snapshot(cfg.root)
    text=json.dumps(result,indent=2,sort_keys=True)+'\n'
    if args.output:
        from pathlib import Path
        Path(args.output).write_text(text)
    print(text,end='')
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="appl", description="AP Prediction Lab (research and simulation only)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, dataset_arg=False):
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        if dataset_arg:
            p.add_argument("--dataset", default="marketlens")
        return p

    add("doctor", cmd_doctor)
    add("em1-readiness", cmd_em1_readiness)
    add("em1-geoblock", cmd_em1_geoblock)
    p = add("em1-retention", cmd_em1_retention)
    p.add_argument("--days", type=int, default=None)
    p.add_argument("--apply", action="store_true", help="perform staged removal/compression after integrity checks")
    p = add("em1-resources", cmd_em1_resources)
    p.add_argument("--activate", choices=["baseline", "research"])
    p.add_argument("--confirm", action="store_true", help="required for profile activation")
    p.add_argument("--estimate-download-gb", type=float)
    p.add_argument("--estimate-storage-gb", type=float)
    p.add_argument("--purpose", default=None)
    p = add("em1-confirmatory", cmd_em1_confirmatory)
    p.add_argument("--registration", required=True)
    p.add_argument("--preflight", action="store_true")
    p.add_argument("--state")
    p.add_argument("--arms", default=None)
    p.add_argument("--initial-capital", type=float, default=1000.)
    p.add_argument("--authorize", action="store_true")
    p = add("em1-allocate", cmd_em1_allocate)
    p.add_argument("--input", required=True, help="JSONL candidate decisions")
    p.add_argument("--cash", type=float, default=1000.)
    p.add_argument("--initial-capital", type=float, default=1000.)
    p.add_argument("--max-position-fraction", type=float, default=.10)
    p.add_argument("--event-cap-fraction", type=float, default=.05)
    p.add_argument("--min-shares", type=int, default=5)
    p.add_argument("--allow-same-market", action="store_true")
    p = add("em1-replay", cmd_em1_replay)
    p.add_argument("--input", required=True, help="JSONL event stream")
    p.add_argument("--output")
    p.add_argument("--arms", default=None, help="comma-separated arm names")
    p.add_argument("--initial-capital", type=float, default=1000.)
    p.add_argument("--evidence", choices=["L2", "L3"], default="L2")
    p = add("em1-reproducibility", cmd_em1_reproducibility)
    p.add_argument("--output")
    p = add("em1-status", cmd_em1_status)
    p.add_argument("--state", required=True)
    p.add_argument("--dashboard")
    p = add("em1-audit", cmd_em1_audit)
    p.add_argument("--state", required=True)
    p = add("em1-paper", cmd_em1_paper)
    p.add_argument("--mode", choices=["diagnostic"], required=True)
    p.add_argument("--minutes", type=float, default=1)
    p.add_argument("--state", required=True)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--max-markets", type=int, default=10)
    p.add_argument("--max-mb", type=float, default=5)
    p.add_argument("--immediate-diagnostic", action="store_true", help="evaluate one current market using the 1h model; not a scheduled research decision")
    p.add_argument("--ctf-settlement", action="store_true", help="enable bounded read-only Polygon CTF settlement observation")
    p.add_argument("--clock-check", action="store_true", help="verify clock against the public server-time endpoint")
    p.add_argument("--verify-market-info", action="store_true", help="cross-check CLOB token and fee metadata")
    add("audit-sources", cmd_audit_sources)
    p = add("ingest", cmd_ingest)
    p.add_argument("--profile", choices=["smoke", "research"], required=True)
    p.add_argument("--source", choices=["marketlens", "polymarket"], default="marketlens")
    p = add("ingest-priceset", cmd_ingest_priceset)
    p.add_argument("--phases", default="listing,history")
    add("ingest-walletset", cmd_ingest_walletset)
    add("build-priceset", cmd_build_priceset)
    p = add("run-calibration", cmd_run_calibration)
    p.add_argument("--resamples", type=int, default=2000)
    p = add("run-v2", cmd_run_v2)
    p.add_argument("--steps", default="build-wallets,wallet,consistency,management,models,finalize")
    p.add_argument("--resamples", type=int, default=2000)
    add("report-v2", cmd_report_v2)
    p = add("v3-collect", cmd_v3_collect)
    p.add_argument("--minutes", type=float, default=30)
    p.add_argument("--interval", type=float, default=30)
    p.add_argument("--rps", type=float, default=4)
    p.add_argument("--per-band", type=int, default=12)
    p.add_argument("--max-mb", type=float, default=100)
    p.add_argument("--label", default=None)
    add("chain-check", cmd_chain_check)
    add("v31-probes", cmd_v31_probes)
    p = add("v31-orderbook", cmd_v31_orderbook)
    p.add_argument("--label", default="s3")
    p.add_argument("--reuse", default=None, help="label of an earlier sample whose markets are re-read (cheap)")
    p.add_argument("--max-mb", type=float, default=70)
    p = add("v31-chain", cmd_v31_chain)
    p.add_argument("--n", type=int, default=300)
    p.add_argument("--max-calls", type=int, default=900)
    p.add_argument("--max-mb", type=float, default=40)
    p.add_argument("--rps", type=float, default=3)
    p = add("market-ws", cmd_market_ws)
    p.add_argument("--tokens", nargs="+", required=True)
    p.add_argument("--minutes", type=float, default=10)
    p.add_argument("--max-mb", type=float, default=10)
    p.add_argument("--resume", help="resume an existing market_ws JSONL and its checkpoint")
    add("v31-report", cmd_v31_report)
    add("validate-data", cmd_validate_data, True)
    add("build-features", cmd_build_features, True)
    p = add("run-experiments", cmd_run_experiments, True)
    p.add_argument("--profile", choices=["initial"], default="initial")
    add("audit-results", cmd_audit_results, True)
    add("generate-report", cmd_generate_report, True)
    p = add("calibrate", cmd_calibrate)
    p.add_argument("--null-seeds", type=int, default=100)
    p.add_argument("--effect-seeds", type=int, default=20)
    p = add("paper", cmd_paper)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--live", action="store_true")
    p.add_argument("--stop", action="store_true")
    p.add_argument("--confirm-access-permitted", action="store_true")
    p.add_argument("--minutes", type=float, default=60)
    p.add_argument("--markets", type=int, default=10)
    p.add_argument("--poll-seconds", type=float, default=15)
    p = add("research-all", cmd_research_all, True)
    p.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    cfg = load()
    os.environ.setdefault("POLARS_MAX_THREADS", str(cfg.budgets.max_workers))  # before polars is imported
    started, code = time.time(), 1
    try:
        code = args.fn(cfg, args)
        return code
    finally:  # local run log, one line per command
        log = cfg.path("logs", "commands.jsonl")
        log.parent.mkdir(exist_ok=True)
        with log.open("a") as f:
            f.write(json.dumps({"started_unix": int(started), "argv": argv or sys.argv[1:], "exit_code": code,
                                "seconds": round(time.time() - started, 1)}) + "\n")


if __name__ == "__main__":
    sys.exit(main())
