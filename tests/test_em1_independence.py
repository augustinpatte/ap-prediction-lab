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
