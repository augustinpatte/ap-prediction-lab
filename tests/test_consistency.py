import numpy as np

from appl.consistency import checks as ck


def row(cid, q, event="e1", end=1_800_000_000):
    return {"cid": cid, "event_id": event, "yes_no_labels": True, "end_ts": end, "question": q}


def test_settlement_record_parses_by_dates_and_stems():
    a = ck.parse_contract(row("a", "Will Bitcoin hit $100k by March 31, 2026?"), True)
    b = ck.parse_contract(row("b", "Will Bitcoin hit $100k by June 30, 2026?"), True)
    assert a.says_by and b.says_by and a.stem == b.stem and a.named_date == (2026, 3, 31)
    c = ck.parse_contract(row("c", "Will Bitcoin hit $100k on June 30, 2026?"), True)
    assert not c.says_by                     # 'on' a date is not a nested 'by' contract
    d = ck.parse_contract(row("d", "Will Bitcoin hit $120k by June 30, 2026?"), True)
    assert d.stem != b.stem                  # different threshold: not the same contract family
    assert ck.parse_contract(row("e", "Who wins the election?"), True).stem is None


def test_basket_arithmetic_direction_comes_from_prices_only_and_costs_hurt():
    obj = object.__new__(ck.Consistency)
    obj.costs = {"fee_rate_by_category": {"other": 0.05}}
    r = {"cat": "other", "S": 0.90, "prices": [0.3, 0.3, 0.3], "ys": [1, 0, 0]}
    gross = obj.basket_pnl(r, 0.0, 0.0)
    assert abs(gross - (1 - 0.9)) < 1e-12                   # buy every YES, exactly one pays 1
    assert obj.basket_pnl(r, 0.01, 1.0) < gross - 0.03      # three legs, each costs half-spread plus fee
    r2 = {"cat": "other", "S": 1.20, "prices": [0.4, 0.4, 0.4], "ys": [0, 1, 0]}
    assert abs(obj.basket_pnl(r2, 0.0, 0.0) - 0.20) < 1e-12  # buy every NO: pays 2 for a cost of 1.8
    r3 = {"cat": "other", "S": 1.20, "prices": [0.4, 0.4, 0.4], "ys": [1, 1, 0]}
    assert obj.basket_pnl(r3, 0.0, 0.0) < 0                 # two winners: the 'exhaustive' structure failed
