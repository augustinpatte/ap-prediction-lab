"""One run's door to the Polygon endpoint (amendment REPLAY-1-A15): counted, capped, and closed for good by a refusal.

Settlement and evaluation share one Session. Usage is appended to replay/rpc_usage.jsonl and, for the real campaign, to the
project download ledger. A refusal (401, 403, 410, 429, 451) writes replay/rpc_refused.json: no later run asks again until the
owner decides and removes that file. Any other transport failure ends RPC use for the run; nothing is retried inside it.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from ..ingestion import rpc

# (requests, bytes). At 5 requests a second the run cap is a little over one hour.
LIMITS = {'run': (20_000, 100_000_000), 'day': (40_000, 200_000_000), 'campaign': (600_000, 2_000_000_000)}
FLUSH_EVERY = 200


class RpcStopped(RuntimeError):
    """A cap, a latched refusal or a transport failure. Proofs already stored are kept."""


class Session:
    """Has the `call` and `contract_read` of RpcClient, so the verifiers use it unchanged."""

    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.usage = self.directory / 'rpc_usage.jsonl'
        self.latch = self.directory / 'rpc_refused.json'
        self.client = None
        self.stopped = None
        self.requests = self.bytes = 0
        self._written = (0, 0)
        self._earlier = None

    def totals(self) -> dict:
        """(requests, bytes) already on record today (UTC) and over the campaign."""
        today = datetime.now(timezone.utc).date().isoformat()
        day, campaign = [0, 0], [0, 0]
        for line in self.usage.read_text().splitlines() if self.usage.exists() else []:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            for total in (campaign, day) if e['utc'].startswith(today) else (campaign,):
                total[0] += e['requests']
                total[1] += e['bytes']
        return {'day': tuple(day), 'campaign': tuple(campaign)}

    def _permit(self) -> None:
        if self.stopped:
            raise RpcStopped(self.stopped)
        if self.latch.exists():
            raise RpcStopped('an RPC refusal is on record: the endpoint is not asked again')
        if self._earlier is None:
            self._earlier = self.totals()
        used = {'run': (self.requests, self.bytes)} | {k: (v[0] + self.requests, v[1] + self.bytes) for k, v in self._earlier.items()}
        for name, (n, size) in used.items():
            if n >= LIMITS[name][0] or size >= LIMITS[name][1]:
                raise RpcStopped(f'RPC {name} cap reached: {n} requests, {size / 1e6:.1f} MB')

    def _do(self, name: str, *args):
        self._permit()
        if self.client is None:
            self.client = rpc.RpcClient()                         # RpcNotConfigured propagates: positions stay pending
        before = getattr(self.client, 'bytes_downloaded', 0)
        self.requests += 1
        try:
            return getattr(self.client, name)(*args)
        except (rpc.RpcReverted, rpc.ForbiddenMethod):
            raise                                                 # an answer, or a programming error: not the endpoint failing
        except rpc.RpcRefused as exc:
            self.stopped = f'RPC refused: {exc}'
            self.directory.mkdir(parents=True, exist_ok=True)
            self.latch.write_text(json.dumps({'utc': datetime.now(timezone.utc).isoformat(), 'detail': str(exc)}) + '\n')
            raise RpcStopped(self.stopped) from None
        except RuntimeError as exc:
            self.stopped = f'RPC failure: {exc}'
            raise RpcStopped(self.stopped) from None
        finally:
            self.bytes += getattr(self.client, 'bytes_downloaded', 0) - before
            if self.requests - self._written[0] >= FLUSH_EVERY:
                self.flush()

    def call(self, method: str, params: list | None = None):
        return self._do('call', method, params)

    def contract_read(self, contract: str, signature: str, args: list, block: int) -> str:
        return self._do('contract_read', contract, signature, args, block)

    def flush(self) -> None:
        requests, size = self.requests - self._written[0], self.bytes - self._written[1]
        if not requests and not size:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        torn = self.usage.exists() and self.usage.stat().st_size and not self.usage.read_bytes().endswith(b'\n')
        with self.usage.open('a') as f:
            f.write(('\n' if torn else '') + json.dumps({'utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                                                         'requests': requests, 'bytes': size}) + '\n')
        self._written = (self.requests, self.bytes)

    def close(self) -> None:
        self.flush()
        if self.client is not None:
            self.client.close()
            self.client = None
            self._record_project_bytes()

    def _record_project_bytes(self) -> None:
        from . import replay
        if self.directory == replay.REAL_DIR and self.bytes:
            from ..ingestion.storage import DownloadLedger
            DownloadLedger(replay.ROOT / 'data/download_ledger.json').add('vike replay rpc', self.bytes, f'rpc calls={self.requests}')
