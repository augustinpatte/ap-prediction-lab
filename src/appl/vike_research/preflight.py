"""Bounded check, before the first daily run, of two things only a provider request can show about NEW contracts:

  * the recorded books of BOTH outcomes of Protocol V2 temperature markets, and whether one is the mirror of the other;
  * the rule text of one V2 market per admitted city, against the pinned rules.

Sample: observation dates 2026-12-04 and 2026-12-06, decision instants 2026-12-03 and 2026-12-05 14:00 UTC. Both are BEFORE the
reserved period. No outcome is requested and nothing is scored. About 25 requests, at most the 'preflight' cap, with the daily
reserve and the refusal latch of every other Vike call.

The daily command refuses to start without a passed result made under the current binding (amendment REPLAY-1-A9).
"""
from __future__ import annotations

import collections
import hashlib
import json
import math
from datetime import date, datetime, timedelta, timezone

from . import ROOT, binding, books, quotes, replay, rules, sample
from .client import Stop, Vike
from .discovery import cached_listings

OUT = ROOT / 'reports/vike_replay_readiness/v2_preflight.json'
DATES = (date(2026, 12, 4), date(2026, 12, 6))
SCHEMA = 2
MIN_PAIRED_SHARE = 0.25      # of all required contracts: both books quoted at the decision, and both at execution (A9)


class Blocked(RuntimeError):
    """The daily command may not start."""


def failures(record: dict, pinned: dict) -> list:
    """Why a recorded preflight does not pass, from its counts alone. Mirror equality is reported and never required."""
    b, r = record.get('books') or {}, record.get('rules') or {}
    why = []
    if record.get('stopped'):
        why.append(f"stopped: {record['stopped']}")
    unconfirmed = sorted(c for c in pinned if (r.get('by_city') or {}).get(c) != 'rules_confirmed')
    if unconfirmed:
        why.append(f'rules not confirmed for {len(unconfirmed)} of {len(pinned)} cities: {", ".join(unconfirmed)}')
    expected = len(DATES) * len(pinned)
    if b.get('contracts') != expected:
        why.append(f"books checked for {b.get('contracts')} of {expected} required contracts")
    if b.get('incomplete_windows') != 0:
        why.append('a quote window was not completely read')
    needed = math.ceil(MIN_PAIRED_SHARE * expected)
    for key, when in (('paired_decision', 'at the decision'), ('paired_execution', 'at execution')):
        got = (b.get(key) or {}).get('true', 0)
        if got < needed:
            why.append(f'both books observed {when} for {got} contracts, {needed} needed')
    return why


def require(fingerprint: str) -> dict:
    """The recorded preflight if it passed under this binding; Blocked otherwise. Reads one file, requests nothing."""
    if not OUT.exists():
        raise Blocked('preflight has not been run: scripts/vike_research.py preflight')
    try:
        record = json.loads(OUT.read_text())
        schema, bound = record['schema'], record['binding']
    except (ValueError, KeyError, TypeError):
        raise Blocked('the preflight result is unreadable or of an older form: run preflight again') from None
    if schema != SCHEMA or bound != fingerprint:
        raise Blocked('the preflight result was made under a different registration, model or rule configuration: run preflight again')
    why = failures(record, rules.baseline())
    if why or record.get('passed') is not True:
        raise Blocked('preflight failed: ' + ('; '.join(why) or 'not marked as passed'))
    return record


def pick(rows, guards, pinned, targets=DATES) -> dict:
    """date -> city -> one V2 listing row, chosen by hash among the admissible ones."""
    from ..multi_strategy import settlement_v2
    out: dict = {d: {} for d in targets}
    for r in sorted(rows, key=lambda r: hashlib.sha256(f"preflight:{r['condition_id']}".encode()).hexdigest()):
        m = sample.WEATHER_SLUG.match(r['slug'])
        if not m or m['city'] not in pinned or sample.slug_date(m) not in out:
            continue
        if not settlement_v2.identity(r['condition_id'], [str(t) for t in r['token_ids']]) or replay.admissible(r, *guards):
            continue
        out[sample.slug_date(m)].setdefault(m['city'], r)
    return out


