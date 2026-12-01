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
    assert report['realized_gross_pnl'] == pytest.approx(fill['shares'] - fill['acquisition_notional'])
    assert report['realized_fees_assumed'] == pytest.approx(fill['fees'])
    assert report['realized_profit_concentration']['event']['net_pnl']['e'] == pytest.approx(report['realized_pnl'])
    assert report['realized_profit_concentration']['event']['largest_positive_share'] == 1
    assert report['average_holding_seconds'] == report['median_holding_seconds'] == 3300
    assert report['financial']['event_weighted_return'] == pytest.approx(89.91/10.09)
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


def test_concurrent_duplicate_acquisition_and_settlement_are_atomic(tmp_path,bundle):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    path=tmp_path/'concurrent.db';e=Engine(path,bundle);e.admit(market(),0);evaluate(e);e.close()
    gate=Barrier(2)
    def acquire(_):
        engine=Engine(path,bundle)
        try:
            gate.wait()
            return engine.attempt('P0-T300:m:1h','same',book(6700),6700,True)
        finally: engine.close()
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(acquire,range(2)))
    assert results[0]==results[1] and results[0]['executed']
    e=Engine(path,bundle)
    assert e.db.execute('SELECT count(*) FROM positions').fetchone()[0]==1
    cost=results[0]['total_acquisition_cost']
    assert e.report('P0-T300',6701)['cash']==pytest.approx(1000-cost)
    e.close()
    gate=Barrier(2)
    evidence={'final':True,'settlement_available':True,'source':'synthetic','received_at':10001,
              'winning_token':results[0]['token_id']}
    def settle(_):
        engine=Engine(path,bundle)
        try:
            gate.wait()
            return engine.settle('P0-T300:m:1h',evidence)
        finally: engine.close()
    with ThreadPoolExecutor(max_workers=2) as pool: settled=list(pool.map(settle,range(2)))
    assert sorted(settled)==[False,True]
    e=Engine(path,bundle)
    assert e.db.execute('SELECT count(*) FROM settlements').fetchone()[0]==1
    assert e.report('P0-T300',10001)['cash']==pytest.approx(1000-cost+results[0]['shares'])
    e.close()


def test_database_rejects_negative_cash_and_rolls_back(tmp_path,bundle):
    import sqlite3
    e=Engine(tmp_path/'invariant.db',bundle)
    with pytest.raises(sqlite3.IntegrityError,match='negative cash'):
        with e.db:
            e.db.execute("UPDATE cash SET amount=-0.01 WHERE arm='P0-T300'")
    assert e.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1000
    e.close()


def test_process_death_inside_cash_transaction_rolls_back(tmp_path,bundle):
    import subprocess,sys
    path=tmp_path/'crash.db';e=Engine(path,bundle);e.close()
    code='''import os,sqlite3,sys
con=sqlite3.connect(sys.argv[1])
con.execute("BEGIN IMMEDIATE")
con.execute("UPDATE cash SET amount=900 WHERE arm='P0-T300'")
os._exit(42)
'''
    result=subprocess.run([sys.executable,'-c',code,str(path)],check=False)
    assert result.returncode==42
    e=Engine(path,bundle)
    assert e.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1000
    assert e.db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    e.close()


