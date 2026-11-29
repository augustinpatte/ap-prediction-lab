"""Minimal public order-eligibility check; no trading or identity storage."""
from __future__ import annotations

from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.storage import DownloadLedger


def check_geoblock(cfg, client_factory=ReadOnlyClient):
    """Return only the documented blocked flag, accounting for the request.

    This checks order eligibility for the current connection. It does not
    establish permission for automated research or authorize trading.
    """
    ledger=DownloadLedger(cfg.path('data','download_ledger.json'))
    allowance=min(50_000,ledger.remaining(cfg.budgets.max_download_gb))
    if allowance<=0:
        raise RuntimeError('project download budget exhausted')
    reservation=ledger.reserve('geoblock compliance check',allowance,cfg.budgets.max_download_gb)
    client=None
    try:
        client=client_factory(requests_per_second=1,max_retries=0,max_download_bytes=allowance,
                              max_response_bytes=min(16_384,allowance))
        payload=client.get_json('https://polymarket.com/api/geoblock')
        if not isinstance(payload,dict) or not isinstance(payload.get('blocked'),bool):
            raise ValueError('invalid geoblock response')
        return {'blocked':payload['blocked'],'decoded_response_bytes':client.bytes_downloaded,
                'meaning':'order-placement restriction only; research access remains separately unverified',
                'ip_and_location_saved':False}
    finally:
        try:
            ledger.finalize_reservation(reservation,client.bytes_downloaded if client else 0)
        finally:
            if client: client.close()
