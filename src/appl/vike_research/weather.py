"""WX-1: station observations, archived forecasts and the predictive distribution of the daily maximum.

Forecasts are the values predicted 48 hours before each valid hour (Open-Meteo previous runs, CC BY 4.0,
https://open-meteo.com/), never an observation. Observations are routine METAR reports (Iowa Environmental Mesonet, Iowa State
University). No weather value dated 2026-10-01..2026-11-15 is requested.
"""
from __future__ import annotations

import gzip
import json
import math
import re
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np

from ..config import Config
from ..ingestion.vike import accounted_client
from . import ROOT, STATE

IEM = 'https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py'
OPEN_METEO = 'https://previous-runs-api.open-meteo.com/v1/forecast'
MODELS = ('ecmwf_ifs025', 'gfs_seamless', 'icon_seamless', 'gem_seamless', 'jma_seamless')
VARIABLE = 'temperature_2m_previous_day2'
ZONES = {'KLGA': 'America/New_York', 'KORD': 'America/Chicago', 'KMIA': 'America/New_York', 'KDEN': 'America/Denver',
         'KSEA': 'America/Los_Angeles', 'KSFO': 'America/Los_Angeles', 'KAUS': 'America/Chicago', 'EHAM': 'Europe/Amsterdam',
         'LTAC': 'Europe/Istanbul', 'SAEZ': 'America/Argentina/Buenos_Aires', 'LIMC': 'Europe/Rome', 'EDDM': 'Europe/Berlin',
         'LFPB': 'Europe/Paris', 'SBGR': 'America/Sao_Paulo', 'RKSI': 'Asia/Seoul', 'ZSPD': 'Asia/Shanghai', 'WSSS': 'Asia/Singapore',
         'LLBG': 'Asia/Jerusalem', 'RJTT': 'Asia/Tokyo', 'NZWN': 'Pacific/Auckland'}
RANGES = ((date(2025, 10, 1), date(2026, 1, 16)), (date(2026, 8, 25), date(2026, 9, 30)), (date(2026, 11, 16), date(2026, 12, 7)))
SEALED = (date(2026, 10, 1), date(2026, 11, 15))
BIAS_DAYS, SEASON_WINDOW, MIN_DAYS, SIGMA_FLOOR_C, MIN_REPORTS, MIN_MODELS = 30, 45, 30, 0.6, 20, 3
T_GROUP = re.compile(r'\sT([01])(\d{3})[01]\d{3}(?=\s|$|=)')
BODY = re.compile(r'\s(M?\d{2})/(M?\d{2})?(?=\s|$|=)')
CACHE = STATE / 'weather'


def metar_temperature(report: str):
    """Celsius from the hourly T-group (tenths), else the whole-degree body group; None when neither is present."""
    m = T_GROUP.search(report)
    if m:
        return (-1 if m.group(1) == '1' else 1) * int(m.group(2)) / 10.0
    main = report.split(' RMK')[0]
    m = BODY.search(main)
    return float(m.group(1).replace('M', '-')) if m else None


def round_half_up(x: float) -> int:
    return math.floor(x + 0.5 + 1e-9)


def to_unit(celsius: float, unit: str) -> float:
    return celsius * 9 / 5 + 32 if unit == 'f' else celsius


def _client(label, cache):
    from . import storage
    storage.real().permit(20_000_000)             # amendment A17: weather files count against the active-storage ceiling too
    return accounted_client(Config(ROOT), label, 20_000_000, 0.5 if 'iem' in label else 1.0)