@pytest.mark.parametrize('phase',['acquisition','settlement'])
def test_process_death_rolls_back_position_and_cash_together(tmp_path,bundle,phase):
    import json,subprocess,sys
    path=tmp_path/(phase+'.db');e=Engine(path,bundle)
    if phase=='settlement':
        with e.db:
            e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('p','P0-T300','m','e',json.dumps({'shares':20})))
            e.db.execute("UPDATE cash SET amount=988 WHERE arm='P0-T300'")
    e.close()
    code='''import os,sqlite3,sys
con=sqlite3.connect(sys.argv[1]);con.execute("BEGIN IMMEDIATE")
if sys.argv[2]=='acquisition':
 con.execute("INSERT INTO positions VALUES (?,?,?,?,?,0)",('p','P0-T300','m','e','{}'))
 con.execute("UPDATE cash SET amount=988 WHERE arm='P0-T300'")
else:
 con.execute("INSERT INTO settlements VALUES (?,?)",('p','{}'))
 con.execute("UPDATE positions SET settled=1 WHERE id='p'")
 con.execute("UPDATE cash SET amount=1008 WHERE arm='P0-T300'")
os._exit(42)
'''
    assert subprocess.run([sys.executable,'-c',code,str(path),phase],check=False).returncode==42
    e=Engine(path,bundle);cash=e.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]
    assert cash==(1000 if phase=='acquisition' else 988)
    assert e.db.execute('SELECT count(*) FROM settlements').fetchone()[0]==0
    assert e.db.execute('SELECT count(*) FROM positions WHERE settled=1').fetchone()[0]==0
    assert e.db.execute('SELECT count(*) FROM positions').fetchone()[0]==(0 if phase=='acquisition' else 1)
    e.close()


def test_current_fee_estimate_is_separate_from_historical_cost(tmp_path,bundle):
    e=Engine(tmp_path/'fees.db',bundle)
    m=market();m['current_market_info']={'verified':True,'fee_rate':.05}
    e.admit(m,0);evaluate(e)
    result=e.attempt('P0-T300:m:1h','b',book(6700),6700,True)
    assert result['executed']
    expected=sum(q*.05*p*(1-p) for p,q in result['levels'])
    assert result['current_fee_estimate_unrounded']==pytest.approx(expected)
    assert result['fees'] != pytest.approx(expected)
    assert 'rounding and timing not verified' in result['current_fee_estimate_note']
    e.close()


def test_first_valid_unfavorable_execution_cannot_be_skipped(tmp_path,bundle):
    e=Engine(tmp_path/'first.db',bundle);e.admit(market(),0);evaluate(e)
    unfavorable={'verified':True,'received_at':6700,'bids':[[.95,100]],'asks':[[.99,100]]}
    first=e.attempt('P0-T300:m:1h','unfavorable',unfavorable,6700,True)
    assert not first['executed']
    assert first['execution_observed_ts']==6700 and first['observed_ask']==.99
    assert first['observation_id']=='unfavorable' and first['remaining_depth_under_ceiling']==0
    assert e.attempt('P0-T300:m:1h','later',book(6701),6701,True)==first
    assert e.db.execute('SELECT count(*) FROM positions').fetchone()[0]==0
    e.close()


def test_signal_weights_are_fixed_at_decision(tmp_path,bundle):
    e=Engine(tmp_path/'weights.db',bundle);first=market();second=market(id='m2');second['tokens']=['333','444']
    e.admit(first,0);e.admit(second,0)
    one=evaluate(e)[0];two=evaluate(e,m='m2')[0]
    assert one['accepted'] and two['accepted']
    assert one['decision_weight']==1 and two['decision_weight']==pytest.approx(10/11)
    persisted=json.loads(e.db.execute("SELECT payload FROM decisions WHERE id='P0-T300:m:1h'").fetchone()[0])
    assert persisted['decision_weight']==1
    e.close()


def test_synthetic_settlement_rejects_missing_acquired_token(tmp_path,bundle):
    import json
    e=Engine(tmp_path/'missing-token.db',bundle);e.admit(market(),0)
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)',('p','P0-T300','m','e',json.dumps({'shares':10,'side':'A','total_acquisition_cost':5})))
    assert not e.settle('p',{'source':'synthetic','final':True,'settlement_available':True,'received_at':100,'winning_token':'111'})
    assert e.db.execute('SELECT count(*) FROM settlements').fetchone()[0]==0
    e.close()


