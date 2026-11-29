from appl.em1_paper.independence import OverlapManifest, screen


def manifest(**kwargs):
    values={'conditions':frozenset({'old'}),'events':frozenset({'old-event'}),
            'tokens':frozenset({'old-token'}),'related_groups':frozenset({'old-group'}),
            'complete_dimensions':frozenset({'conditions','events','tokens','related_groups'}),
            'sources':(), 'decision_cutoff':100}
    return OverlapManifest(**(values | kwargs))


def test_independence_requires_all_dimensions_and_later_period():
    m={'id':'new','event_id':'new-event','tokens':['a','b'],'related_event':'new-group'}
    assert screen(m,101,[manifest()])['status']=='CONFIRMED_INDEPENDENT'
    assert screen(m,100,[manifest()])['status']=='OVERLAP'
    assert screen(m | {'tokens':['old-token','b']},101,[manifest()])['status']=='OVERLAP'
    assert screen(m | {'related_event':None},101,[manifest()])['status']=='UNKNOWN_INDEPENDENCE'
    assert screen(m,101,[manifest(complete_dimensions=frozenset({'conditions'}))])['status']=='UNKNOWN_INDEPENDENCE'


def test_prior_diagnostic_tokens_are_screened_but_cannot_prove_independence(tmp_path):
    import json
    import pytest
    from appl.em1_paper.independence import from_token_manifests
    path=tmp_path/'identities.json';condition='0x'+'ab'*32
    path.write_text(json.dumps([{'condition_id':condition.upper().replace('0X','0x'),
                                 'token':'11','token_other':'22','price_at_selection':.4}]))
    prior=from_token_manifests([path])
    assert prior.conditions==frozenset({condition}) and prior.tokens==frozenset({'11','22'})
    assert prior.decision_cutoff is None and not prior.complete_dimensions
    candidate={'id':'0x'+'cd'*32,'event_id':'new','tokens':['11','33'],'related_event':'group'}
    assert screen(candidate,1000,[prior])['status']=='OVERLAP'
    assert screen(candidate | {'tokens':['0011','33']},1000,[prior])['status']=='OVERLAP'
    assert screen(candidate | {'id':condition.upper(),'tokens':['44','55']},1000,[prior])['status']=='OVERLAP'
    assert screen(candidate | {'tokens':['44','55']},1000,[prior])['status']=='UNKNOWN_INDEPENDENCE'
    path.write_text(json.dumps([{'condition_id':condition,'token':'11','token_other':'bad'}]))
    with pytest.raises(ValueError,match='token identifier'): from_token_manifests([path])