def write_cache(path, text: str) -> None:
    """All or nothing: a half file left by an interrupted run would be read back as the answer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + '.part')
    with gzip.open(partial, 'wt') as f:
        f.write(text)
    partial.replace(path)


def _check_range(start: date, end: date):
    if start <= SEALED[1] and end >= SEALED[0]:
        raise PermissionError(f'{start}..{end} touches the sealed period: weather values for it are not requested')


def fetch_iem(station: str, start: date, end: date, report_type: str = '3') -> str:
    _check_range(start, end)
    suffix = '' if report_type == '3' else f'__type{report_type}'
    path = CACHE / f'iem__{station}__{start}__{end}{suffix}.csv.gz'
    if path.exists():
        return gzip.open(path, 'rt').read()
    # IEM names US airports without the leading K. `ets` is exclusive: one extra UTC day covers western local days.
    ident = station[1:] if station.startswith('K') else station
    stop = end + timedelta(days=2)
    if start <= SEALED[0] <= stop:                    # never let the padding day cross into the sealed period
        stop = SEALED[0]
    with _client(f'weather iem {station}', None) as c:
        text = c.get_text(IEM, {'station': ident, 'data': 'metar', 'sts': f'{start}T00:00Z', 'ets': f'{stop}T00:00Z', 'tz': 'UTC',
                                'format': 'onlycomma', 'latlon': 'yes', 'report_type': report_type, 'missing': 'empty'})
    time.sleep(2.0)
    write_cache(path, text)
    return text


def parse_iem(text: str) -> tuple[list, tuple]:
    """[(utc datetime, celsius)], (latitude, longitude)."""
    lines = [x for x in text.splitlines() if x and not x.startswith('#')]
    header = lines[0].split(',')
    i_t, i_m, i_lat, i_lon = (header.index(k) for k in ('valid', 'metar', 'lat', 'lon'))
    out, where = [], None
    for line in lines[1:]:
        parts = line.split(',', len(header) - 1)
        where = where or (float(parts[i_lat]), float(parts[i_lon]))
        temp = metar_temperature(parts[i_m]) if not parts[i_m].lstrip().startswith('SPECI') else None
        if temp is not None:
            out.append((datetime.strptime(parts[i_t], '%Y-%m-%d %H:%M').replace(tzinfo=timezone.utc), temp))
    return out, where


def scheduled_only(reports: list, routine: list) -> list:
    """Reports of the archive's "special" list that fall on a scheduled minute of the station.

    IEM files the scheduled half-hourly METARs of many airports outside its routine list (found after the first evaluation:
    maxima were one degree low). A minute is scheduled when it occurs in at least half as many reports as the commonest minute
    of either list. A real SPECI is issued at an arbitrary minute and is left out, as the contracts require.
    """
    if not reports:
        return []
    counts: dict = {}
    for t, _ in reports:
        counts[t.minute] = counts.get(t.minute, 0) + 1
    usual = max([max(counts.values())] + [sum(t.minute == m for t, _ in routine) for m in {t.minute for t, _ in routine}])
    keep = {m for m, n in counts.items() if n >= 0.5 * usual}
    return [(t, v) for t, v in reports if t.minute in keep]


def daily_max(reports: list, zone: str, unit: str) -> dict:
    """local date -> rounded maximum in the contract unit, only for days with at least MIN_REPORTS routine reports."""
    tz = ZoneInfo(zone)
    days: dict = {}
    for t, celsius in reports:
        days.setdefault(t.astimezone(tz).date(), []).append(celsius)
    return {d: round_half_up(to_unit(max(v), unit)) for d, v in days.items() if len(v) >= MIN_REPORTS}


def fetch_forecast(station: str, where: tuple, start: date, end: date) -> dict:
    _check_range(start, end)
    path = CACHE / f'om__{station}__{start}__{end}.json.gz'
    if path.exists():
        return json.load(gzip.open(path, 'rt'))
    stop = end + timedelta(days=1)
    if start <= SEALED[0] <= stop:
        stop = end
    with _client(f'weather open-meteo {station}', None) as c:
        body = c.get_json(OPEN_METEO, {'latitude': where[0], 'longitude': where[1], 'hourly': VARIABLE, 'models': ','.join(MODELS),
                                       'start_date': str(start), 'end_date': str(stop), 'timezone': 'UTC', 'temperature_unit': 'celsius'})
    time.sleep(1.0)
    write_cache(path, json.dumps(body))
    return body


def hourly_by_model(body: dict) -> dict:
    hourly = body['hourly']
    times = [datetime.strptime(x, '%Y-%m-%dT%H:%M').replace(tzinfo=timezone.utc) for x in hourly['time']]
    return {m: [(t, v) for t, v in zip(times, hourly.get(f'{VARIABLE}_{m}', [])) if v is not None] for m in MODELS}


def forecast_max(series: dict, zone: str) -> dict:
    """local date -> (mean over models of each model's daily maximum in Celsius, number of models). A model counts for a day only
    with all its hours (23 to 25 across daylight-saving changes)."""
    tz = ZoneInfo(zone)
    per_day: dict = {}
    for model, values in series.items():
        days: dict = {}
        for t, v in values:
            days.setdefault(t.astimezone(tz).date(), []).append(v)
        for d, v in days.items():
            if len(v) >= 23:
                per_day.setdefault(d, []).append(max(v))
    return {d: (float(np.mean(v)), len(v)) for d, v in per_day.items() if len(v) >= MIN_MODELS}


def extend_ranges(last: date) -> None:
    """Add the days after the registered ranges that a later (replay) decision needs. Past files are never refetched."""
    global RANGES
    end = RANGES[-1][1]
    if last > end:
        RANGES = RANGES + ((end + timedelta(days=1), last),)


def station_data(station: str, unit: str, corrected: bool = False) -> tuple[dict, dict]:
    """(observed rounded maxima, forecast maxima in the contract unit) over the admissible ranges.

    corrected=False is the reader VIKE-EXP-1 was journaled with (routine list only); corrected=True adds the scheduled reports
    the archive lists as specials (amendment A3)."""
    reports, series, where = [], {m: [] for m in MODELS}, None
    for start, end in RANGES:
        got, here = parse_iem(fetch_iem(station, start, end))
        where = where or here
        reports += got
        if corrected:
            reports += scheduled_only(parse_iem(fetch_iem(station, start, end, '4'))[0], got)
    for start, end in RANGES:
        for m, v in hourly_by_model(fetch_forecast(station, where, start, end)).items():
            series[m] += v
    reports = sorted(set(reports))
    series = {m: sorted(set(v)) for m, v in series.items()}
    observed = daily_max(reports, ZONES[station], unit)
    forecast = {d: (to_unit(f, unit), n) for d, (f, n) in forecast_max(series, ZONES[station]).items()}
    return observed, forecast


def predictive(observed: dict, forecast: dict, target: date, unit: str) -> dict | None:
    """mu and sigma of the rounded maximum on `target`, from errors of days up to target-2 only."""
    if target not in forecast:
        return None
    last = target - timedelta(days=2)
    days = sorted(d for d in observed if d in forecast and d <= last and not SEALED[0] <= d <= SEALED[1])
    err = {d: observed[d] - forecast[d][0] for d in days}
    recent = days[-BIAS_DAYS:]
    doy = target.timetuple().tm_yday
    season = [d for d in days if min(abs(d.timetuple().tm_yday - doy), 365 - abs(d.timetuple().tm_yday - doy)) <= SEASON_WINDOW]
    pool = sorted(set(recent) | set(season))
    if len(recent) < MIN_DAYS or len(pool) < MIN_DAYS:
        return None
    b = float(np.mean([err[d] for d in recent]))
    floor = SIGMA_FLOOR_C * (9 / 5 if unit == 'f' else 1.0)
    sigma = max(floor, float(np.std([err[d] - b for d in pool], ddof=1)))
    return {'mu': forecast[target][0] + b, 'sigma': sigma, 'bias': b, 'forecast': forecast[target][0], 'n_models': forecast[target][1],
            'n_sigma': len(pool), 'latest_error_day': str(days[-1])}


def phi(z):
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def pdf(z):
    return math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)


def bracket_probability(dist: dict, lo, hi) -> tuple[float, float]:
    """(probability of lo <= T <= hi for whole degrees, model standard error by the delta method)."""
    mu, s = dist['mu'], dist['sigma']
    zl = None if lo is None else (lo - 0.5 - mu) / s
    zh = None if hi is None else (hi + 0.5 - mu) / s
    p = (1.0 if zh is None else phi(zh)) - (0.0 if zl is None else phi(zl))
    d_mu = (0.0 if zl is None else pdf(zl) / s) - (0.0 if zh is None else pdf(zh) / s)
    d_s = (0.0 if zl is None else zl * pdf(zl) / s) - (0.0 if zh is None else zh * pdf(zh) / s)
    se = math.sqrt((d_mu * s / math.sqrt(BIAS_DAYS)) ** 2 + (d_s * s / math.sqrt(2 * dist['n_sigma'])) ** 2)
    return min(0.999, max(0.001, p)), se