def test_unchanged_metadata_keeps_pending_cutoff_and_changed_end_reopens_missed(tmp_path,bundle):
    e=Engine(tmp_path/'end.db',bundle);e.admit(market(end=10000),0)
    e.admit(market(end=10000),6401)
    assert e.db.execute("SELECT status FROM schedules WHERE horizon='1h'").fetchone()[0]=='pending'
    e2=market(id='other',event='other',end=1000);e2['tokens']=['333','444']
    e.admit(e2,0)
    assert e.db.execute("SELECT status FROM schedules WHERE market='other' AND horizon='1h'").fetchone()[0]=='missed'
    e2['end']=10000;e.admit(e2,100)
    assert e.db.execute("SELECT status FROM schedules WHERE market='other' AND horizon='1h'").fetchone()[0]=='pending'
    e.close()


def test_multilevel_execution_records_depth_slippage_and_cost(tmp_path,bundle):
    import json
    e=Engine(tmp_path/'depth.db',bundle)
    decision={'accepted':True,'arm':'P0-T300','market':'m','event_id':'e','side':'A','token_id':'1',
              'earliest_exec_ts':100,'ceiling':.6,'rate':.01,'candidates':[{'side':'A','ask':.35}]}
    with e.db:
        e.db.execute('INSERT INTO decisions VALUES (?,?,?,?,?)',('d','m','1h','P0-T300',json.dumps(decision)))
    b={'verified':True,'received_at':100,'bids':[[.3,100]],'asks':[[.4,10],[.5,12],[.7,100]]}
    result=e.attempt('d','b',b,100,True,min_shares=1)
    assert result['executed'] and result['shares']==pytest.approx(22)
    assert result['acquisition_notional']==pytest.approx(10)
    assert result['fees']==pytest.approx(.054)
    assert result['depth_slippage_per_share']==pytest.approx(10/22-.4)
    assert result['decision_to_execution_ask_change']==pytest.approx(.05)
    assert result['observed_depth_under_ceiling']==22
    with e.db:
        e.db.execute('INSERT INTO decisions VALUES (?,?,?,?,?)',('d2','m','6h','P0-T300',json.dumps(decision)))
    repeat=e.attempt('d2','b',b,100,True,min_shares=1)
    assert not repeat['executed'] and repeat['remaining_depth_under_ceiling']==0
    e.close()


@pytest.mark.parametrize('predicted,uncertainty,ask_a,ask_b,expected_side,accepted', [
    (.8, .02, .20, .35, 'A', True),
    (.2, .02, .35, .20, 'B', True),
    (.5, .02, .10, .20, 'A', True),  # both qualify; greater EV wins
    (.5, .02, .10, .10, 'A', True),  # exact EV tie preserves A-first order
    (.5, .02, .90, .90, 'A', False),
])
def test_frozen_reference_and_persistent_engine_side_parity(tmp_path, predicted, uncertainty,
                                                               ask_a, ask_b, expected_side, accepted):
    from appl.v4_em1.execution import decide
    class Model:
        def in_range(self, frame): return [True]
        def predict(self, frame): return [predicted], [uncertainty]
    class BundleStub:
        models = {'1h': Model()}
    engine=Engine(tmp_path/'side-parity.db',BundleStub())
    data=market() | {'outcomes':['Rain','Dry']}
    engine.admit(data,0)
    books={side:{'verified':True,'received_at':6400,'bids':[[ask-.01,100]],'asks':[[ask,100]]}
           for side,ask in [('A',ask_a),('B',ask_b)]}
    reference={'value':.5,'source':'synthetic','convention':'original','timestamp':6400,'received_at':6400}
    result=engine.evaluate('m','1h',6400,reference,books,True)[0]
    oracle=decide(Model(),.5,'politics','1h',6400,books,.01,latency_s=300)
    assert result['side']==oracle['side']==expected_side
    assert result['accepted']==oracle['accepted']==accepted
    assert result['p_hat']==pytest.approx(oracle['p_hat'])
    assert result['se']==pytest.approx(oracle['se'])
    assert result['ceiling']==pytest.approx(oracle['ceiling'])
    selected=next(c for c in result['candidates'] if c['side']==expected_side)
    assert selected['token_id']==('111' if expected_side=='A' else '222')
    assert selected['outcome_label']==('Rain' if expected_side=='A' else 'Dry')
    engine.close()


