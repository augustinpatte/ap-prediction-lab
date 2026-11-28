"""Economic relabeling is distinct from refitting the original first-outcome model."""
import numpy as np
import polars as pl
import pytest
from appl.entry_models.em1 import EM1
from appl.entry_models.pricing import ev_at, fee, price_ceiling
from appl.v4_em1.execution import decide, execute_first


def test_correctly_transformed_model_and_covariance():
    rng=np.random.default_rng(1024)
    a=rng.normal(size=(4,4)); sigma=a@a.T
    beta=np.array([-.2,1.1,.03,-.08]); transform=np.diag([-1,1,-1,-1])
    original=EM1(); original.cats=['sports','weather']; original.beta=beta; original.sigma=sigma
    swapped=EM1(); swapped.cats=original.cats; swapped.beta=transform@beta; swapped.sigma=transform@sigma@transform.T
    d=pl.DataFrame({'p':[.2,.73],'category':['sports','weather']}); inverse=pl.DataFrame({'p':[.8,.27],'category':['sports','weather']})
    p,se=original.predict(d); q,sq=swapped.predict(inverse)
    assert np.allclose(q,1-p) and np.allclose(se,sq)
    unchanged,_=original.predict(inverse)
    assert not np.allclose(unchanged,1-p)


def test_economic_contract_is_invariant_under_side_relabel():
    p=.67; se=.03; ask=.52; rate=.05; token='token-1'; outcome=1
    old={'A':(token,p,ask,outcome),'B':('token-2',1-p,.49,1-outcome)}
    new={'B':old['A'],'A':old['B']}
    def value(v):
        tok,prob,price,y=v
        return tok,price_ceiling(prob,se,1,rate),ev_at(prob,price,rate),y-price-fee(price,rate)
    assert value(old['A'])==value(new['B'])


class Model:
    def in_range(self,d): return [True]
    def predict(self,d): return [np.array([.75]),np.array([.01])]


def test_latency_variants_and_strict_first_book():
    books={'A':{'verified':True,'received_at':100,'bids':[(.48,50)],'asks':[(.49,50)]},'B':{'verified':True,'received_at':100,'bids':[(.50,50)],'asks':[(.51,50)]}}
    fast=decide(Model(),.5,'sports','1h',100,books,.05,latency_s=300)
    slow=decide(Model(),.5,'sports','1h',100,books,.05)
    assert fast['earliest_exec_ts']==400 and slow['earliest_exec_ts']==700
    book={**books['A'],'received_at':400}
    assert execute_first(fast,[{'observed_ts':400,'book':book,'accepting_orders':True}],10)['executed']
    assert not execute_first(slow,[{'observed_ts':400,'book':book,'accepting_orders':True}],10)['executed']
    assert not execute_first(fast,[{'observed_ts':461,'book':{**book,'received_at':461},'accepting_orders':True}],10)['executed']
    with pytest.raises(ValueError):decide(Model(),.5,'sports','1h',100,books,.05,latency_s=301)
