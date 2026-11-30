from appl.em1_paper.readiness import check_readiness


def test_readiness_fails_closed_on_missing_evidence(tmp_path):
    result=check_readiness(tmp_path)
    assert result['ready'] is False
    assert 'confirmatory_authorization' in result['blockers']
    assert 'confirmatory_runner' not in result['blockers']
    assert 'frozen_model_hash' in result['blockers']


def test_invalid_registration_fails_closed(tmp_path):
    p=tmp_path/'reports/em1_operational';p.mkdir(parents=True)
    (p/'preregistration.yaml').write_text('status: [unterminated')
    result=check_readiness(tmp_path)
    assert not result['ready'] and 'registration' in result['blockers']


def test_frozen_model_checks_manifest_parameters_and_audited_sources(tmp_path):
    from pathlib import Path
    from appl.em1_paper.readiness import verify_frozen_model
    root=Path.cwd()
    for rel in ('experiments/manifests/frozen_v3_candidates.json','src/appl/entry_models/em1.py','src/appl/entry_models/pricing.py','src/appl/statistics/core.py'):
        target=tmp_path/rel;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes((root/rel).read_bytes())
    assert verify_frozen_model(tmp_path)['passed']
    manifest=tmp_path/'experiments/manifests/frozen_v3_candidates.json'
    original=manifest.read_bytes();manifest.write_bytes(original+b' ')
    assert 'manifest_hash' in verify_frozen_model(tmp_path)['errors']
    manifest.write_bytes(original)
    source=tmp_path/'src/appl/entry_models/em1.py';source.write_bytes(source.read_bytes()+b'\n')
    assert 'source:src/appl/entry_models/em1.py' in verify_frozen_model(tmp_path)['errors']
    source.write_bytes((root/'src/appl/entry_models/em1.py').read_bytes())
    helper=tmp_path/'src/appl/statistics/core.py';helper.write_bytes(helper.read_bytes()+b'\n')
    assert 'source:src/appl/statistics/core.py' in verify_frozen_model(tmp_path)['errors']