def test_related_event_exposure_reports_known_and_unknown_separately(tmp_path,bundle):
    engine=Engine(tmp_path/'related.db',bundle)
    engine.admit(market() | {'related_event':'series'},0)
    evaluate(engine)
    fill=engine.attempt('P0-T300:m:1h','snapshot',book(6700),6700,True)
    report=engine.report('P0-T300',6700)
    assert report['open_exposure_by_related_group']=={'series':pytest.approx(fill['total_acquisition_cost'])}
    assert report['open_exposure_unknown_related_group']==0
    engine.db.execute("UPDATE markets SET metadata=json_remove(metadata, '$.related_event') WHERE id='m'")
    engine.db.commit()
    report=engine.report('P0-T300',6701)
    assert report['open_exposure_by_related_group']=={}
    assert report['open_exposure_unknown_related_group']==pytest.approx(fill['total_acquisition_cost'])
    engine.close()


def test_engine_rejects_damaged_database_without_reinitializing_it(tmp_path,bundle):
    import sqlite3
    path=tmp_path/'damaged.db'
    engine=Engine(path,bundle);engine.admit(market(),0);engine.close()
    original=path.read_bytes()
    path.write_bytes(original[:200])
    damaged=path.read_bytes()
    with pytest.raises(sqlite3.DatabaseError): Engine(path,bundle)
    assert path.read_bytes()==damaged


def test_acquisition_rolls_back_engine_writes_when_cash_update_fails(tmp_path,bundle):
    import sqlite3
    path=tmp_path/'engine-acquisition-fault.db'
    engine=Engine(path,bundle);engine.admit(market(),0);evaluate(engine)
    with engine.db:
        engine.db.execute("CREATE TRIGGER injected_cash_failure BEFORE UPDATE ON cash BEGIN SELECT RAISE(ABORT,'injected failure'); END")
    ident='P0-T300:m:1h'
    with pytest.raises(sqlite3.IntegrityError,match='injected failure'):
        engine.attempt(ident,'snapshot',book(6700),6700,True)
    engine.close();engine=Engine(path,bundle)
    assert engine.db.execute('SELECT count(*) FROM executions WHERE id=?',(ident,)).fetchone()[0]==0
    assert engine.db.execute('SELECT count(*) FROM positions WHERE id=?',(ident,)).fetchone()[0]==0
    assert engine.db.execute('SELECT count(*) FROM liquidity').fetchone()[0]==0
    assert engine.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1000
    with engine.db: engine.db.execute('DROP TRIGGER injected_cash_failure')
    assert engine.attempt(ident,'snapshot',book(6700),6700,True)['executed']
    engine.close()


def test_settlement_rolls_back_engine_writes_when_cash_update_fails(tmp_path,bundle):
    import sqlite3
    path=tmp_path/'engine-settlement-fault.db'
    engine=Engine(path,bundle);engine.admit(market(),0);evaluate(engine)
    ident='P0-T300:m:1h';fill=engine.attempt(ident,'snapshot',book(6700),6700,True)
    balance=1000-fill['total_acquisition_cost']
    with engine.db:
        engine.db.execute("CREATE TRIGGER injected_cash_failure BEFORE UPDATE ON cash BEGIN SELECT RAISE(ABORT,'injected failure'); END")
    evidence={'final':True,'settlement_available':True,'source':'synthetic','received_at':10001,'winning_token':fill['token_id']}
    with pytest.raises(sqlite3.IntegrityError,match='injected failure'):
        engine.settle(ident,evidence)
    engine.close();engine=Engine(path,bundle)
    assert engine.db.execute('SELECT count(*) FROM settlements').fetchone()[0]==0
    assert engine.db.execute('SELECT settled FROM positions WHERE id=?',(ident,)).fetchone()[0]==0
    assert engine.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==pytest.approx(balance)
    with engine.db: engine.db.execute('DROP TRIGGER injected_cash_failure')
    assert engine.settle(ident,evidence)
    assert not engine.settle(ident,evidence)
    assert engine.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==pytest.approx(balance+fill['shares'])
    engine.close()


