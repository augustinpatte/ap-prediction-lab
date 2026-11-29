"""Foreground public market recorder. Only the fixed public market channel is permitted.

REST comparisons are non-atomic: differences can reflect market changes while the GET was in flight.
The stream has no documented sequence number, so reconnects and silent gaps remain unrecoverable.
"""
from __future__ import annotations

import asyncio
import json
import ssl
import time
from pathlib import Path

from .http import ReadOnlyClient, AccessRefused
from .storage import DownloadLedger, check_budget, write_json_atomic
from ..v31.stream import StreamProcessor

ENDPOINT = 'wss://ws-subscriptions-clob.polymarket.com/ws/market'


def subscription(assets):
    if not assets or any(not isinstance(a, str) or not a.isdecimal() for a in assets):
        raise ValueError('public token IDs must be nonempty decimal strings')
    return json.dumps({'assets_ids': assets, 'type': 'market'})


def process_frame(processor, raw, wall_ms, mono_ns):
    """Return records for one frame without dropping the original payload."""
    if raw == 'PONG':
        processor.last_message_mono_ns = mono_ns
        return [{'raw': raw, 'recv_wall_ms': wall_ms, 'recv_mono_ns': mono_ns, 'classification': 'pong'}]
    value = json.loads(raw)
    records = []
    for msg in value if isinstance(value, list) else [value]:
        if not isinstance(msg, dict):
            raise ValueError('unexpected public market payload')
        records.append({'raw': msg, **processor.feed(msg, wall_ms, mono_ns), 'normalization_wall_ms': time.time_ns() // 1_000_000})
    return records


async def collect(cfg, assets, minutes, max_bytes=10_000_000, connect=None, resume=None):
    """Record frames and REST comparisons, with a hard elapsed time and cumulative budget.

    Requires the optional websockets package. No transport URL or arbitrary outbound message is accepted.
    """
    sub = subscription(assets)
    if not 0 < minutes <= 1440 or not 0 < max_bytes <= 40_000_000:
        raise ValueError('bounded run requires 0 < minutes <= 1440 and 0 < bytes <= 40 MB')
    if connect is None:
        try:
            import certifi
            from websockets.asyncio.client import connect
        except ImportError:
            raise RuntimeError('websockets package is required for the public recorder') from None
        connect_options = {'ssl': ssl.create_default_context(cafile=certifi.where())}
    else:
        connect_options = {}
    ledger = DownloadLedger(cfg.path('data', 'download_ledger.json'))
    allowance = min(max_bytes, ledger.remaining(cfg.budgets.max_download_gb))
    if allowance <= 0:
        raise RuntimeError('project download budget exhausted')
    # JSON envelopes can be larger than downloaded payloads. Reserve a bounded amount for them.
    output_allowance = allowance * 4
    check_budget(cfg.path('data').parent, cfg.budgets.max_storage_gb, extra_bytes=output_allowance)
    outdir = cfg.path('data', 'market_ws')
    outdir.mkdir(parents=True, exist_ok=True)
    output = outdir / ('market_' + str(time.time_ns()) + '.jsonl') if resume is None else Path(resume).resolve()
    if output.parent != outdir.resolve() or output.suffix != '.jsonl':
        raise ValueError('resume file must be a recorder JSONL in data/market_ws')
    checkpoint = output.with_suffix('.checkpoint.json')
    processor = StreamProcessor()
    if resume is not None:
        saved = json.loads(checkpoint.read_text())
        if saved.get('assets') != assets or saved.get('output') != output.name:
            raise ValueError('resume checkpoint does not match subscription')
        if output.stat().st_size < saved.get('offset', 0):
            raise ValueError('resume file is shorter than its checkpoint')
        with output.open('rb') as previous:
            for line in previous:
                if not line.endswith(b'\n'):
                    raise ValueError('resume file has an incomplete final record; preserve and repair it first')
                record = json.loads(line)
                raw = record.get('raw')
                if isinstance(raw, dict):
                    processor.feed(raw, record['recv_wall_ms'], record['recv_mono_ns'])
                elif 'rest_reconciliation' in record:
                    # The persisted comparison lacks full REST depth; start the new session unverified.
                    processor.on_reconnect()
        processor.on_reconnect()
    rest = ReadOnlyClient(max_retries=0, max_download_bytes=allowance)
    try:
        reservation = ledger.reserve('public websocket market observation reservation',allowance,cfg.budgets.max_download_gb)
    except BaseException:
        rest.close()
        raise
    downloaded = 0
    stats = {'frames': 0, 'events': 0, 'reconnects': 0, 'rest_comparisons': 0, 'rest_disagreements': 0, 'stopped': 'deadline', 'rest_comparison_atomic': False, 'resumed': resume is not None}
    delays = []
    written = 0
    class OutputBudgetExceeded(Exception):
        pass
    def persist(sink, record):
        nonlocal written
        line = json.dumps(record, separators=(',', ':')) + '\n'
        size = len(line.encode('utf-8'))
        if written + size > output_allowance:
            raise OutputBudgetExceeded
        sink.write(line)
        written += size
    deadline = time.monotonic() + minutes * 60
    try:
        with output.open('a', encoding='utf-8') as sink:
            while time.monotonic() < deadline:
                try:
                    async with connect(ENDPOINT, open_timeout=10, max_size=min(1_000_000, allowance), ping_interval=None, **connect_options) as socket:
                        await socket.send(sub)
                        processor.last_message_mono_ns = time.monotonic_ns()
                        ping_at, reconcile_at = 0.0, time.monotonic() + 15
                        while time.monotonic() < deadline:
                            now = time.monotonic()
                            if now >= ping_at:
                                await socket.send('PING')
                                ping_at = now + 10
                            try:
                                raw = await asyncio.wait_for(socket.recv(), timeout=min(1, max(0.001, deadline-now)))
                            except asyncio.TimeoutError:
                                if processor.heartbeat_stale(time.monotonic_ns()):
                                    raise ConnectionError('heartbeat silence')
                            else:
                                wall, mono = time.time_ns() // 1_000_000, time.monotonic_ns()
                                if not isinstance(raw, str):
                                    raise ValueError('unexpected binary frame')
                                downloaded += len(raw.encode())
                                if downloaded + rest.bytes_downloaded > allowance:
                                    stats['stopped'] = 'download budget'
                                    return stats
                                for record in process_frame(processor, raw, wall, mono):
                                    if record.get('exchange_ts_ms') is not None:
                                        delays.append(wall - record['exchange_ts_ms'])
                                    persist(sink, record)
                                    stats['events'] += record['classification'] != 'pong'
                                sink.flush()
                                stats['frames'] += 1
                                write_json_atomic(checkpoint, {'output': output.name, 'offset': sink.tell(),
                                                               'frames': stats['frames'], 'assets': assets,
                                                               'last_receipt_wall_ms': wall,
                                                               'last_receipt_mono_ns': mono})
                            if time.monotonic() >= reconcile_at:
                                for asset in assets:
                                    rest.max_download_bytes = max(0, allowance - downloaded)
                                    request_wall_ms = time.time_ns() // 1_000_000
                                    book = rest.get_json('https://clob.polymarket.com/book', params={'token_id': asset})
                                    receipt_wall_ms = time.time_ns() // 1_000_000
                                    bids = [(float(x['price']), float(x['size'])) for x in book.get('bids', [])]
                                    asks = [(float(x['price']), float(x['size'])) for x in book.get('asks', [])]
                                    result = processor.reconcile(asset, bids, asks)
                                    # Messages can arrive during a synchronous REST request. Without a source
                                    # sequence number, replacing state cannot prove that no older buffered
                                    # stream change will subsequently be applied.
                                    processor.assets[asset].needs_reconcile = True
                                    result['state_verified'] = False
                                    stats['rest_comparisons'] += 1
                                    stats['rest_disagreements'] += not result['agrees']
                                    persist(sink, {'rest_reconciliation': result, 'rest_book': book, 'request_wall_ms': request_wall_ms, 'recv_wall_ms': receipt_wall_ms, 'normalization_wall_ms': time.time_ns() // 1_000_000, 'recv_mono_ns': time.monotonic_ns(), 'non_atomic': True})
                                    sink.flush()
                                reconcile_at = time.monotonic() + 60
                except AccessRefused:
                    stats['stopped'] = 'REST access refused'
                    break
                except OutputBudgetExceeded:
                    stats['stopped'] = 'output storage budget'
                    break
                except (OSError, ConnectionError, asyncio.TimeoutError):
                    if time.monotonic() >= deadline:
                        break
                    processor.on_reconnect()
                    stats['reconnects'] += 1
                    await asyncio.sleep(min(3, max(0, deadline-time.monotonic())))
                except Exception as exc:
                    # Retry a closed stream, but never a rejected handshake or an unknown error.
                    if not (type(exc).__module__.startswith('websockets.') and
                            type(exc).__name__.startswith('ConnectionClosed')):
                        raise
                    processor.on_reconnect()
                    stats['reconnects'] += 1
                    await asyncio.sleep(min(3, max(0, deadline-time.monotonic())))
    finally:
        stats['websocket_bytes'] = downloaded
        stats['rest_bytes'] = rest.bytes_downloaded
        stats['output_bytes_written'] = written
        stats['processor_counters'] = dict(processor.counters)
        if delays:
            ordered = sorted(delays)
            stats['timestamp_delay_ms'] = {'n': len(delays), 'min': ordered[0], 'median': ordered[len(ordered)//2], 'p95': ordered[int((len(ordered)-1)*0.95)], 'max': ordered[-1]}
        else:
            stats['timestamp_delay_ms'] = None
        stats['output_file'] = str(output)
        stats['checkpoint_file'] = str(checkpoint)
        # An abrupt process death leaves the entire reservation counted. A
        # completed frame can overshoot the remaining allowance by at most the
        # configured frame size; transport and protocol overhead remain unmetered.
        stats['max_frame_bytes'] = min(1_000_000,allowance)
        try:
            ledger.finalize_reservation(reservation,downloaded + rest.bytes_downloaded)
        finally:
            rest.close()
    return stats
