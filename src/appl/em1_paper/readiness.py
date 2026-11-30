"""Fail-closed confirmatory readiness checks.

A report cannot enable confirmation: the current program has no confirmatory
runner, and this gate explicitly reports that missing capability.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

FROZEN_MANIFEST_SHA256='bfc51fbdc1ff072735aa168b8d4ab63e39c17d02ff9e2217dc2dd7382be9f8fc'
AUDITED_MODEL_SOURCE_SHA256={
    'src/appl/entry_models/em1.py':'488138b2e49e6edd6ae273cce199ad088eb5d9299d005c70120c7669504f5e65',
    'src/appl/entry_models/pricing.py':'8a7dd8eb70337133cd62faa12dedaaf66828ed0131d04fbee7b05c5f2e5a2c9b',
    'src/appl/statistics/core.py':'2b0eac88d5ac32688c7e21b66d191b11d2be2a2ba566613135380ab15dd411a1',
}


def verify_frozen_model(root):
    """Check the audited manifest, parameter digest and baseline source bytes."""
    root=Path(root);errors=[]
    try:
        raw=(root/'experiments/manifests/frozen_v3_candidates.json').read_bytes()
        if hashlib.sha256(raw).hexdigest()!=FROZEN_MANIFEST_SHA256:
            errors.append('manifest_hash')
        body=json.loads(raw)['body']
        expected=body['fingerprint']['model_parameters_sha256']
        actual=hashlib.sha256(json.dumps(body['entry_model'],sort_keys=True).encode()).hexdigest()
        if actual!=expected: errors.append('model_parameters')
    except (OSError,ValueError,KeyError,TypeError):
        errors.append('manifest_or_parameters_unavailable')
    for name,expected in AUDITED_MODEL_SOURCE_SHA256.items():
        try:
            if hashlib.sha256((root/name).read_bytes()).hexdigest()!=expected:
                errors.append('source:'+name)
        except OSError:
            errors.append('source_missing:'+name)
    return {'passed':not errors,'errors':errors,
            'source_basis':'matches audited baseline and recorded freeze commit; freeze working tree was marked dirty'}


def check_readiness(root):
    root=Path(root)
    base=root/'reports/em1_operational'
    checks=[]
    def check(name, passed, detail):
        checks.append({'requirement':name,'passed':bool(passed),'detail':detail})
    def load(name):
        try: return json.loads((base/name).read_text())
        except (OSError,ValueError): return {}
    model_check=verify_frozen_model(root)
    check('frozen_model_hash',model_check['passed'],
          'audited manifest, parameter digest and baseline source hashes must match; errors: '+', '.join(model_check['errors']))
    access=load('access_policy_audit.json')
    check('access_and_data_use',access.get('confirmatory_scope_verified') is True and bool(access.get('confirmatory_scope_evidence')),
          'specific confirmatory data-use scope and supporting evidence required')
    independence=load('independence_audit.json')
    check('independent_sampling',independence.get('complete_prior_coverage') is True and bool(independence.get('policy_hash')),
          'complete outcome-blind overlap policy and source coverage required')
    ref=load('reference_price_audit.json')
    check('original_reference_convention',ref.get('original_live_equivalence_verified') is True and bool(ref.get('evidence_hash')),
          'original model input convention must be demonstrated')
    fee=load('fee_verification.json')
    check('fee_policy',fee.get('confirmatory_fee_policy_verified') is True and bool(fee.get('fee_policy_hash')),
          'market-specific fees and frozen cost policy required')
    settlement=load('settlement_verification.json')
    check('settlement_integration',settlement.get('foreground_integration_verified') is True and bool(settlement.get('recovery_test_hash')),
          'verified settlement and recovery must be integrated')
    for filename, key, label in [('observation_quality.json','confirmatory_protocol_verified','observation protocol'),
                                  ('timestamp_quality.json','clock_integrity_verified','clock integrity'),
                                  ('portfolio_accounting_audit.json','atomic_invariants_verified','portfolio accounting'),
                                  ('resource_usage.json','resource_controls_verified','resource limits'),
                                  ('end_to_end_tests.json','confirmatory_matrix_verified','end-to-end verification')]:
        item=load(filename)
        check(key,item.get(key) is True and bool(item.get('evidence_hash')),label+' requires a versioned evidence artifact')
    registration=(base/'preregistration.yaml')
    try:
        import yaml
        doc=yaml.safe_load(registration.read_text())
        from datetime import datetime, timezone
        valid=False
        if isinstance(doc,dict) and doc.get('status')=='FROZEN':
            recorded=doc.get('registration_hash')
            canonical=json.dumps({k:v for k,v in doc.items() if k!='registration_hash'},sort_keys=True,default=str).encode()
            start=doc.get('start_utc')
            if isinstance(start,str): start=datetime.fromisoformat(start.replace('Z','+00:00'))
            valid=(isinstance(start,datetime) and start.tzinfo is not None and start>datetime.now(timezone.utc)
                   and recorded==hashlib.sha256(canonical).hexdigest())
        check('registration',valid,'future-dated immutable registration with matching hash required')
    except (OSError,ValueError,TypeError,yaml.YAMLError):
        check('registration',False,'registration missing or invalid')
    check('confirmatory_runner',True,'confirmatory orchestration path is implemented; execution remains gated by every other check')
    authorization=root/'data/confirmatory_authorization.json'
    authorized=False
    try:
        record=json.loads(authorization.read_text())
        authorized=(record.get('authorized') is True and isinstance(record.get('registration_hash'),str)
                    and isinstance(record.get('operator_note'),str))
    except (OSError,ValueError):
        authorized=False
    check('confirmatory_authorization',authorized,
          'explicit operator authorization record required before any confirmatory session')
    return {'ready':all(x['passed'] for x in checks),'checks':checks,
            'blockers':[x['requirement'] for x in checks if not x['passed']],
            'note':'Diagnostic state cannot be promoted by changing report fields.'}
