"""Regression tests for the identity-level holdout guard (date-only guard let identity and related-series cases through)."""
import json

from appl.multi_strategy.holdout_identity import ProtectedRegistry, classify, series_stem, slug_family


def _reg(tmp_path):
    ev = {'id': '77', 'slug': 'elon-musk-of-tweets-november-14-november-21',
          'markets': [{'conditionId': '0xAB', 'clobTokenIds': json.dumps(['t1', 't2']), 'outcomePrices': '["1","0"]'}]}
    p = tmp_path / 'events.jsonl'
    p.write_text(json.dumps(ev) + '\n')
    return ProtectedRegistry.from_priceset_events(p)


def test_identity_is_refused_even_if_end_date_looks_safe(tmp_path):
    reg = _reg(tmp_path)
    ok, why = classify(reg, condition_id='0xab', token_ids=['t2'], event_id='77', slug='something-else-entirely-here',
                       scheduled_end='2026-12-20')
    assert not ok and {'identity:event', 'identity:condition', 'identity:token'} <= set(why)


def test_end_date_margin_and_missing_end(tmp_path):
    reg = _reg(tmp_path)
    assert not classify(reg, scheduled_end='2026-11-17T10:00:00Z', slug='a-b-c-d')[0]      # inside the 2-day margin
    assert not classify(reg, scheduled_end='2026-09-30', slug='a-b-c-d')[0]
    assert classify(reg, scheduled_end='2026-11-18', slug='a-b-c-d')[0]
    ok, why = classify(reg, slug='a-b-c-d')
    assert not ok and why == ['date:no_scheduled_end']


def test_related_recurring_series_is_flagged(tmp_path):
    reg = _reg(tmp_path)
    ok, why = classify(reg, scheduled_end='2026-12-05', slug='elon-musk-of-tweets-november-28-december-5')
    assert not ok and 'related:recurring_series' in why and 'related:slug_family' in why


def test_observation_inside_window_is_refused_even_for_a_later_end(tmp_path):
    reg = _reg(tmp_path)
    ok, why = classify(reg, scheduled_end='2026-12-20', slug='x-y-z-w', observation_dates=['2026-11-10'])
    assert not ok and why == ['observation:inside_window']
    assert classify(reg, scheduled_end='2026-12-20', slug='x-y-z-w', observation_dates=['2026-11-16'])[0]


def test_slug_keys():
    assert slug_family('a-b-c-d-e') == 'fam:a-b-c-d'
    assert series_stem('lowest-temperature-in-miami-on-november-16-2026-72-73f') == 'lowest-temperature-in-miami'
