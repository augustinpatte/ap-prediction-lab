import json
from pathlib import Path

import pytest

from appl.entry_models.em1 import Bundle
from appl.em1_paper.engine import Engine


@pytest.fixture
def bundle():
    manifest = json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    return Bundle.from_state(manifest['body']['entry_model'])


def market(id='m', event='e', end=10000):
    return {'id':id,'event_id':event,'end':end,'category':'politics','tokens':['111','222'],'outcomes':['Yes','No']}


def book(t, quantity=1000, verified=True):
    return {'verified':verified,'received_at':t,'bids':[[.09,quantity]],'asks':[[.1,quantity]]}


def evaluate(e, m='m', end=10000, reference=True):
    due=end-3600
    r={'value':.5,'source':'synthetic original convention','convention':'original','timestamp':due,'received_at':due} if reference else None
    return e.evaluate(m,'1h',due,r,{'A':book(due),'B':book(due)},True)


def test_complete_lifecycle_and_restart(tmp_path,bundle):
    path=tmp_path/'state.db'; e=Engine(path,bundle)
    e.admit(market(),0)
    rows=evaluate(e)
    assert len(rows)==6 and rows[0]['accepted'] and len(rows[0]['candidates'])==2
    assert e.evaluate('m','1h',6400,None,{},True)==[]
    ident='P0-T300:m:1h'
    fill=e.attempt(ident,'snapshot',book(6700),6700,True)
    assert fill['executed']
    assert e.attempt(ident,'snapshot',book(6700),6700,True)==fill
    assert e.report('P0-T300',6700)['cash'] < 1000
    e.close()
    e=Engine(path,bundle)
    assert e.report('P0-T300',6800)['pending_positions']==1
    assert not e.settle(ident, {'final':False})
    evidence={'final':True,'settlement_available':True,'source':'synthetic','received_at':10001,'winning_token':'111' if fill['side']=='A' else '222'}
    assert e.settle(ident,evidence)
    assert not e.settle(ident,evidence)
    result=e.report('P0-T300',10001)
    assert result['settled_positions']==1 and result['pending_positions']==0
    assert result['cash']==pytest.approx(1000-fill['total_acquisition_cost']+fill['shares'])
    assert result['financial']['max_drawdown_marked'] is None
    e.close()


def test_rejections_and_schedule_change(tmp_path,bundle):
    e=Engine(tmp_path/'s.db',bundle); e.admit(market(),0)
    e.admit(market(end=11000),100)
    assert e.db.execute("SELECT due FROM schedules WHERE horizon='1h'").fetchone()[0]==7400
    assert evaluate(e,end=11000,reference=False)[0]['reason']=='missing_valid_original_reference'
    assert e.db.execute("SELECT status FROM schedules WHERE horizon='30d'").fetchone()[0]=='missed'
    e.close()


def test_invalid_book_insufficient_depth_cash_and_caps(tmp_path,bundle):
    e=Engine(tmp_path/'s.db',bundle); e.admit(market(),0); evaluate(e)
    assert e.attempt('P0-T300:m:1h','b',book(6700,verified=False),6700,True) is None
    assert e.attempt('P0-T300:m:1h','b',book(6701,quantity=1),6701,True)['reason']=='insufficient_depth_or_budget'
    e.db.execute("UPDATE cash SET amount=0 WHERE arm='P1-T300'"); e.db.commit()
    assert e.attempt('P1-T300:m:1h','c',book(6700),6700,True)['reason']=='cash_shortage'
    p={'market':'other','event_id':'e','total_acquisition_cost':50}
    e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('existing','P2-T300','other','e',json.dumps(p)));e.db.commit()
    assert e.attempt('P2-T300:m:1h','d',book(6700),6700,True)['reason']=='event_cap'
    e.close()


