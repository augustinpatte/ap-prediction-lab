"""Information-availability timeline: no upstream timestamp stands in for a receipt time (section 7)."""
import pytest

from appl.v31 import timing as T


def test_block_time_alone_is_never_a_usable_time():
    with pytest.raises(T.NoReceiptTime):
        T.usable_at(T.InfoTimes(block_time_s=1000))


def test_usable_time_is_the_latest_local_step_not_the_block_time():
    t = T.InfoTimes(block_time_s=1000, local_recv_wall_ms=1_040_000, normalized_wall_ms=1_040_200, engine_ready_wall_ms=1_041_000)
    assert T.usable_at(t) == 1_041_000 and T.usable_at(t) > t.block_time_s * 1000


def test_simultaneous_events_are_grouped_without_inventing_an_order():
    ev = [{"id": "a", "ts_ms": 5000}, {"id": "b", "ts_ms": 5000}, {"id": "c", "ts_ms": 4000}]
    g = T.group_simultaneous(ev, resolution_ms=1000)
    assert [sorted(e["id"] for e in grp) for grp in g] == [["c"], ["a", "b"]]
    g2 = T.group_simultaneous([{"id": "x", "ts_ms": 5100}, {"id": "y", "ts_ms": 5900}], resolution_ms=1000)
    assert len(g2) == 1                                  # both inside one second: the source cannot order them


def test_out_of_order_arrivals_are_flagged_by_arrival_position():
    arr = [{"ts_ms": 10}, {"ts_ms": 30}, {"ts_ms": 20}, {"ts_ms": 40}, {"ts_ms": 35}]
    assert T.out_of_order(arr) == [2, 4]
