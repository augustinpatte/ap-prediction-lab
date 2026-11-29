import json,sqlite3
from appl.em1_paper.quality import summarize_quality


def test_observation_quality_aggregates_without_returning_raw_books():
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE observations (received REAL,payload TEXT)')
    book={'bids':[[.4,5]],'asks':[[.42,5]]}
    db.execute('INSERT INTO observations VALUES (?,?)',(10,json.dumps({'book':book})))
    db.execute('INSERT INTO observations VALUES (?,?)',(11,json.dumps({'error':'stale_quote'})))
    db.execute('INSERT INTO observations VALUES (?,?)',(12,json.dumps({'error':'ab_receipt_skew','wall_skew_seconds':3})))
    d=[{'candidates':[{'side':'A','eligible':True,'spread_eligible':True},
                      {'side':'B','eligible':False,'spread_eligible':True}]}]
    e=[{'observation_id':'book','execution_observed_ts':310,'execution_processed_at':312,'earliest_exec_ts':300},
       {'observation_id':None,'execution_observed_ts':400,'execution_processed_at':401,'earliest_exec_ts':300}]
    q=summarize_quality(db,d,e)
    assert q['observations']==3 and q['valid_books']==1 and q['errors']=={'stale_quote':1,'ab_receipt_skew':1}
    assert q['pair_wall_skews_seconds']==[3]
    assert q['side_eligibility']=={'A':1} and q['execution_delays_seconds']==[10]
    assert q['execution_processing_delays_seconds']==[12,101]
    assert abs(q['spreads'][0]-.02)<1e-12 and 'book' not in q
    db.close()
