"""The registered sample (VIKE-EXP-1): identities, decision instants and exclusions. No outcome and no price is read here."""
from __future__ import annotations

import collections
import gzip
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone

import polars as pl

from ..multi_strategy import holdout_identity as H
from ..multi_strategy.negrisk import structure_of
from . import ROOT, STATE
from .discovery import CITIES, CULTURE_WORDS, cached_listings, order

MONTHS = ('january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december')
# The year is read from the slug (ASSUMPTION: series of 2027 keep this form; anything else is refused, never guessed).
WEATHER_SLUG = re.compile(r'^highest-temperature-in-(?P<city>[a-z-]+?)-on-(?P<month>' + '|'.join(MONTHS)
                          + r')-(?P<day>\d{1,2})-(?P<year>20\d{2})-(?P<bracket>.+)$')
BRACKET = re.compile(r'^(neg-)?(\d+)(?:-(neg-)?(\d+))?([cf])(orbelow|orhigher)?$')
# Amendment REPLAY-1-A18: since the observation date 2026-12-19 a Fahrenheit interior range carries the unit on BOTH bounds ('56f-57f'),
# under the same rule text. Only that shape is added: Fahrenheit, two bounds, lower first, no tail word.
REPEATED_UNIT_F = re.compile(r'(neg-)?(\d+)f-(neg-)?(\d+)f', re.ASCII)
BRACKET_GRAMMAR = 'REPLAY-1-A18'             # written into every universe snapshot taken with this parser
WEATHER_DATES = (date(2026, 11, 19), date(2026, 12, 6))
CULTURE_ENDS = ((date(2026, 7, 27), date(2026, 9, 28)), (date(2026, 11, 18), date(2026, 12, 6)))
RESERVED_FROM = datetime(2026, 12, 7, 14, tzinfo=timezone.utc).timestamp()
HISTORY_FLOOR = datetime(2026, 7, 25, tzinfo=timezone.utc).timestamp()


def decision_ts(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 14, tzinfo=timezone.utc).timestamp())


def utc_date(ts: float) -> date:
    return datetime.fromtimestamp(ts, timezone.utc).date()


def parse_bracket(text: str):
    """(lo, hi, unit) in whole degrees; None = unbounded. Raises on anything else, so an unknown format is never guessed."""
    m = BRACKET.match(text)
    if not m:
        r = REPEATED_UNIT_F.fullmatch(text)
        if r:
            lo, hi = int(r.group(2)) * (-1 if r.group(1) else 1), int(r.group(4)) * (-1 if r.group(3) else 1)
            if lo < hi:                                      # equal or reversed bounds have no agreed meaning: still unknown
                return lo, hi, 'f'
        raise ValueError(f'unknown temperature bracket: {text}')
    first = int(m.group(2)) * (-1 if m.group(1) else 1)
    second = None if m.group(4) is None else int(m.group(4)) * (-1 if m.group(3) else 1)
    unit, tail = m.group(5), m.group(6)
    if tail == 'orbelow':
        return None, first if second is None else second, unit
    if tail == 'orhigher':
        return first, None, unit
    return first, first if second is None else second, unit


def slug_date(m: re.Match) -> date | None:
    """The observation date of a matched temperature slug, or None for a date that does not exist."""
    try:
        return date(int(m['year']), MONTHS.index(m['month']) + 1, int(m['day']))
    except ValueError:
        return None


def partition_ok(brackets) -> bool:
    """True when the brackets cover every whole degree exactly once (exhaustive and disjoint)."""
    ranges = sorted(brackets, key=lambda b: (-10 ** 6 if b[0] is None else b[0]))
    if not ranges or ranges[0][0] is not None or ranges[-1][1] is not None:
        return False
    return all(a[1] is not None and b[0] == a[1] + 1 for a, b in zip(ranges, ranges[1:]))


def guards():
    registry = H.ProtectedRegistry.from_json(json.loads((ROOT / 'data/protected/identity_registry.json').read_text()))
    consumed = json.loads((ROOT / 'data/prospective/snap1/consumed_ids.json').read_text())
    return registry, {c.lower() for c in consumed['conditions']}, {str(t) for t in consumed['tokens']}