def test_offline_expired_short_latency_does_not_consume_long_latency(tmp_path,bundle):
    path=tmp_path/'offline-window.db';engine=Engine(path,bundle)
    engine.admit(market(),0);evaluate(engine);engine.close()
    engine=Engine(path,bundle)
    short='P0-T300:m:1h';long='P0-T600:m:1h'
    # T300 opens at 6700 and expires after 6760; no later quote may fill it.
    expired=engine.attempt(short,'expired',None,6761,False)
    assert not expired['executed'] and expired['reason']=='no_valid_post_latency_book'
    assert engine.attempt(short,'later',book(7000),7000,True)==expired
    assert engine.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1000
    # T600 opens at 7000 and remains an independent portfolio and window.
    filled=engine.attempt(long,'long-book',book(7000),7000,True)
    assert filled['executed'] and filled['execution_observed_ts']==7000
    assert engine.db.execute("SELECT count(*) FROM positions WHERE arm='P0-T600'").fetchone()[0]==1
    engine.close()


def test_cash_invariant_rejects_infinite_balance(tmp_path,bundle):
    import sqlite3
    engine=Engine(tmp_path/'nonfinite.db',bundle)
    with pytest.raises(sqlite3.IntegrityError,match='non-finite cash'):
        with engine.db: engine.db.execute("UPDATE cash SET amount=? WHERE arm='P0-T300'",(float('inf'),))
    with pytest.raises(sqlite3.IntegrityError):
        with engine.db: engine.db.execute("UPDATE cash SET amount=? WHERE arm='P0-T300'",(float('nan'),))
    assert engine.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1000
    engine.close()


def test_existing_nonfinite_cash_is_rejected_on_reopen(tmp_path,bundle):
    import sqlite3
    path=tmp_path/'legacy-invalid-cash.db';engine=Engine(path,bundle);engine.close()
    db=sqlite3.connect(path)
    db.execute('DROP TRIGGER cash_finite_update')
    db.execute("UPDATE cash SET amount=? WHERE arm='P0-T300'",(float('inf'),))
    db.commit();db.close()
    with pytest.raises(ValueError,match='invalid existing cash balance'):
        Engine(path,bundle)


def test_report_separates_theoretical_midpoint_from_bid_depth_value(tmp_path,bundle):
    engine=Engine(tmp_path/'marks.db',bundle);engine.admit(market(),0);evaluate(engine)
    fill=engine.attempt('P0-T300:m:1h','execution',book(6700),6700,True)
    observed=book(6800) | {'token_id':fill['token_id'],'condition_id':'m'}
    with engine.db:
        engine.db.execute('CREATE TABLE observations (market TEXT,side TEXT,started REAL,received REAL,payload TEXT)')
        engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)',('m',fill['side'],6800,6800,json.dumps({'book':observed})))
    report=engine.report('P0-T300',6800)
    assert report['theoretical_midpoint_coverage']==1
    assert report['theoretical_midpoint_equity']==pytest.approx(report['cash']+fill['shares']*.095)
    assert report['observed_gross_liquidation_proceeds']==pytest.approx(fill['shares']*.09)
    assert report['liquidation_value'] is None  # liquidation fees remain unknown
    from appl.em1_paper.status import inspect_state
    readonly=inspect_state(tmp_path/'marks.db',now=6800)['portfolios'][0]
    assert readonly['theoretical_midpoint_equity']==pytest.approx(report['theoretical_midpoint_equity'])
    assert readonly['theoretical_midpoint_coverage']==1
    assert readonly['observed_gross_liquidation_proceeds']==pytest.approx(report['observed_gross_liquidation_proceeds'])
    assert readonly['liquidation_valuation_coverage']==1
    stale=engine.report('P0-T300',6900)
    assert stale['theoretical_midpoint_equity'] is None and stale['theoretical_midpoint_coverage']==0
    engine.close()


