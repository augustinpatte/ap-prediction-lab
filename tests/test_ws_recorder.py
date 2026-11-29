import asyncio
import json
import pytest
from appl.ingestion import ws
from appl.v31.stream import StreamProcessor


def test_subscription_rejects_nonpublic_and_non_numeric_inputs():
    assert json.loads(ws.subscription(['123'])) == {'assets_ids': ['123'], 'type': 'market'}
    for tokens in ([], ['user'], ['123?auth=secret']):
        with pytest.raises(ValueError):
            ws.subscription(tokens)


def test_frame_preserves_raw_and_timestamps_and_detects_duplicates():
    p = StreamProcessor()
    raw = json.dumps({'event_type': 'book', 'asset_id': '123', 'timestamp': '42', 'hash': 'h', 'bids': [], 'asks': []})
    first = ws.process_frame(p, raw, 44, 55)[0]
    second = ws.process_frame(p, raw, 45, 56)[0]
    assert first['raw']['timestamp'] == '42' and first['exchange_ts_ms'] == 42
    assert first['recv_wall_ms'] == 44 and first['recv_mono_ns'] == 55
    assert second['classification'] == 'duplicate'


def test_bounded_fake_transport_persists_and_accounts(tmp_cfg):
    class Socket:
        def __init__(self): self.sent = []; self.once = False
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def send(self, value): self.sent.append(value)
        async def recv(self):
            if not self.once:
                self.once = True
                return json.dumps({'event_type': 'book', 'asset_id': '123', 'timestamp': '1', 'bids': [], 'asks': []})
            await asyncio.sleep(1)
    sock = Socket()
    endpoints = []
    def connect(endpoint, **kwargs):
        ledger=json.loads(tmp_cfg.path('data','download_ledger.json').read_text())
        assert sum(entry['bytes'] for entry in ledger['entries'])==100000
        assert any(entry.get('reservation_id') for entry in ledger['entries'])
        endpoints.append(endpoint)
        return sock
    result = asyncio.run(ws.collect(tmp_cfg, ['123'], 0.002, 100000, connect=connect))
    assert endpoints == [ws.ENDPOINT]
    assert result['frames'] == 1 and result['events'] == 1 and result['websocket_bytes'] > 0
    assert sock.sent[0] == ws.subscription(['123']) and sock.sent[1] == 'PING'
    assert '"raw"' in open(result['output_file']).read()
    checkpoint = json.load(open(result['checkpoint_file']))
    assert checkpoint['frames'] == 1 and checkpoint['offset'] > 0
    ledger=json.loads(tmp_cfg.path('data','download_ledger.json').read_text())
    assert sum(entry['bytes'] for entry in ledger['entries'])==result['websocket_bytes']+result['rest_bytes']
    assert any(entry.get('finalizes') for entry in ledger['entries'])


def test_restart_replays_prior_frames_and_flags_gap(tmp_cfg):
    class Socket:
        def __init__(self): self.once = False
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def send(self, value): pass
        async def recv(self):
            if not self.once:
                self.once = True
                return json.dumps({'event_type': 'book', 'asset_id': '123', 'timestamp': '1', 'hash': 'same', 'bids': [], 'asks': []})
            await asyncio.sleep(1)
    def connect(*args, **kwargs): return Socket()
    first = asyncio.run(ws.collect(tmp_cfg, ['123'], .002, 100000, connect=connect))
    second = asyncio.run(ws.collect(tmp_cfg, ['123'], .002, 100000, connect=connect, resume=first['output_file']))
    assert second['resumed'] and second['output_file'] == first['output_file']
    assert second['processor_counters']['reconnect'] >= 1
    assert second['processor_counters']['duplicate'] == 1
    with pytest.raises(ValueError, match='subscription'):
        asyncio.run(ws.collect(tmp_cfg, ['456'], .002, 100000, connect=connect, resume=first['output_file']))


def test_restart_rejects_a_truncated_file(tmp_cfg):
    out = tmp_cfg.path('data', 'market_ws')
    out.mkdir(parents=True)
    log = out / 'capture.jsonl'
    log.write_text('')
    log.with_suffix('.checkpoint.json').write_text(json.dumps({'output': log.name, 'offset': 10, 'assets': ['123']}))
    with pytest.raises(ValueError, match='shorter'):
        asyncio.run(ws.collect(tmp_cfg, ['123'], .001, 1000, connect=lambda *a, **k: None, resume=str(log)))
