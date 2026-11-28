"""Reporting accuracy (section 13)."""
import polars as pl

from appl.v3 import pipeline as P
from appl.v31 import inventory


def test_eligible_count_is_not_the_number_of_economically_eligible_decisions():
    """A journal where most observations have a model but no positive EV: 'valid inputs' must not be read as 'opportunities'."""
    rows = [{"accepted": False, "reason": "input_outside_valid_range"}] * 4 + [{"accepted": False, "reason": "no_positive_ev_at_decision"}] * 5 + \
           [{"accepted": False, "reason": "assumed_ask_above_ceiling"}] * 1 + [{"accepted": True, "reason": "ask_at_or_below_ceiling"}] * 2
    t = P.rejection_table(pl.DataFrame(rows))
    valid_inputs = t["observed"] - t["rejected_by_reason"]["input_outside_valid_range"]
    assert t["observed"] == 12 and valid_inputs == 8 and t["accepted"] == 2 and valid_inputs > t["accepted"]


def test_inventory_placeholders_are_filled_from_measurements_and_a_missing_number_stays_visible():
    out = inventory.render({"a": ["x <<n>> y", {"b": "<<missing>>"}]}, {"n": 7})
    assert out["a"][0] == "x 7 y" and out["a"][1]["b"] == "<<missing:MISSING>>"


def test_inventory_covers_every_field_the_brief_names():
    names = " ".join(f["field"] for f in inventory.FIELDS).lower()
    for needle in ("creation", "scheduled", "trading closure", "resolution", "settlement", "last traded", "midpoint", "best bid", "historical price", "transaction size",
                   "token identity", "participant", "maker/taker", "fees", "position balances", "market status"):
        assert needle in names, needle
    for f in inventory.FIELDS:
        for k in ("endpoint", "definition", "type", "timestamp_semantics", "coverage", "missing", "update", "anomalies", "kind", "historical_availability"):
            assert f.get(k) or f.get("pagination") is not None or k in f, (f["field"], k)