def refusal(row: dict, registry, seen_c: set, seen_t: set, *, event_id=None) -> str | None:
    """Why a listing or metadata row may not enter the sample, or None."""
    slug, cid, tokens = row['slug'], row['condition_id'], [str(t) for t in row['token_ids']]
    if slug.startswith('polyv2-'):
        return 'polyv2_unverifiable'
    if row.get('end_date') is None:
        return 'no_end_date'
    ok, why = H.classify(registry, condition_id=cid, token_ids=tokens, event_id=event_id, slug=slug, scheduled_end=row['end_date'] / 1000)
    if not ok:
        return 'protected:' + why[0]
    if cid.lower() in seen_c or set(tokens) & seen_t:
        return 'consumed_by_experiment_1_or_2'
    if len(tokens) != 2 or structure_of(cid, tokens) is None:
        return 'token_mapping_unverifiable'
    return None


def city_metadata() -> dict:
    """city slug -> {station, unit, rules} from the cached description of one market of the series."""
    out = {}
    for path in sorted((STATE / 'cache').glob('markets__*.json.gz')):
        with gzip.open(path, 'rt') as f:
            d = json.load(f)
        for r in d['body']:
            m = WEATHER_SLUG.match(r.get('slug', ''))
            text = r.get('description') or ''
            station = re.search(r'\(([A-Z]{4})\)', text)
            if not (m and station and r.get('category') == 'weather'):
                continue
            if not all(s in text for s in ('hourly temperature remark', 'routine', 'rounded', 'station\'s local time')):
                continue
            unit = 'f' if 'whole degrees Fahrenheit' in text else 'c' if 'whole degrees Celsius' in text else None
            if unit:
                out[m['city']] = {'station': station.group(1), 'unit': unit, 'rules_sha256': hashlib.sha256(text.encode()).hexdigest()}
    return out


def weather() -> tuple[pl.DataFrame, dict]:
    registry, seen_c, seen_t = guards()
    cities = city_metadata()
    wanted = [c.replace(' ', '-') for c in order(CITIES, 'weather-city')]
    why = collections.Counter()
    events = collections.defaultdict(list)
    for r in cached_listings().values():
        m = WEATHER_SLUG.match(r['slug'])
        if not m:
            continue
        city, day = m['city'], slug_date(m)
        if city not in wanted or day is None or not WEATHER_DATES[0] <= day <= WEATHER_DATES[1]:
            continue
        reason = refusal(r, registry, seen_c, seen_t) or ('no_verified_station_rules' if city not in cities else None)
        if reason:
            why[reason] += 1
            continue
        lo, hi, unit = parse_bracket(m['bracket'])
        if unit != cities[city]['unit']:
            why['unit_conflicts_with_rules'] += 1
            continue
        events[(city, day)].append({'cid': r['condition_id'], 'token_a': str(r['token_ids'][0]), 'token_b': str(r['token_ids'][1]),
                                    'lo': lo, 'hi': hi, 'unit': unit, 'slug': r['slug'], 'end_ts': r['end_date'] // 1000})
    rows = []
    for (city, day), markets in sorted(events.items()):
        whole = partition_ok([(m['lo'], m['hi']) for m in markets])
        if not whole:
            why['event_not_exhaustive_kept_without_normalisation'] += 1
        for m in markets:
            rows.append(m | {'study': 'weather', 'event_id': f'wx:{city}:{day}', 'domain': 'weather', 'category': 'weather', 'city': city,
                             'station': cities[city]['station'], 'obs_date': str(day), 'exhaustive': whole, 'horizon': '24h',
                             't': decision_ts(day - timedelta(days=1))})
    frame = pl.DataFrame(rows, infer_schema_length=None)
    return frame, {'markets': frame.height, 'events': frame['event_id'].n_unique(), 'cities': frame['city'].n_unique(),
                   'decision_days': frame['t'].n_unique(), 'excluded': dict(why)}
