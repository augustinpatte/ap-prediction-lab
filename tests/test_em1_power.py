import pytest
from appl.em1_paper.power import event_sample_size, design_effect


def test_event_count_and_effective_sample_size():
    assert event_sample_size(.9346269787073687,.03)==7619
    assert design_effect([1,1,1,1])==4
    assert design_effect([1,2,3])==pytest.approx(36/14)
    with pytest.raises(ValueError): design_effect([0,1])
