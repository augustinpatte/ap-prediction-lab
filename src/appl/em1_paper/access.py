"""Minimal public order-eligibility check; no trading or identity storage."""
from __future__ import annotations

from datetime import datetime,timezone
import hashlib
import json
import re
from urllib.parse import urlsplit

from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.storage import DownloadLedger


class DiagnosticAccessUnverified(RuntimeError):
    """The provider has not established permission for this diagnostic scope."""


def require_diagnostic_access(cfg):
    """Require documented permission for this exact automated venue workflow.

    A digest binds the recorded policy decision to the run fingerprint. The
    record is not a substitute for reviewing the provider's actual evidence.
    """
    path=cfg.path('reports','em1_operational','access_policy_audit.json')
    try:
        payload=path.read_bytes()
        policy=json.loads(payload)
        evidence=policy['diagnostic_scope_evidence']
        reviewed=datetime.fromisoformat(evidence['reviewed_utc'].replace('Z','+00:00'))
        url=urlsplit(evidence['reference_https'])
        valid=(policy.get('diagnostic_scope_verified') is True and isinstance(evidence,dict)
               and evidence.get('scope')=='automated_public_gamma_clob_research_current_jurisdiction'
               and evidence.get('authority')=='provider' and url.scheme=='https' and bool(url.hostname)
               and not url.username and not url.password and bool(re.fullmatch(r'[0-9a-f]{64}',evidence['sha256']))
               and reviewed.tzinfo is not None and reviewed.utcoffset() is not None and reviewed<=datetime.now(timezone.utc))
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        valid=False
    if not valid:
        raise DiagnosticAccessUnverified('automated diagnostic data-use scope is unverified; see reports/em1_operational/access_policy_audit.json')
    return hashlib.sha256(payload).hexdigest()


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
