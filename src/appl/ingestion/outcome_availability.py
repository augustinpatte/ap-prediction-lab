"""Acquire final-resolution timestamps for research markets, without persisting outcomes."""
from __future__ import annotations

from datetime import datetime, timezone
import polars as pl
from .storage import DownloadLedger, check_budget
from ..priceset.build import processed_dir


def final_time(records, cid):
    """A single final record with a timezone-aware final timestamp is required."""
    if len(records) != 1:
        return None
    r = records[0]
    if str(r.get('condition_id', '')).lower() != str(cid).lower() or str(r.get('status', '')).lower() != 'resolved':
        return None
    value = r.get('resolved_at')
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdecimal()):
            timestamp = int(value)
        else:
            dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            if dt.tzinfo is None:
                return None
            timestamp = int(dt.astimezone(timezone.utc).timestamp())
        return timestamp if 0 < timestamp < 10_000_000_000 else None
    except (ValueError, TypeError, OverflowError):
        return None


def acquire(cfg, client, max_requests=20, max_bytes=1_000_000, *, retry_unavailable=False):
    """Incrementally fetch finalized timing metadata for calibration observations only."""
    if not 1 <= max_requests <= 1000 or not 1 <= max_bytes <= 10_000_000:
        raise ValueError('request or byte limit outside bounds')
    d = processed_dir(cfg)
    dest = d / 'outcome_availability.parquet'
    prior = pl.read_parquet(dest).to_dicts() if dest.exists() else []
    done = {r['cid'] for r in prior if r['outcome_known_ts'] is not None or not retry_unavailable}
    obs = pl.read_parquet(d / 'observations.parquet', columns=['cid', 'calib', 'split'])
    ids = sorted(set(obs.filter(pl.col('calib') & pl.col('split').is_in(['development', 'validation']))['cid'].to_list()) - done)
    ledger = DownloadLedger(cfg.path('data', 'download_ledger.json'))
    allowance = min(max_bytes, ledger.remaining(cfg.budgets.max_download_gb))
    if allowance <= 0:
        raise RuntimeError('project download budget exhausted')
    check_budget(cfg.path('data'), cfg.budgets.max_storage_gb, extra_bytes=allowance)
    client.max_download_bytes = min(client.max_download_bytes, client.bytes_downloaded + allowance)
    start = client.bytes_downloaded
    n = 0
    reasons = {'no_record': 0, 'multiple_records': 0, 'wrong_condition': 0, 'not_resolved': 0, 'invalid_timestamp': 0}
    try:
        for cid in ids[:max_requests]:
            payload = client.get_json('https://data-api.polymarket.com/v2/resolutions', {'condition': cid})
            records = payload.get('data', []) if isinstance(payload, dict) else []
            ts = final_time(records, cid)
            if ts is None:
                reason = ('no_record' if not records else 'multiple_records' if len(records) != 1 else
                          'wrong_condition' if str(records[0].get('condition_id', '')).lower() != str(cid).lower() else
                          'not_resolved' if str(records[0].get('status', '')).lower() != 'resolved' else 'invalid_timestamp')
                reasons[reason] += 1
            prior = [r for r in prior if r['cid'] != cid]
            prior.append({'cid': cid, 'outcome_known_ts': ts, 'source': 'data-api/v2/resolutions:resolved_at' if ts else None})
            n += 1
            # Atomic file replacement after every record permits resumption after a failure.
            tmp = dest.with_suffix('.tmp.parquet')
            pl.DataFrame(prior, schema={'cid': pl.String, 'outcome_known_ts': pl.Int64, 'source': pl.String}).write_parquet(tmp)
            tmp.replace(dest)
    finally:
        ledger.add('research outcome availability metadata', client.bytes_downloaded - start, f'requests={n}')
    return {'requested': n, 'valid': sum(r['outcome_known_ts'] is not None for r in prior), 'stored': len(prior),
            'unavailable': sum(r['outcome_known_ts'] is None for r in prior), 'invalid_reasons_this_run': reasons,
            'remaining_unrequested': max(0, len(ids)-n), 'bytes': client.bytes_downloaded - start}