def test_report_persists_complete_midpoint_history_and_sampled_drawdown(tmp_path,bundle):
    engine=Engine(tmp_path/'midpoint-history.db',bundle);engine.admit(market(),0);evaluate(engine)
    fill=engine.attempt('P0-T300:m:1h','execution',book(6700),6700,True)
    with engine.db:
        engine.db.execute('CREATE TABLE observations (market TEXT,side TEXT,started REAL,received REAL,payload TEXT)')
        observed={'verified':True,'received_at':6700,'token_id':fill['token_id'],'condition_id':'m',
                  'bids':[[.09,1000]],'asks':[[.10,1000]]}
        engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)',
            ('m',fill['side'],6700,6700,json.dumps({'book':observed})))
    first=engine.report('P0-T300',6700)
    assert first['theoretical_midpoint_coverage']==1
    assert first['sampled_theoretical_drawdown']['max_drawdown'] is None
    with engine.db:
        observed={'verified':True,'received_at':6750,'token_id':fill['token_id'],'condition_id':'m',
                  'bids':[[.05,1000]],'asks':[[.06,1000]]}
        engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)',
            ('m',fill['side'],6750,6750,json.dumps({'book':observed})))
    second=engine.report('P0-T300',6750)
    assert second['theoretical_midpoint_coverage']==1
    assert len(second['theoretical_midpoint_history'])==2
    history=second['theoretical_midpoint_history']
    expected=1-history[1]['equity']/history[0]['equity']
    assert second['sampled_theoretical_drawdown']['max_drawdown']==pytest.approx(expected)
    engine.close()


def test_execution_processing_after_window_cannot_backdate_fill(tmp_path,bundle):
    engine=Engine(tmp_path/'processing-timeout.db',bundle);engine.admit(market(),0);evaluate(engine)
    ident='P0-T300:m:1h'
    result=engine.attempt(ident,'book',book(6760),6760,True,processed_at=6761)
    assert not result['executed'] and result['reason']=='execution_processing_timeout'
    assert result['execution_observed_ts']==6760 and result['execution_processed_at']==6761
    assert engine.db.execute('SELECT count(*) FROM positions').fetchone()[0]==0
    assert engine.db.execute("SELECT amount FROM cash WHERE arm='P0-T300'").fetchone()[0]==1000
    engine.close()


def test_position_open_time_uses_actual_processing_time(tmp_path,bundle):
    engine=Engine(tmp_path/'processing-time.db',bundle);engine.admit(market(),0);evaluate(engine)
    ident='P0-T300:m:1h'
    result=engine.attempt(ident,'book',book(6700),6700,True,processed_at=6702)
    assert result['executed'] and result['execution_observed_ts']==6700 and result['execution_processed_at']==6702
    position=json.loads(engine.db.execute('SELECT payload FROM positions WHERE id=?',(ident,)).fetchone()[0])
    assert position['opened_at']==6702
    engine.close()


def test_strict_observations_require_execution_processing_time(tmp_path,bundle):
    engine=Engine(tmp_path/'strict-time.db',bundle,strict_observations=True)
    with pytest.raises(ValueError,match='require execution processing time'):
        engine.attempt('missing','book',None,6700,False)
    engine.close()