def compare(rows_a: list, rows_b: list, t: int) -> dict:
    """What the two recorded books of one contract show at and after the decision."""
    a, b = books.reading(rows_a, t), books.reading(rows_b, t)
    out = {'quote_a': a['quote'] is not None, 'quote_b': b['quote'] is not None,
           'execution_a': a['execution'] is not None, 'execution_b': b['execution'] is not None}
    out['paired_decision'] = out['quote_a'] and out['quote_b']
    out['paired_execution'] = out['execution_a'] and out['execution_b']
    if a['quote'] and b['quote']:
        out['quotes_mirror'] = (abs(b['quote']['ask'] - (1 - a['quote']['bid'])) < 1e-9
                                and abs(b['quote']['bid'] - (1 - a['quote']['ask'])) < 1e-9)
    x, y = a['execution'], b['execution']
    if x and y:
        out['execution_mirror'] = (abs(y['ask'] - (1 - x['bid'])) < 1e-9 and abs(y['bid'] - (1 - x['ask'])) < 1e-9)
        out['execution_sizes_mirror'] = abs(y['ask_size'] - x['bid_size']) < 1e-6 and abs(y['bid_size'] - x['ask_size']) < 1e-6
    return out


def run(vike: Vike | None = None, progress=print) -> dict:
    fingerprint = binding.check()                      # an incompatible configuration is refused before any request
    vike = vike or Vike('preflight')
    pinned = rules.baseline()
    chosen = pick(cached_listings().values(), sample.guards(), pinned)
    counts: collections.Counter = collections.Counter()
    series, stopped, by_date, parents = {}, None, {}, {}
    try:
        for target, by_city in chosen.items():
            t = sample.decision_ts(target - timedelta(days=1))
            assert t < sample.RESERVED_FROM
            tokens = [str(x) for r in by_city.values() for x in r['token_ids']]
            if not tokens:
                continue
            events, complete = vike.events(f'preflight books {target}', tokens, (t - quotes.BEFORE_S) * 1000, (t + quotes.AFTER_S) * 1000,
                                           max_pages=quotes.MAX_PAGES)
            if not complete:
                counts['windows_incomplete'] += 1
                continue
            by_token = collections.defaultdict(list)
            for e in events:
                by_token[str(e['token_id'])].append(e)
            day = by_date[str(target)] = collections.Counter()
            for r in by_city.values():
                counts['contracts'] += 1
                day['contracts'] += 1
                for key, value in compare(by_token[str(r['token_ids'][0])], by_token[str(r['token_ids'][1])], t).items():
                    counts[key] += bool(value)
                    counts[f'{key}__checked'] += 1
                    day[key] += bool(value)
        latest = chosen[DATES[-1]]
        for city in sorted(pinned):
            if city not in latest:
                series[city] = 'no V2 market of the date in the cached listings'
                continue
            meta = vike.get(f'preflight rules {city}', f"/v1/polymarket/markets/{latest[city]['condition_id']}")
            parents[city] = bool(meta and meta[0].get('event_id') is not None)       # A17: a daily city-date without it is left out
            try:
                if not meta:
                    raise rules.RulesChanged('no market description available')
                rules.check(city, meta[0], DATES[-1], pinned)
                series[city] = 'rules_confirmed'
            except rules.RulesChanged as exc:
                series[city] = f'refused: {exc}'
    except Stop as exc:
        stopped = str(exc)
    summary = lambda key: {'true': counts[key], 'checked': counts[f'{key}__checked']}
    out = {'schema': SCHEMA, 'binding': fingerprint, 'run_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
           'observation_dates': [str(d) for d in DATES], 'stopped': stopped, 'requests_used_in_phase': vike.used()[0],
           'books': {'contracts': counts['contracts'], 'required_contracts': len(DATES) * len(pinned),
                     'incomplete_windows': counts['windows_incomplete'],
                     'by_date': {d: {k: c[k] for k in ('contracts', 'paired_decision', 'paired_execution')} for d, c in by_date.items()}}
           | {k: summary(k) for k in ('quote_a', 'quote_b', 'execution_a', 'execution_b', 'paired_decision', 'paired_execution',
                                      'quotes_mirror', 'execution_mirror', 'execution_sizes_mirror')},
           'rules': {'confirmed': sum(v == 'rules_confirmed' for v in series.values()), 'cities': len(pinned), 'by_city': series,
                     'parent_event_id_present': {'true': sum(parents.values()), 'checked': len(parents), 'by_city': parents}}}
    out['failures'] = failures(out, pinned)
    out['passed'] = not out['failures']
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    replay.registry({'stage': 'preflight', 'passed': out['passed'], 'stopped': stopped})
    return out
