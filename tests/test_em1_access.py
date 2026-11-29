import json
import pytest
from appl.em1_paper.access import check_geoblock
from appl.ingestion.http import AccessRefused


def test_geoblock_returns_only_block_status_and_accounts_bytes(tmp_cfg):
    class Client:
        bytes_downloaded=37
        def __init__(self,**kwargs): assert kwargs['max_retries']==0
        def get_json(self,url):
            assert url=='https://polymarket.com/api/geoblock'
            ledger=json.loads(tmp_cfg.path('data','download_ledger.json').read_text())
            assert sum(x['bytes'] for x in ledger['entries'])==50000
            return {'blocked':True,'ip':'sensitive-ip','country':'sensitive-location'}
        def close(self): pass
    result=check_geoblock(tmp_cfg,Client)
    assert result['blocked'] is True and result['ip_and_location_saved'] is False
    assert 'sensitive' not in json.dumps(result)
    assert sum(x['bytes'] for x in json.loads(tmp_cfg.path('data','download_ledger.json').read_text())['entries'])==37


def test_geoblock_denial_is_not_retried_or_bypassed(tmp_cfg):
    class Client:
        bytes_downloaded=8
        calls=0
        def __init__(self,**kwargs): pass
        def get_json(self,url):
            Client.calls+=1
            raise AccessRefused('HTTP 403')
        def close(self): pass
    with pytest.raises(AccessRefused): check_geoblock(tmp_cfg,Client)
    assert Client.calls==1
    assert sum(x['bytes'] for x in json.loads(tmp_cfg.path('data','download_ledger.json').read_text())['entries'])==8


def test_diagnostic_scope_requires_specific_reviewed_provider_evidence(tmp_cfg):
    from appl.em1_paper.access import require_diagnostic_access
    path=tmp_cfg.path('reports','em1_operational','access_policy_audit.json')
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'diagnostic_scope_verified':True}))
    with pytest.raises(RuntimeError,match='scope is unverified'): require_diagnostic_access(tmp_cfg)
    evidence={'scope':'automated_public_gamma_clob_research_current_jurisdiction','authority':'provider',
              'reference_https':'https://provider.example/evidence','sha256':'a'*64,'reviewed_utc':'2020-01-01T00:00:00Z'}
    path.write_text(json.dumps({'diagnostic_scope_verified':True,'diagnostic_scope_evidence':evidence}))
    assert len(require_diagnostic_access(tmp_cfg))==64
    path.write_text(json.dumps({'diagnostic_scope_verified':True,'diagnostic_scope_evidence':evidence | {'authority':'unknown'}}))
    with pytest.raises(RuntimeError,match='scope is unverified'): require_diagnostic_access(tmp_cfg)


def test_diagnostic_access_failure_precedes_state_and_network(tmp_cfg,monkeypatch,tmp_path):
    from types import SimpleNamespace
    from appl.em1_paper import orchestrator
    class Client:
        def __init__(self,*args,**kwargs): raise AssertionError('network must not start')
    monkeypatch.setattr(orchestrator,'ReadOnlyClient',Client)
    args=SimpleNamespace(minutes=1,max_markets=1,max_mb=1,state=str(tmp_path/'blocked.db'),resume=False)
    with pytest.raises(RuntimeError,match='scope is unverified'): orchestrator.run(tmp_cfg,args)
    assert not (tmp_path/'blocked.db').exists()
    assert not tmp_cfg.path('data','download_ledger.json').exists()


def test_cli_reports_unverified_scope_without_traceback(tmp_cfg,tmp_path,capsys):
    from types import SimpleNamespace
    from appl.__main__ import cmd_em1_paper
    args=SimpleNamespace(minutes=1,max_markets=1,max_mb=1,state=str(tmp_path/'blocked.db'),resume=False)
    assert cmd_em1_paper(tmp_cfg,args)==2
    assert 'scope is unverified' in capsys.readouterr().out
    assert not (tmp_path/'blocked.db').exists()