@pytest.mark.parametrize('change',[
    {'value':float('nan')},{'timestamp':float('nan')},{'received_at':float('inf')},
    {'timestamp':6401,'received_at':6400},{'value':True},{'source':''},
])
def test_invalid_reference_values_are_rejected_without_fabricated_journal(tmp_path,bundle,change):
    engine=Engine(tmp_path/'invalid-ref.db',bundle);engine.admit(market(),0)
    ref={'value':.5,'source':'synthetic','convention':'original','timestamp':6400,'received_at':6400} | change
    result=engine.evaluate('m','1h',6400,ref,{'A':book(6400),'B':book(6400)},True)[0]
    assert result['reason']=='missing_valid_original_reference'
    assert result['reference'] is None and result['reference_status']=='invalid_or_missing'
    assert 'p_hat' not in result
    assert json.loads(engine.db.execute("SELECT payload FROM decisions WHERE arm='P0-T300'").fetchone()[0])['reference'] is None
    engine.close()


def test_reference_and_prediction_probabilities_are_explicit_for_both_sides(tmp_path,bundle):
    engine=Engine(tmp_path/'both-probabilities.db',bundle);engine.admit(market(),0)
    result=evaluate(engine)[0]
    assert result['reference_probability_A']==.5 and result['reference_probability_B']==.5
    assert result['predicted_probability_A']==result['p_hat']
    assert result['predicted_probability_B']==pytest.approx(1-result['p_hat'])
    assert result['uncertainty']==result['se']
    engine.close()


def test_strict_original_reference_is_blocked_until_adapter_is_verified(tmp_path,bundle):
    engine=Engine(tmp_path/'strict-original.db',bundle,strict_observations=True);engine.admit(market(),0)
    ref={'value':.5,'source':'unverified','convention':'original','timestamp':6400,'received_at':6400}
    result=engine.evaluate('m','1h',6400,ref,{'A':book(6400),'B':book(6400)},True)[0]
    assert result['reason']=='original_reference_adapter_unverified' and not result['accepted']
    assert 'p_hat' not in result
    engine.close()


def test_nonfinite_market_and_invocation_times_fail_before_decision(tmp_path,bundle):
    engine=Engine(tmp_path/'invalid-time.db',bundle)
    with pytest.raises(ValueError,match='invalid market timing'): engine.admit(market(end=float('nan')),0)
    with pytest.raises(ValueError,match='invalid market timing'): engine.admit(market(),float('inf'))
    engine.admit(market(),0)
    with pytest.raises(ValueError,match='invalid model invocation time'):
        engine.evaluate('m','1h',float('nan'),None,{},True)
    assert engine.db.execute('SELECT count(*) FROM decisions').fetchone()[0]==0
    engine.close()


@pytest.mark.parametrize('variant,expected',[
    ('valid','awaiting_post_latency_book'),
    ('wrong_midpoint','diagnostic_reference_book_mismatch'),
    ('wrong_time','diagnostic_reference_book_mismatch'),
    ('wrong_protocol','unsupported_book_provenance'),
])
def test_strict_diagnostic_reference_is_bound_to_recorded_rest_book(tmp_path,bundle,variant,expected):
    from appl.em1_paper.public import validate_book
    engine=Engine(tmp_path/'strict-reference.db',bundle,strict_observations=True);engine.admit(market(),0)
    engine.db.execute('CREATE TABLE observations (market TEXT,side TEXT,started REAL,received REAL,payload TEXT)')
    books={}
    for side,token in [('A','111'),('B','222')]:
        raw={'asset_id':token,'market':'m','timestamp':'6400000','tick_size':'.01','min_order_size':'1',
             'bids':[{'price':'.09','size':'1000'}],'asks':[{'price':'.1','size':'1000'}]}
        value,error=validate_book(raw,token,'m',6400,6400);assert error is None
        value['protocol']='WS-DIAGNOSTIC' if variant=='wrong_protocol' and side=='B' else 'REST-SNAPSHOT-DIAGNOSTIC'
        books[side]=value
        engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)',('m',side,6400,6400,json.dumps({'book':value,'error':None})))
    engine.db.commit()
    reference={'value':.095,'source':'REST side A midpoint','convention':'midpoint_diagnostic','timestamp':6400,'received_at':6400}
    if variant=='wrong_midpoint': reference['value']=.2
    if variant=='wrong_time': reference.update(timestamp=6399,received_at=6399)
    result=engine.evaluate('m','1h',6400,reference,books,True,diagnostic=True)[0]
    assert result['reason']==expected
    assert ('p_hat' in result)==(variant=='valid')
    engine.close()