def test_unresolved_and_one_open_market(tmp_path,bundle):
    e=Engine(tmp_path/'s.db',bundle); e.admit(market(),0); evaluate(e)
    fill=e.attempt('P1-T300:m:1h','one',book(6700),6700,True)
    assert fill['executed']
    # A separately scheduled horizon cannot open the same market while it remains unresolved.
    e.db.execute("INSERT INTO decisions VALUES (?,?,?,?,?)",('P1-T300:m:6h','m','6h','P1-T300',e.db.execute("SELECT payload FROM decisions WHERE id='P1-T300:m:1h'").fetchone()[0]));e.db.commit()
    assert e.attempt('P1-T300:m:6h','two',book(6700),6700,True)['reason']=='single_open_market'
    assert not e.settle('P1-T300:m:1h',{'final':True,'settlement_available':False,'source':'synthetic','received_at':10001,'winning_token':'111'})
    assert e.report('P1-T300',10001)['committed'] == pytest.approx(fill['total_acquisition_cost'])
    e.close()


def test_no_eligible_side(tmp_path,bundle):
    e=Engine(tmp_path/'s.db',bundle); e.admit(market(),0)
    due=6400; bad={'verified':True,'received_at':due,'bids':[[.97,100]],'asks':[[.99,100]]}
    ref={'value':.5,'source':'synthetic','convention':'original','timestamp':due,'received_at':due}
    rows=e.evaluate('m','1h',due,ref,{'A':bad,'B':bad},True)
    assert rows[0]['reason']=='no_eligible_side'
    assert not any(c['eligible'] for c in rows[0]['candidates'])
    e.close()


def test_side_selection_matches_reference_before_spread_filter(tmp_path):
    from appl.v4_em1.execution import decide
    class Model:
        def in_range(self, frame): return [True]
        def predict(self, frame): return [0.5], [0.0]
    class BundleStub:
        models = {'1h': Model()}
    e = Engine(tmp_path/'parity.db', BundleStub())
    e.admit(market(), 0)
    books = {'A': {'verified': True, 'received_at': 6400, 'bids': [[.16, 100]], 'asks': [[.20, 100]]},
             'B': {'verified': True, 'received_at': 6400, 'bids': [[.29, 100]], 'asks': [[.30, 100]]}}
    ref = {'value': .5, 'source': 'synthetic', 'convention': 'original', 'timestamp': 6400, 'received_at': 6400}
    actual = e.evaluate('m', '1h', 6400, ref, books, True)[0]
    expected = decide(Model(), .5, 'politics', '1h', 6400, books, .01, latency_s=300)
    assert actual['side'] == expected['side'] == 'A'
    assert actual['accepted'] == expected['accepted'] is False
    assert actual['reason'] == expected['reason'] == 'half_spread_exceeds_one_cent'
    e.close()


def test_report_uses_persisted_settlement_and_holding_period(tmp_path, bundle):
    e = Engine(tmp_path/'report.db', bundle)
    e.admit(market(), 0)
    evaluate(e)
    ident = 'P0-T300:m:1h'
    fill = e.attempt(ident, 'book', book(6700), 6700, True)
    e.report('P0-T300', 6700)
    assert e.settle(ident, {'final':True, 'settlement_available':True, 'source':'synthetic',
                            'received_at':10000, 'winning_token':fill['token_id']})
    report = e.report('P0-T300', 10000)
    assert report['settled_proceeds'] == pytest.approx(fill['shares'])
    assert report['realized_pnl'] == pytest.approx(fill['shares'] - fill['total_acquisition_cost'])
    assert report['average_holding_seconds'] == report['median_holding_seconds'] == 3300
    assert report['financial']['event_weighted_return'] is None
    e.close()


def test_market_registry_rejects_token_reassignment_and_records_end_changes(tmp_path, bundle):
    e = Engine(tmp_path/'identity.db', bundle)
    e.admit(market(), 0)
    e.admit(market(end=11000), 100)
    assert e.db.execute('SELECT count(*) FROM identity_history').fetchone()[0] == 2
    changed = market()
    changed['tokens'] = ['222', '111']
    with pytest.raises(ValueError, match='conflicting market identity'):
        e.admit(changed, 200)
    with pytest.raises(ValueError, match='token already belongs'):
        e.admit(market(id='other'), 200)
    assert e.db.execute('SELECT count(*) FROM markets').fetchone()[0] == 1
    e.close()
