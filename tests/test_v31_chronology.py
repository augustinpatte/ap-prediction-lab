"""Chronological evaluation boundaries (audit finding 1, section 10)."""
import numpy as np
import pytest

from appl.v31 import chronology as C


def test_equal_timestamp_is_not_usable_because_one_second_order_is_unknowable():
    assert not C.usable_for_training(1000, 1000) and C.usable_for_training(999, 1000) and not C.usable_for_training(1001, 1000)


def test_closure_before_the_decision_is_not_enough_if_the_outcome_became_known_after_it():
    closed, resolved = 900, 1100                      # market closed at 900, final resolution recorded at 1100
    assert C.usable_for_training(closed, 1000)        # judged by closure alone it would (wrongly) look usable
    assert not C.usable_for_training(C.outcome_known_ts(closed, resolved), 1000)


def test_a_disputed_market_without_a_resolution_time_gets_a_margin_not_the_closed_time():
    t = C.outcome_known_ts(1000, None, was_disputed=True, dispute_margin_s=7 * 86400)
    assert t == 1000 + 7 * 86400 and C.outcome_known_ts(1000, None, was_disputed=False) == 1000


def test_unknown_times_exclude_the_row():
    assert C.outcome_known_ts(None, None) is None and not C.usable_for_training(None, 10 ** 9)


def test_training_mask_is_strict_and_handles_missing():
    m = C.training_mask([100, 999, 1000, 1001, None], 1000)
    assert list(m) == [True, True, False, False, False]


def test_a2_style_evaluation_is_labelled_retrospective_not_forward():
    # training outcomes known as late as 2026-09 (unix 1.79e9), test decisions in 2025 (1.75e9): training is in the FUTURE of the test
    assert C.retrospective_label(1_790_000_000, 1_749_000_000, 1_751_000_000) == "retrospective_disjoint_period"
    assert C.retrospective_label(1_700_000_000, 1_749_000_000, 1_751_000_000) == "forward_chronological"
