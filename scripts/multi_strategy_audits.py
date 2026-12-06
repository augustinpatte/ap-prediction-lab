"""Live, read-only audits for the multi-strategy campaign. Run by hand in the foreground.

  polygon      measure the configured Polygon RPC endpoint (only the four permitted read-only methods; the URL is never printed)
  quota-probe  ONE request to the Vike archive manifest to record the provider quota headers (never repeated, no retry)
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.config import Config                                  # noqa: E402
from appl.em1_paper.settlement import CTF, TOPIC                # noqa: E402
from appl.ingestion.http import ReadOnlyClient                  # noqa: E402
from appl.ingestion.rpc import RpcClient                        # noqa: E402
from appl.ingestion.storage import DownloadLedger              # noqa: E402
from appl.multi_strategy.quota import QuotaState                # noqa: E402

OUT = ROOT / 'reports/multi_strategy_economic'


def timed(rpc, method, params=None):
    t = time.monotonic()
    b0 = rpc.bytes_downloaded
    try:
        res = rpc.call(method, params)
        return True, res, time.monotonic() - t, rpc.bytes_downloaded - b0, None
    except Exception as exc:                                    # message is already redacted by the client
        return False, None, time.monotonic() - t, rpc.bytes_downloaded - b0, str(exc)[:200]


def summarize(samples):
    ok = [s for s in samples if s[0]]
    lat = sorted(s[2] for s in samples)
    return {'calls': len(samples), 'success': len(ok), 'success_rate': len(ok) / len(samples) if samples else None,
            'latency_s_median': statistics.median(lat) if lat else None, 'latency_s_p90': lat[int(.9 * (len(lat) - 1))] if lat else None,
            'response_bytes_median': statistics.median(s[3] for s in samples) if samples else None,
            'errors': sorted({s[4] for s in samples if s[4]})[:3]}


def polygon():
    cfg = Config()
    ledger = DownloadLedger(cfg.path('data', 'download_ledger.json'))
    cap = cfg.resource_profile.get('daily_download_cap_gb')
    ident = ledger.reserve('multi-strategy: Polygon RPC access audit', 30_000_000, cfg.budgets.max_download_gb,
                           daily_cap_bytes=None if cap is None else int(cap * 1e9))
    rpc = RpcClient(requests_per_second=4, max_download_bytes=30_000_000)
    res = {'kind': 'blockchain_access_audit', 'utc': datetime.now(timezone.utc).isoformat(), 'endpoint_label': rpc.label,
           'methods_used': sorted({'eth_blockNumber', 'eth_getLogs', 'eth_getBlockByNumber', 'eth_getTransactionReceipt'}),
           'private_wallet_data_queried': False, 'transactions_constructed_or_submitted': False, 'messages_signed': False}
    try:
        s = [timed(rpc, 'eth_blockNumber') for _ in range(20)]
        res['eth_blockNumber'] = summarize(s)
        latest = int(next(x[1] for x in s if x[0]), 16)
        res['latest_block'] = latest
        head = timed(rpc, 'eth_getBlockByNumber', [hex(latest), False])
        head_ts = int(head[1]['timestamp'], 16)
        res['latest_block_timestamp_utc'] = datetime.fromtimestamp(head_ts, timezone.utc).isoformat()
        res['clock_skew_seconds_local_minus_chain'] = round(time.time() - head_ts, 1)
        old = timed(rpc, 'eth_getBlockByNumber', [hex(latest - 645_000), False])
        res['block_645000_blocks_back'] = {'ok': old[0], 'error': old[4], 'latency_s': round(old[2], 3),
                                     'timestamp_utc': datetime.fromtimestamp(int(old[1]['timestamp'], 16), timezone.utc).isoformat() if old[0] else None}
        deep = timed(rpc, 'eth_getBlockByNumber', ['0x1000000', False])
        res['block_16777216_archive_depth'] = {'ok': deep[0], 'error': deep[4]}
        # block time
        b2 = timed(rpc, 'eth_getBlockByNumber', [hex(latest - 1000), False])
        res['mean_block_seconds_over_1000_blocks'] = round((head_ts - int(b2[1]['timestamp'], 16)) / 1000, 3) if b2[0] else None
        # getLogs range limit and cost, filtered to the CTF ConditionResolution event
        tests = {}
        for span in (1, 10, 11, 100):
            lo = latest - 5000
            r = timed(rpc, 'eth_getLogs', [{'address': CTF, 'fromBlock': hex(lo), 'toBlock': hex(lo + span - 1), 'topics': [TOPIC]}])
            tests[str(span)] = {'ok': r[0], 'logs': len(r[1]) if r[0] else None, 'latency_s': round(r[2], 3), 'bytes': r[3], 'error': r[4]}
        res['eth_getLogs_range_tests_blocks'] = tests
        res['eth_getLogs_max_range_observed'] = max([int(k) for k, v in tests.items() if v['ok']] or [0])
        # sustained shared-cursor style scan: contiguous 10-block windows, measure throughput and any throttling
        scan = []
        start = latest - 20_000
        found = None
        for i in range(40):
            lo = start + 10 * i
            r = timed(rpc, 'eth_getLogs', [{'address': CTF, 'fromBlock': hex(lo), 'toBlock': hex(lo + 9), 'topics': [TOPIC]}])
            scan.append(r)
            if r[0] and r[1] and found is None:
                found = r[1][0]
        res['shared_cursor_scan_40_windows'] = summarize(scan) | {'blocks_covered': 400, 'wall_seconds': round(sum(x[2] for x in scan), 2)}
        per_call = statistics.median(s[2] for s in scan if s[0]) if any(s[0] for s in scan) else None
        res['measured_scan_rate'] = {'median_call_latency_s': per_call, 'configured_requests_per_second': 4,
                                     'effective_blocks_per_minute_at_4rps': 10 * 4 * 60}
        # receipt availability (recent and 15 days old, found by scanning small windows for any resolution log)
        if found:
            r = timed(rpc, 'eth_getTransactionReceipt', [found['transactionHash']])
            res['recent_resolution_receipt'] = {'ok': r[0], 'status': (r[1] or {}).get('status'), 'latency_s': round(r[2], 3), 'bytes': r[3]}
        old_found, old_scanned = None, 0
        base = latest - 645_000
        for i in range(60):
            lo = base + 10 * i
            r = timed(rpc, 'eth_getLogs', [{'address': CTF, 'fromBlock': hex(lo), 'toBlock': hex(lo + 9), 'topics': [TOPIC]}])
            old_scanned += 1
            if r[0] and r[1]:
                old_found = r[1][0]
                break
        if old_found:
            r = timed(rpc, 'eth_getTransactionReceipt', [old_found['transactionHash']])
            res['receipt_old_block'] = {'ok': r[0], 'status': (r[1] or {}).get('status'), 'latency_s': round(r[2], 3), 'windows_scanned_to_find_one': old_scanned}
        else:
            res['receipt_old_block'] = {'ok': None, 'note': f'no resolution log found in {old_scanned} ten-block windows; not a failure'}
        res['finality_policy'] = {'confirmations_required': 128, 'approx_seconds': round(128 * (res['mean_block_seconds_over_1000_blocks'] or 2.1), 1),
                                  'note': 'project rule; Polygon PoS reorg depth statements are not verified here'}
        res['rate_limit_behaviour'] = {'refusals_429_or_403': sum(1 for x in scan if x[4] and ('429' in x[4] or '403' in x[4])),
                                       'policy': 'a refusal stops the audit and is never retried or bypassed'}
        res['totals'] = {'requests': rpc.requests_made, 'bytes_downloaded': rpc.bytes_downloaded}
        # resolution lookup feasibility
        bs = res['mean_block_seconds_over_1000_blocks'] or 2.1
        blocks_back = int((head_ts - datetime(2026, 11, 16, tzinfo=timezone.utc).timestamp()) / bs)
        res['resolution_lookup_feasibility'] = {
            'with_provider_block_hint': {'rpc_calls_per_condition': 4, 'calls': 'getLogs (10-block window), getTransactionReceipt, getBlockByNumber (resolution block and block+127)',
                                         'vike_requests_per_condition': 1},
            'without_hint_shared_cursor': {'backlog_blocks_from_2026-11-16': blocks_back, 'ten_block_calls': blocks_back // 10,
                                           'hours_at_4rps': round(blocks_back / 10 / 4 / 3600, 2), 'measured_block_seconds': bs,
                                           'chain_growth_blocks_per_minute': round(60 / bs, 1),
                                           'note': 'one cursor reads every ConditionResolution log by address and topic; work is independent of the number of conditions; EXTRAPOLATED from the measured per-call rate, not measured over the full backlog'}}
    except Exception as exc:
        res['stopped'] = f'{type(exc).__name__}: {str(exc)[:200]}'
    finally:
        ledger.finalize_reservation(ident, rpc.bytes_downloaded)
        rpc.close()
    (OUT).mkdir(parents=True, exist_ok=True)
    (OUT / 'blockchain_access_audit.json').write_text(json.dumps(res, indent=1, sort_keys=True, default=str) + '\n')
    print(json.dumps({k: res[k] for k in res if k in ('eth_blockNumber', 'eth_getLogs_max_range_observed', 'block_645000_blocks_back', 'shared_cursor_scan_40_windows', 'stopped', 'totals')}, indent=1, default=str))


def quota_probe():
    """ONE market-metadata request for the first condition of the registered lookup order, with no retry. The response is
    checkpointed exactly as `lookup` would (so the request is not wasted) and the provider quota headers are recorded."""
    from appl.ingestion import vike
    cfg = Config()
    state = QuotaState(ROOT / 'data/multi_strategy/quota_state.json')
    checkpoint = ROOT / 'data/archive/vike/_market_lookup.jsonl'
    order = json.loads((ROOT / 'data/archive/vike/_lookup_order.json').read_text())['order']
    done = {json.loads(l)['condition_id'] for l in checkpoint.read_text().splitlines() if l.strip()} if checkpoint.exists() else set()
    cid = next(c for c in order if c not in done)
    ledger = DownloadLedger(cfg.path('data', 'download_ledger.json'))
    cap = cfg.resource_profile.get('daily_download_cap_gb')
    ident = ledger.reserve('multi-strategy: single Vike quota-header probe (one metadata lookup)', 1_000_000, cfg.budgets.max_download_gb,
                           daily_cap_bytes=None if cap is None else int(cap * 1e9))
    client = ReadOnlyClient(requests_per_second=0.5, max_retries=0, max_download_bytes=1_000_000, max_response_bytes=500_000)
    out = {'probe': 'GET /v1/polymarket/markets/{first condition of the lookup order}, one request, no retry', 'utc': datetime.now(timezone.utc).isoformat()}
    try:
        rows = client.get_json(f'{vike.BASE}/v1/polymarket/markets/{cid}')
        row = ({k: rows[0].get(k) for k in vike.MARKET_FIELDS} | {'source': rows[0].get('source')}) if rows else {'condition_id': cid, 'unknown': True}
        with checkpoint.open('a') as handle:
            handle.write(json.dumps(row, sort_keys=True) + '\n')
        out['result'] = 'ok (checkpointed)'
    except Exception as exc:
        out['result'] = f'{type(exc).__name__}: {str(exc)[:160]}'
    finally:
        rec = state.observe(client.last_quota, 'single probe')
        ledger.finalize_reservation(ident, client.bytes_downloaded)
        client.close()
    out['quota_headers_recorded'] = rec
    out['permit_now'] = state.permit(25)[1]
    (OUT / 'vike_quota_probe.json').write_text(json.dumps(out, indent=1, sort_keys=True, default=str) + '\n')
    print(json.dumps(out, indent=1, sort_keys=True, default=str))


if __name__ == '__main__':
    {'polygon': polygon, 'quota-probe': quota_probe}.get(sys.argv[1] if len(sys.argv) > 1 else '', lambda: sys.exit(__doc__))()
