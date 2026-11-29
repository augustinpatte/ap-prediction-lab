from appl.em1_paper.readiness import check_readiness


def test_readiness_fails_closed_on_missing_evidence(tmp_path):
    result=check_readiness(tmp_path)
    assert result['ready'] is False
    assert 'confirmatory_runner' in result['blockers']
    assert 'frozen_model_hash' in result['blockers']


def test_invalid_registration_fails_closed(tmp_path):
    p=tmp_path/'reports/em1_operational';p.mkdir(parents=True)
    (p/'preregistration.yaml').write_text('status: [unterminated')
    result=check_readiness(tmp_path)
    assert not result['ready'] and 'registration' in result['blockers']
