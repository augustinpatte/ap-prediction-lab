import json
from appl.em1_paper.observation_service import ObservationService


def test_rest_and_websocket_protocols_remain_separate():
    service=ObservationService()
    raw={'event_type':'book','asset_id':'1','timestamp':'100000','hash':'h',
         'bids':[{'price':'.4','size':'10'}],'asks':[{'price':'.5','size':'10'}]}
    frame=service.on_ws_frame(json.dumps(raw),100000,1)
    assert frame[0]['protocol']=='WS-DIAGNOSTIC' and not frame[0]['execution_eligible']
    book_raw={'asset_id':'1','market':'c','timestamp':'100000','hash':'h','tick_size':'.01',
              'min_order_size':'1','bids':raw['bids'],'asks':raw['asks']}
    book,error=service.rest_book(book_raw,'1','c',100,100)
    assert error is None and book['protocol']=='REST-SNAPSHOT-DIAGNOSTIC'
    comparison=service.compare_nonatomic('1',book)
    assert comparison['agrees'] and comparison['non_atomic']
    assert service.stream.assets['1'].needs_reconcile and not comparison['stream_execution_eligible']
    service.on_reconnect()
    assert service.checkpoint()['ws_execution_eligible'] is False
