"""Contract rules of the daily temperature series: station, unit, rounding, resolution source and the exact rule text.

The rule text of a market is normalised by removing only what changes from day to day and city to city (the date, the read
timestamp, the station's name and code). What is left must be the pinned text of its unit, character for character; the
station must be the pinned station of the city; the date must be the date of the slug. Anything else is a change: the
series is left out and reported, never reinterpreted (registration amendment REPLAY-1-A6).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date

from . import ROOT

BASELINE = ROOT / 'config/weather_series_rules.json'
STATION = re.compile(r'reported at (.+?) \(([A-Z]{4})\) on (\d{1,2}) ([A-Z][a-z]{2}) \'(\d{2})\.')
READ_URL = re.compile(r'https://aviationweather\.gov/api/data/metar\?ids=([A-Z]{4})&format=raw&date=\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z&hours=\d+')
SHORT_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
UNITS = {'whole degrees Fahrenheit': 'f', 'whole degrees Celsius': 'c'}


class RulesChanged(ValueError):
    pass


def parse(description: str, resolution_source=None) -> dict:
    """{station, unit, date, template_sha256} of one rule description; RulesChanged when it is not in the known form."""
    text = (description or '').replace('\r\n', '\n').strip()
    head = STATION.search(text)
    if not head:
        raise RulesChanged('no station and date sentence')
    name, code, day, month, year = head.groups()
    if month not in SHORT_MONTHS:
        raise RulesChanged('unknown month')
    urls = READ_URL.findall(text)
    if urls != [code]:
        raise RulesChanged('the resolution source is not the aviationweather.gov METAR read of the same station')
    if resolution_source not in (None, '') and 'aviationweather.gov' not in str(resolution_source):
        raise RulesChanged('a different resolution source field')
    units = [u for phrase, u in UNITS.items() if f'states its range in {phrase}' in text]
    if len(units) != 1:
        raise RulesChanged('unit sentence missing')
    template = READ_URL.sub('<READ_URL>', text)
    template = template.replace(name, '<STATION_NAME>').replace(code, '<ICAO>')
    template = re.sub(r'\b\d{1,2} (?:' + '|'.join(SHORT_MONTHS) + r') \'\d{2}\b', '<DATE>', template)
    return {'station': code, 'unit': units[0], 'date': date(2000 + int(year), SHORT_MONTHS.index(month) + 1, int(day)),
            'template_sha256': hashlib.sha256(template.encode()).hexdigest()}


def baseline() -> dict:
    """city slug -> {station, unit, template_sha256}, from the committed file."""
    data = json.loads(BASELINE.read_text())
    return {city: row | {'template_sha256': data['templates'][row['unit']]} for city, row in data['cities'].items()}


def check(city: str, meta: dict, target: date, pinned: dict) -> dict:
    """The parsed rules of one market of `city` for `target`, or RulesChanged naming what differs."""
    if city not in pinned:
        raise RulesChanged('series not admitted')
    got = parse(meta.get('description'), meta.get('resolution_source'))
    want = pinned[city]
    for field in ('station', 'unit', 'template_sha256'):
        if got[field] != want[field]:
            raise RulesChanged(f'{field} differs from the pinned rules')
    if got['date'] != target:
        raise RulesChanged('the rule date is not the date of the slug')
    return got


def build_baseline(descriptions: dict) -> dict:
    """city -> description rows (cached metadata). Refuses to build if two cities of a unit disagree on the rule text."""
    cities, templates = {}, {}
    for city, rows in sorted(descriptions.items()):
        for meta in rows:
            got = parse(meta['description'], meta.get('resolution_source'))
            if templates.setdefault(got['unit'], got['template_sha256']) != got['template_sha256']:
                raise RulesChanged(f'{city}: rule text differs from the other {got["unit"]} series')
            if cities.setdefault(city, {'station': got['station'], 'unit': got['unit']}) != {'station': got['station'], 'unit': got['unit']}:
                raise RulesChanged(f'{city}: station or unit differs between two days')
    return {'source': 'market descriptions recorded in VIKE-EXP-1 (legacy position system, observation dates in November 2026)',
            'templates': templates, 'cities': cities}