def test_allocation_arms_size_positions_from_initial_capital(tmp_path,bundle):
    arms=('S1-P0-T300','S5-P0-T300','S10-P0-T300')
    engine=Engine(tmp_path/'allocation.db',bundle,arms=arms);engine.admit(market(),0);evaluate(engine)
    assert engine.db.execute('SELECT count(*) FROM decisions').fetchone()[0]==3
    for arm,target in zip(arms,(10.,50.,100.)):
        fill=engine.attempt(f'{arm}:m:1h','execution',book(6700),6700,True)
        assert fill['executed']
        assert fill['acquisition_notional']==pytest.approx(target,rel=.02)
        assert f'${target:g}' in fill['allocation_basis']
    engine.close()


def test_larger_allocation_does_not_change_the_event_cap(tmp_path,bundle):
    engine=Engine(tmp_path/'event-cap.db',bundle,arms=('S10-P2-T300',))
    engine.admit(market(),0);evaluate(engine)
    first=engine.attempt('S10-P2-T300:m:1h','one',book(6700),6700,True)
    assert first['executed']
    engine.db.execute("INSERT INTO decisions VALUES (?,?,?,?,?)",('S10-P2-T300:m:6h','m','6h','S10-P2-T300',engine.db.execute("SELECT payload FROM decisions WHERE id='S10-P2-T300:m:1h'").fetchone()[0]))
    engine.db.commit()
    second=engine.attempt('S10-P2-T300:m:6h','two',book(6700),6700,True)
    assert second['reason']=='event_cap'
    engine.close()


def test_utilization_summary_is_time_weighted():
    from appl.em1_paper.engine import time_weighted_utilization
    marks=[{'timestamp':0,'committed':0.},{'timestamp':100,'committed':500.},{'timestamp':200,'committed':1000.}]
    result=time_weighted_utilization(marks,300,1000.)
    assert result['available']
    assert result['mean_utilization']==pytest.approx(.5)
    assert result['peak_utilization']==1.
    assert result['fraction_of_time_above_50pct']==pytest.approx(2/3)
    assert result['fraction_of_time_above_90pct']==pytest.approx(1/3)
    assert result['capital_days_deployed']==pytest.approx(150/86400)


def test_utilization_summary_refuses_nonmonotonic_history():
    from appl.em1_paper.engine import time_weighted_utilization
    marks=[{'timestamp':100,'committed':0.},{'timestamp':50,'committed':500.}]
    result=time_weighted_utilization(marks,200,1000.)
    assert not result['available']


def test_record_decision_refuses_incomplete_or_inconsistent_replay_input(tmp_path,bundle):
    engine=Engine(tmp_path/'replay-input.db',bundle,arms=('S1-P0-T300',));engine.admit(market(),0)
    with pytest.raises(ValueError, match='incomplete'):
        engine.record_decision('m','1h',6400,{'accepted':False,'reason':'x'})
    with pytest.raises(ValueError, match='side and token'):
        engine.record_decision('m','1h',6400,{'p_hat':.5,'se':.1,'accepted':True,
                                              'reason':'x','decision_ts':6400})
    engine.close()


def test_engine_rejects_duplicate_or_unsupported_arms(tmp_path,bundle):
    with pytest.raises(ValueError, match='invalid arm'):
        Engine(tmp_path/'dup.db',bundle,arms=('S1-P0-T300','S1-P0-T300'))
    with pytest.raises(ValueError, match='allocation'):
        Engine(tmp_path/'bad.db',bundle,arms=('S3-P0-T300',))
