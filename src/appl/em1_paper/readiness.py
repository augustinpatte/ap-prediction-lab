"""Fail-closed confirmatory readiness checks.

A report cannot enable confirmation: the current program has no confirmatory
runner, and this gate explicitly reports that missing capability.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def check_readiness(root):
    root=Path(root)
    base=root/'reports/em1_operational'
    checks=[]
    def check(name, passed, detail):
        checks.append({'requirement':name,'passed':bool(passed),'detail':detail})
    def load(name):
        try: return json.loads((base/name).read_text())
        except (OSError,ValueError): return {}
    manifest_path=root/'experiments/manifests/frozen_v3_candidates.json'
    try:
        manifest=json.loads(manifest_path.read_text()); body=manifest['body']
        expected=body['fingerprint']['model_parameters_sha256']
        actual=hashlib.sha256(json.dumps(body['entry_model'],sort_keys=True).encode()).hexdigest()
        check('frozen_model_hash',actual==expected,'serialized model parameters match frozen manifest')
    except (OSError,ValueError,KeyError,TypeError):
        check('frozen_model_hash',False,'model or frozen hash unavailable')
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
    check('confirmatory_runner',False,'confirmatory runner is not implemented or authorized')
    return {'ready':all(x['passed'] for x in checks),'checks':checks,
            'blockers':[x['requirement'] for x in checks if not x['passed']],
            'note':'Diagnostic state cannot be promoted by changing report fields.'}
