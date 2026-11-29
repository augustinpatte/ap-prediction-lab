import pytest
from appl.em1_paper.clock_quality import server_offset, check_observation


def test_offset_interval_and_jump_detection():
    result=server_offset(101,100,102,50,52)
    assert result['offset_seconds']==0 and result['uncertainty_seconds']==2.0
    with pytest.raises(ValueError,match='clock jump'): server_offset(101,100,103,50,52)
    with pytest.raises(ValueError,match='too slow'): server_offset(102,100,104,50,54)


def test_freshness_and_cutoff_use_uncertainty():
    args=dict(exchange_time=99,receipt_wall=100,receipt_mono=5,normalized_mono=6,cutoff=100,offset=0,uncertainty=.5)
    assert check_observation(**args)['valid']
    assert check_observation(**(args | {'cutoff':99}))['reason']=='received_after_cutoff'
    assert check_observation(**(args | {'exchange_time':110}))['reason']=='future_exchange_time'
    assert check_observation(**(args | {'exchange_time':40}))['reason']=='stale_or_uncertain_exchange_time'
    assert check_observation(**(args | {'normalized_mono':4}))['reason']=='nonmonotonic_processing'


def test_server_time_observation_uses_bracketed_clock():
    from appl.em1_paper.clock_quality import measure_server_time
    class Clock:
        wall=100.; mono=50.
        def time(self): return self.wall
        def monotonic(self): return self.mono
    clock=Clock()
    class Client:
        def get_json(self,url):
            clock.wall+=.2;clock.mono+=.2
            return 100
    sample=measure_server_time(Client(),clock)
    assert sample['rtt_seconds']==pytest.approx(.2)
    assert sample['offset_seconds']==pytest.approx(-.1)


def test_clock_jump_between_server_samples_is_detected():
    from appl.em1_paper.clock_quality import compare_clock_samples
    previous={'request_wall_end':100,'request_mono_end':50}
    assert compare_clock_samples(previous,{'request_wall_end':110,'request_mono_end':60})['wall_monotonic_difference']==0
    with pytest.raises(ValueError,match='clock jump'):
        compare_clock_samples(previous,{'request_wall_end':120,'request_mono_end':60})
