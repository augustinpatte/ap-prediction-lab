from appl.v31.stream import StreamProcessor


def test_invalid_stream_change_invalidates_state_without_mutation():
    p=StreamProcessor()
    p.feed({'event_type':'book','asset_id':'1','timestamp':'1000','hash':'s',
            'bids':[{'price':'.4','size':'5'}],'asks':[{'price':'.6','size':'6'}]},1000,1)
    state=p.assets['1']; before=(dict(state.bids),dict(state.asks))
    result=p.feed({'event_type':'price_change','timestamp':'1001','price_changes':[
        {'asset_id':'1','side':'UNKNOWN','price':'.5','size':'2','hash':'x'}]},1001,2)
    assert result['classification']=='invalid_change_not_applied'
    assert state.needs_reconcile and (state.bids,state.asks)==before
