from appl.em1_paper.market_metadata import compare_market_info


def test_cross_checks_identity_parameters_and_curve_without_conflating_bps():
    gamma={'clobTokenIds':['1','2'],'outcomes':['A','B'],'orderPriceMinTickSize':.01,'orderMinSize':5,
           'feesEnabled':True,'feeSchedule':{'rate':.05,'exponent':1}}
    clob={'t':[{'t':'1','o':'A'},{'t':'2','o':'B'}], 'mts':.01,'mos':5,'fd':{'r':.05,'e':1},'tbf':1000}
    result=compare_market_info(gamma,clob)
    assert result['verified'] and result['fee_rate']==.05 and result['taker_base_fee_bps']==1000
    assert not compare_market_info(gamma,clob | {'t':list(reversed(clob['t']))})['verified']
    assert not compare_market_info(gamma,clob | {'fd':{'r':.05,'e':2}})['verified']
    assert not compare_market_info(gamma,clob | {'mts':.001})['verified']
    assert not compare_market_info(gamma | {'feeSchedule':None},clob)['verified']
    assert not compare_market_info(gamma | {'orderPriceMinTickSize':'NaN'},clob)['verified']
    assert not compare_market_info(gamma | {'orderMinSize':'Infinity'},clob)['verified']
    assert not compare_market_info(gamma,clob | {'fd':{'r':'NaN','e':1}})['verified']


def test_market_info_read_uses_exact_condition_and_rejects_wrong_identity():
    import pytest
    from appl.em1_paper.market_metadata import observe_market_info
    cid='0x'+'ab'*32
    gamma={'conditionId':cid,'clobTokenIds':['1','2'],'outcomes':['A','B'],
           'feesEnabled':False}
    class Client:
        def get_json(self,url):
            assert url.endswith(cid)
            return {'t':[{'t':'1','o':'A'},{'t':'2','o':'B'}], 'mts':.01,'mos':5,'fd':{'r':0}}
    assert observe_market_info(Client(),cid,gamma)['verified']
    assert not compare_market_info(gamma,{'t':[{'t':'1','o':'A'},{'t':'2','o':'B'}], 'mts':.01,'mos':5})['verified']
    with pytest.raises(ValueError): observe_market_info(Client(),cid,gamma | {'conditionId':'wrong'})
