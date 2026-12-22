"""Delayed daily replay of the frozen models on recorded Vike quotes (VIKE-REPLAY-1 and its amendments of 2026-12-08).

Foreground, started by hand, once a day. NOT real-time execution: each decision is computed after the fact. One run:

  1. settles open positions on independent Polygon evidence only (Protocol V2: module result; legacy: resolution log);
  2. replays the instant (14:00 UTC) whose execution window closed in the last 24 hours, using ONLY the universe snapshot taken
     before it. An instant without such a snapshot, or older than 24 hours, is journaled as missed and never filled in;
  3. snapshots the universe for the next instant;
  4. computes a registered test if, and only if, its predetermined evaluation point has been reached;
  5. writes a local status report.

A failure in one step does not stop the others. Universes and journals are write-once; positions are keyed (account, condition,
side); weather and culture never share an account. No order exists anywhere.
"""
from __future__ import annotations

import collections
import hashlib
import json
import math
import time
from datetime import date, datetime, timedelta, timezone

import polars as pl

from ..ingestion.http import AccessRefused
from ..multi_strategy import settlement_v2
from . import ROOT, STATE, culture, dataset, discovery, economics, listing, models, quotes, rules, sample, storage, store, weather
from .client import Stop, Vike, day_ms

DIR = STATE / 'replay'
REAL_DIR = DIR                      # only runs on the real campaign folder are written to the committed registry
FIRST_DAY, CAMPAIGN_INSTANTS = date(2026, 12, 8), 60
STUDY_MODELS = {'weather': ('EM1', 'EM2-MF-0', 'W1', 'EM1-SPREAD1'), 'culture': ('C1', 'EM1', 'EM2-MF-0')}
ARMS = ('reference', 'TARGET50')
SPREAD1_MAX = 0.02                          # EM1 economic pilot: half-spread of the chosen side at most 1 cent (amendment A4)
DAY = 86_400
CULTURE_QUERIES = discovery.CULTURE_WORDS
METADATA_PER_RUN = 60
# Listing requests of one snapshot (amendment A17): a ceiling for the culture words together, a ceiling for the temperature cities
# together, and one per query. A budget that runs out leaves the rest of that discovery flagged incomplete, never silently short.
LISTING_PER_RUN = {'weather': 30, 'culture': 60}
LISTING_PER_QUERY = {'weather': 3, 'culture': 12}
LEGACY_SETTLEMENTS_PER_RUN = 40
FIELDS = ('cid', 'study', 'event_id', 'category', 'horizon', 't', 'end_ts', 'token_a', 'token_b', 'city', 'obs_date', 'lo', 'hi', 'unit',
          'p', 'bid', 'ask', 'b_bid', 'b_ask') + tuple(f'{x}:{m}' for m in ('W1', 'C1', 'EM1', 'EM2-MF-0') for x in ('p', 'se'))


def first_instant() -> int:
    return sample.decision_ts(FIRST_DAY)


def last_instant() -> int:
    return first_instant() + (CAMPAIGN_INSTANTS - 1) * DAY


def day_of(ts: float) -> date:
    return datetime.fromtimestamp(ts, timezone.utc).date()


def instants_between(first: float, now: float) -> list[int]:
    """14:00 UTC instants of the campaign from `first` whose execution window has closed."""
    out, t = [], sample.decision_ts(day_of(first))
    while t + quotes.AFTER_S <= now and t <= last_instant():
        if t >= first:
            out.append(t)
        t += DAY
    return out


def classify_instant(t: int, now: float, snapshot_received: float | None) -> str:
    if now - (t + quotes.AFTER_S) > DAY:
        return 'missed_older_than_24h'
    if snapshot_received is None or snapshot_received >= t:
        return 'missed_no_universe_snapshot_before_the_instant'
    return 'replay'


def snapshot_path(t: int):
    return DIR / f'universe_{t}.json'


def regime_boundary() -> int | None:
    """The first instant whose universe was taken with the A18 parser, or None while there is none."""
    marked = [json.loads(p.read_text()) for p in DIR.glob('universe_*.json')]
    return min((s['instant'] for s in marked if s.get('bracket_grammar') == sample.BRACKET_GRAMMAR), default=None)


def regime(t: int, boundary: int | None) -> str:
    """'pre_A18' or 'post_A18' (amendment A18): for descriptive splits only, never for a decision or a registered test."""
    return 'post_A18' if boundary is not None and t >= boundary else 'pre_A18'


def next_instant(now: float) -> int:
    t = sample.decision_ts(day_of(now))
    return t if now < t - 600 else t + DAY


def structure(cid: str, tokens: list) -> str | None:
    """The position system the project can verify on chain, or None."""
    found = settlement_v2.identity(cid, tokens)
    return found['structure'] if found else sample.structure_of(cid, tokens)


def consumed_culture_events() -> set:
    """Events already scored in VIKE-EXP-1: R_C requires new ones (amendment A6)."""
    path = STATE / 'decisions.parquet'
    if not path.exists():
        raise FileNotFoundError('decisions.parquet of VIKE-EXP-1 is missing: new culture events cannot be told apart')
    return set(pl.read_parquet(path, columns=['study', 'event_id']).filter(pl.col('study') == 'culture')['event_id'].to_list())


def admissible(row: dict, registry, seen_c, seen_t, *, event_id=None) -> str | None:
    """Why a listing row may not enter a universe, or None. Settlement must be verifiable, in either position system. `event_id`
    is the parent event from the market's metadata: it is checked against the protected identities before admission."""
    reason = sample.refusal(row, registry, seen_c, seen_t, event_id=event_id)
    if reason == 'token_mapping_unverifiable':
        return None if structure(row['condition_id'], [str(t) for t in row['token_ids']]) else 'unsupported_structure'
    return reason


# --- universe -----------------------------------------------------------------------------------------------------------------
def weather_universe(vike: Vike, t: int, guards, refuse, discovery_log: dict | None = None,
                     evidence: list | None = None) -> tuple[list, dict, str | None]:
    """`evidence` receives one record per listed temperature market of the date, admitted or not (amendment A18): identifiers, the
    bracket string as listed, what it was read as and why the row was refused. Never a price or an outcome."""
    day = day_of(t)
    stamp, target = day.isoformat(), day + timedelta(days=1)
    zone = [(day_ms(target), day_ms(target + timedelta(days=1)))]          # every market of a date ends 12:00 UTC on its slug date
    pinned, rows, series, partial = rules.baseline(), [], {}, None
    budget, log = listing.Budget(LISTING_PER_RUN['weather']), discovery_log if discovery_log is not None else {}
    for city in sorted(pinned, key=lambda c: hashlib.sha256(f'{stamp}:{c}'.encode()).hexdigest()):       # a stop favours no city
        try:
            seen = listing.read(vike, f'snapshot weather {city} {stamp}', f'highest temperature {city.replace("-", " ")}', zone,
                                budget=budget, max_requests=LISTING_PER_QUERY['weather'])
            log[city] = seen.summary() | {'rows_in_zone': len(seen.rows)}
            if seen.stopped:
                raise Stop(seen.stopped)
            if not seen.complete:                       # a partial set of brackets is not an event: nothing of it is admitted
                series[city] = 'listing_incomplete: ' + ', '.join(seen.faults)
                refuse('weather_listing_incomplete')
                continue
            found, listed = [], 0
            for r in seen.rows:
                m = sample.WEATHER_SLUG.match(r['slug'])
                if not m or m['city'] != city or sample.slug_date(m) != target:
                    continue
                listed += 1
                reason = admissible(r, *guards)
                try:
                    lo, hi, unit = sample.parse_bracket(m['bracket'])
                except ValueError:
                    lo = hi = unit = None
                    reason = reason or 'unknown_temperature_bracket'
                reason = reason or ('unit_conflicts_with_rules' if unit != pinned[city]['unit'] else None)
                if evidence is not None:
                    evidence.append({'cid': r['condition_id'], 'slug': r['slug'], 'city': city, 'decision_date': stamp,
                                     'obs_date': str(target), 'bracket': m['bracket'], 'lo': lo, 'hi': hi, 'unit': unit, 'reason': reason})
                if reason:
                    refuse(reason)
                    continue
                found.append((r, lo, hi, unit))
            if not found:
                series[city] = 'no_admissible_market' if listed else 'no_market_for_the_date'
                continue
            probe = min((r['condition_id'] for r, *_ in found), key=lambda c: hashlib.sha256(f'rules:{c}'.encode()).hexdigest())
            meta = vike.get(f'snapshot rules {city} {stamp}', f'/v1/polymarket/markets/{probe}')
        except Stop as exc:                  # keep what was checked: the instant is not lost
            partial = str(exc)
            break
        parent = meta[0].get('event_id') if meta else None
        if meta and parent is None:
            # Amendment A17: the independence of a city-date from the protected events cannot be checked without its parent event.
            # No alternative is registered, so none is accepted: the whole city-date is left out and counted.
            series[city] = 'parent_identity_missing'
            for _ in found:
                refuse('weather_parent_identity_missing')
            continue
        if parent is not None:
            held = [(r, admissible(r, *guards, event_id=parent)) for r, *_ in found]
            if any(reason for _, reason in held):           # one city-date is one event: nothing of it is admitted
                series[city] = 'protected_event'
                for _, reason in held:
                    refuse(reason or 'protected_event')
                continue
        try:
            if not meta:
                raise rules.RulesChanged('no market description available')
            rules.check(city, meta[0], target, pinned)
        except rules.RulesChanged as exc:
            series[city] = f'refused: {exc}'
            refuse('rules_not_confirmed')
            continue
        series[city] = 'rules_confirmed'
        for r, lo, hi, unit in found:
            tokens = [str(x) for x in r['token_ids']]
            rows.append({'study': 'weather', 'cid': r['condition_id'], 'token_a': tokens[0], 'token_b': tokens[1],
                         'event_id': f'wx:{city}:{target}', 'category': 'weather', 'domain': 'weather', 'city': city, 'lo': lo, 'hi': hi,
                         'unit': unit, 'station': pinned[city]['station'], 'obs_date': str(target), 'exhaustive': False, 'horizon': '24h',
                         't': t, 'end_ts': r['end_date'] // 1000, 'structure': structure(r['condition_id'], tokens)})
    return rows, series, partial


def admitted_culture(before: int) -> dict:
    """event id -> culture conditions that earlier universes already admitted: they count toward the limit per event."""
    out: dict = collections.defaultdict(set)
    for path in sorted(DIR.glob('universe_*.json')):
        snap = json.loads(path.read_text())
        if snap.get('instant', before) < before:
            for r in snap['rows']:
                if r['study'] == 'culture':
                    out[r['event_id']].add(r['cid'])
    return out


def culture_universe(vike: Vike, t: int, guards, refuse, partial: str | None, discovery_log: dict | None = None) -> tuple[list, str | None]:
    """Registered culture sampling: groups (slug family, end date) in hash order, at most PER_EVENT markets of a group asked for
    metadata and at most PER_EVENT markets of an event ever admitted, each in sha256('culture:'+condition id) order."""
    day = day_of(t)
    stamp = day.isoformat()
    ends = {day + timedelta(days=d): h for h, d in culture.HORIZON_DAYS.items()}
    listed: dict = {}
    zones = [(day_ms(d), day_ms(d + timedelta(days=1))) for d in sorted(ends, reverse=True)]       # the 7-day end date, then the 24-hour one
    budget, log = listing.Budget(LISTING_PER_RUN['culture']), discovery_log if discovery_log is not None else {}
    for word in () if partial else sorted(CULTURE_QUERIES, key=lambda w: hashlib.sha256(f'{stamp}:{w}'.encode()).hexdigest()):
        seen = listing.read(vike, f'snapshot culture {word} {stamp}', word, zones, budget=budget, params={'active': 'true'},
                            max_requests=LISTING_PER_QUERY['culture'])
        log[word] = seen.summary()
        for r in seen.rows:
            if r.get('end_date') and sample.utc_date(r['end_date'] / 1000) in ends:
                listed[r['condition_id']] = r
        if seen.stopped:
            partial = seen.stopped
            break
    have = culture.metadata_cache()
    trained, families = culture.training_identity()
    scored_before = consumed_culture_events()
    groups: dict = collections.defaultdict(list)
    for cid, r in sorted(listed.items()):
        reason = admissible(r, *guards) or ('family_in_training_pool' if culture.H.slug_family(r['slug']) in families else None)
        if reason:
            refuse(reason)
            continue
        groups[(culture.H.slug_family(r['slug']), r['end_date'])].append(r)
    spent = 0
    events: dict = collections.defaultdict(list)
    for key in sorted(groups, key=culture.group_order):
        members = sorted(groups[key], key=culture.market_order)
        for _ in members[culture.PER_EVENT:]:
            refuse('over_markets_per_event_cap')
        for i, r in enumerate(members[:culture.PER_EVENT]):
            cid = r['condition_id']
            if cid not in have:
                if spent >= METADATA_PER_RUN or partial:
                    refuse('metadata_allocation_spent')
                    continue
                try:
                    got = vike.get('snapshot meta', f'/v1/polymarket/markets/{cid}')
                except Stop as exc:
                    partial = str(exc)
                    refuse('metadata_allocation_spent')
                    continue
                have[cid] = got[0] if got else None
                spent += 1
            meta = have[cid]
            if not meta or meta.get('category') != 'pop-culture' or meta.get('event_id') is None:
                refuse('not_verified_culture')
                if i == 0 and (not meta or meta.get('category') != 'pop-culture'):
                    break                                       # as VIKE-EXP-1: an exclusion only, never an admission
                continue
            reason = (admissible(r, *guards, event_id=meta['event_id'])
                      or ('event_in_datasets_A_or_A2' if str(meta['event_id']) in trained else None)
                      or ('event_scored_in_VIKE_EXP_1' if f"ev:{meta['event_id']}" in scored_before else None))
            if reason:
                refuse(reason)
                continue
            events[f"ev:{meta['event_id']}"].append(r)
    rows, earlier = [], admitted_culture(t)
    for event, members in sorted(events.items()):
        taken = set(earlier.get(event, ()))
        for r in sorted(members, key=culture.market_order):
            cid = r['condition_id']
            if cid not in taken and len(taken) >= culture.PER_EVENT:
                refuse('over_markets_per_event_cap')
                continue
            taken.add(cid)
            tokens = [str(x) for x in r['token_ids']]
            rows.append({'study': 'culture', 'cid': cid, 'token_a': tokens[0], 'token_b': tokens[1], 'event_id': event,
                         'category': 'pop-culture', 'domain': 'pop-culture', 'horizon': ends[sample.utc_date(r['end_date'] / 1000)], 't': t,
                         'end_ts': r['end_date'] // 1000, 'structure': structure(cid, tokens)})
    return rows, partial


def take_snapshot(vike: Vike, now: float, progress=print) -> dict:
    """Markets that the next instant would decide on, as listed and described NOW (before the instant). Written once."""
    t = next_instant(now)
    if t > last_instant():
        return {'instant': t, 'status': 'the registered campaign is over'}
    path = snapshot_path(t)
    if path.exists():
        return {'instant': t, 'status': 'already taken'}
    guards, why = sample.guards(), {}

    def refuse(reason):
        why[reason] = why.get(reason, 0) + 1

    discovery_log: dict = {'weather': {}, 'culture': {}}
    listed_weather: list = []
    rows, series, partial = weather_universe(vike, t, guards, refuse, discovery_log['weather'], listed_weather)
    unreadable = [x for x in listed_weather if x['reason'] in ('unknown_temperature_bracket', 'unit_conflicts_with_rules')]
    if partial is None and series and set(series.values()) == {'no_market_for_the_date'}:
        # A snapshot cannot be redone: one taken before the day's markets are listed would lose the instant's weather.
        return {'instant': t, 'status': 'NOT written: no temperature market is listed yet for that date, run again before 13:45 UTC'}
    more, partial = culture_universe(vike, t, guards, refuse, partial, discovery_log['culture'])
    rows += more
    if partial and not rows:
        raise Stop(partial)
    from . import binding
    received = time.time()
    store.write_once(path, {'instant': t, 'received': received, 'rows': rows, 'excluded': why, 'weather_series': series, 'incomplete': partial,
                            'discovery': discovery_log, 'binding': binding.fingerprint(), 'bracket_grammar': sample.BRACKET_GRAMMAR,
                            'weather_listing': listed_weather, 'rejected_brackets': unreadable})
    progress(f'universe for {day_of(t)} 14:00 UTC: {len(rows)} markets; excluded {why}')
    return {'instant': t, 'rows': len(rows), 'status': 'taken' if received < t else 'TOO LATE: received after the instant',
            'incomplete': partial, 'rejected_brackets': len(unreadable),
            'series_rules_refused': sorted(c for c, v in series.items() if v.startswith('refused')),
            'listing_incomplete': sorted(q for log in discovery_log.values() for q, x in log.items() if not x['complete'])}


# --- accounts -----------------------------------------------------------------------------------------------------------------
def proofs() -> dict:
    """condition id -> verified on-chain record. Anything not verified is simply absent: the position is pending."""
    out = {}
    path = DIR / 'proofs.jsonl'
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get('status') == 'verified':
            out[r['condition_id']] = r
    return out


def settled(pos: dict, proof: dict) -> dict:
    """The position with its payoff per share and the time its resolution was provably final, or both None."""
    r = proof.get(pos['cid'].lower())
    if r is None:
        return pos | {'payoff': None, 'available_at': None}
    return pos | {'payoff': r['token_payouts'][pos['token']], 'available_at': r['historical_available_at']}


def accounts(records: list) -> dict:
    """account key -> positions in the order they were opened, from the journals only."""
    out: dict = {f'{s}|{m}|{a}': [] for s, ms in STUDY_MODELS.items() for m in ms for a in ARMS}
    for record in records:
        for key, opened in record.get('positions', {}).items():
            out[key] += opened
    return out


def open_positions(sigs: list, arm: str, held: list, equity: float, taken: set = frozenset()) -> list:
    """The limits of economics.simulate, applied to a persistent account with `held` open positions."""
    cash = equity - sum(p['cost'] for p in held)
    out, keys = [], set(taken) | {(p['cid'], p['side']) for p in held}
    for s in sigs:
        if s['status'] != 'fillable' or (s['cid'], s['side']) in keys:
            continue
        committed = sum(p['cost'] for p in held + out)
        event = sum(p['cost'] for p in held + out if p['event_id'] == s['event_id'])
        free = cash - sum(p['cost'] for p in out)
        budget = (min(0.01 * economics.CAPITAL, 0.05 * economics.CAPITAL - event, free) if arm == 'reference'
                  else min(0.05 * equity, 0.05 * equity - event, 0.5 * equity - committed, free))
        fee = s['rate'] * s['price'] * (1 - s['price'])
        shares = min(max(budget, 0.0) / (s['price'] + fee), s['size'])
        if shares < economics.MIN_SHARES:
            continue
        out.append(s | {'shares': shares, 'cost': shares * (s['price'] + fee), 'fee': fee})
        keys.add((s['cid'], s['side']))
    return out


def allocate(signals: dict, earlier: dict, proof: dict, t: int) -> dict:
    """signals: 'study|model' -> signals of instant t. Capital is free only if its resolution was final before t."""
    out = {}
    for name, sigs in signals.items():
        for arm in ARMS:
            key = f'{name}|{arm}'
            book = [settled(p, proof) for p in earlier[key]]
            free = [p for p in book if p['payoff'] is not None and p['available_at'] < t]
            released = {(p['cid'], p['side']) for p in free}
            held = [p for p in book if (p['cid'], p['side']) not in released]
            equity = economics.CAPITAL + sum(p['shares'] * p['payoff'] - p['cost'] for p in free)
            out[key] = open_positions(sigs, arm, held, equity, released)
    return out


# --- one instant --------------------------------------------------------------------------------------------------------------
def weather_latch():
    return DIR / 'weather_data_refused.json'


def add_forecast_model(frame: pl.DataFrame, progress) -> tuple[pl.DataFrame, dict]:
    """W1, or no W1. Its data failing never affects the other models; a refusal is not retried until the owner clears it."""
    nan = [float('nan')] * frame.height
    without = frame.with_columns(pl.Series('p:W1', nan, dtype=pl.Float64), pl.Series('se:W1', nan, dtype=pl.Float64))
    wx = frame.filter(pl.col('study') == 'weather')
    if not wx.height:
        return without, {}
    if weather_latch().exists():
        return without, {'W1': 'a weather-data refusal is on record'}
    failures: dict = {}
    try:
        weather.extend_ranges(date.fromisoformat(wx['obs_date'].max()))
        out, _ = models.add_weather(frame, corrected=True, failures=failures)            # amendment VIKE-EXP-1-A3
    except Exception as exc:
        progress(f'W1 unavailable for this instant: {type(exc).__name__}')
        return without, {'W1': type(exc).__name__}
    if any(isinstance(e, AccessRefused) for e in failures.values()):
        DIR.mkdir(parents=True, exist_ok=True)
        weather_latch().write_text(json.dumps({'utc': datetime.now(timezone.utc).isoformat()}) + '\n')
    return out, {station: type(e).__name__ for station, e in failures.items()}


def decide(frame: pl.DataFrame) -> dict:
    """'study|model' -> signals, each study from its own rows, each side from its own book."""
    out = {}
    scored = frame.filter(models.scored(frame))
    info = {r['cid']: r for r in scored.iter_rows(named=True)}
    for study, names in STUDY_MODELS.items():
        part = scored.filter(pl.col('study') == study)
        for model in names:
            sigs = economics.signals(part, 'EM1' if model == 'EM1-SPREAD1' else model, actual_books=True) if part.height else []
            if model == 'EM1-SPREAD1':
                sigs = [s for s in sigs if s['decision_spread'] is not None and s['decision_spread'] <= SPREAD1_MAX + 1e-9]
            out[f'{study}|{model}'] = [s | {'token': info[s['cid']]['token_a' if s['side'] == 'A' else 'token_b'],
                                            'city': info[s['cid']].get('city'), 'obs_date': info[s['cid']].get('obs_date')} for s in sigs]
    return out


def decision_rows(frame: pl.DataFrame) -> list:
    out = []
    for r, ok in zip(frame.iter_rows(named=True), models.scored(frame).to_list()):
        row = {k: r.get(k) for k in FIELDS}
        out.append({k: (None if isinstance(v, float) and not math.isfinite(v) else v) for k, v in row.items()} | {'scored': bool(ok)})
    return out


def quote_coverage(snap_rows: list, frame: pl.DataFrame) -> tuple[dict, dict]:
    """What of the universe was observed: counts, and the markets whose window could not be completely read."""
    complete = quotes.covered()
    missing = {side: sorted(r['cid'] for r in snap_rows if (r['t'], r[token]) not in complete)
               for side, token in (('first_book', 'token_a'), ('second_book', 'token_b'))}
    count = lambda c: int(frame[c].is_not_null().sum()) if c in frame.columns else 0
    return ({'universe': len(snap_rows), 'without_complete_window_first': len(missing['first_book']),
             'without_complete_window_second': len(missing['second_book']), 'decision_quote_first': count('p'),
             'decision_quote_second': count('b_ask'), 'execution_first': count('x_ts'), 'execution_second': count('x_b_ask'),
             'scored': int(models.scored(frame).sum())}, missing)


def replay_instant(vike: Vike, t: int, snap: dict, records: list, progress=print) -> dict:
    """The journal body of one instant. Raises Stop when the quotes could not all be read: nothing is journaled then."""
    if not snap['rows']:
        return {'rows': [], 'positions': {}, 'signals': {}, 'counts': {'universe': 0}}
    rows = pl.DataFrame(snap['rows'], infer_schema_length=None)
    both = pl.DataFrame([{'t': r['t'], 'token_a': r[side]} for r in snap['rows'] for side in ('token_a', 'token_b')])
    got = quotes.acquire(both, vike, f'replay {t}', progress)
    if got['stopped']:
        raise Stop(got['stopped'])
    frame, why = dataset.build(rows, both_sides=True)
    if not frame.height:
        raise Stop('no complete quote window for this instant')
    frame, failed = add_forecast_model(frame, progress)
    frame = models.add_fixed(frame)
    signals = decide(frame)
    positions = allocate(signals, accounts(records), proofs(), t)
    coverage, missing = quote_coverage(snap['rows'], frame)
    partial = any(missing.values())               # a truncated window is journaled as such, never passed off as complete
    return {'rows': decision_rows(frame), 'signals': signals, 'positions': positions, 'forecast_failures': failed,
            'partial': partial, 'missing_observations': missing,
            'counts': {'universe': len(snap['rows']), 'rows': frame.height, 'quotes': why, 'partial': partial, 'coverage': coverage,
                       'rejected_unverified_side': {k: sum(s['status'] == 'chosen_side_book_unverified' for s in v) for k, v in signals.items()}}}


def replay_due(vike: Vike, now: float, progress=print) -> dict:
    from . import binding
    records = store.journals(DIR)
    done = {r['instant'] for r in records}
    out = {}
    for t in instants_between(first_instant(), now):
        if t in done:
            continue
        path = snapshot_path(t)
        snap = json.loads(path.read_text()) if path.exists() else None
        verdict = classify_instant(t, now, None if snap is None else snap['received'])
        body = replay_instant(vike, t, snap, records, progress) if verdict == 'replay' else {}
        if verdict != 'replay' and snap is not None:
            body = {'counts': {'universe': len(snap['rows']), 'rows': 0}}      # listed, never observed
        record = {'instant': t, 'date': str(day_of(t)), 'verdict': verdict, 'computed': time.time(), 'binding': binding.fingerprint(),
                  'universe_sha256': store.sha(path) if verdict == 'replay' else None,
                  'universe_received': None if snap is None else snap['received']} | body
        digest = store.append_journal(DIR, record)
        records.append(record)
        registry({'stage': 'instant', 'date': record['date'], 'verdict': verdict, 'partial': record.get('partial', False),
                  'journal_sha256': digest})
        out[record['date']] = {'verdict': verdict, 'forecast_failures': record.get('forecast_failures') or {}} | record.get('counts', {})
    return out


def registry(entry: dict) -> None:
    """Every processed instant and evaluation is appended; nothing is ever removed."""
    path = ROOT / 'experiments/results/registry.jsonl' if DIR == REAL_DIR else DIR / 'registry.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as f:
        f.write(json.dumps({'run': 'vike_replay_1', 'utc': datetime.now(timezone.utc).isoformat(), **entry}, sort_keys=True) + '\n')


# --- settlement ---------------------------------------------------------------------------------------------------------------
def verify_conditions(vike: Vike, wanted: dict, now: float, progress=print, session=None) -> dict:
    """wanted: condition id -> (tokens, listed end). Verified records are appended to proofs.jsonl; the rest stays pending and is
    asked again next run. The listed end only decides when a legacy condition is worth a provider request, never settlement."""
    from ..multi_strategy import settlement as legacy
    from . import chain
    have = proofs()
    todo = {c.lower(): v for c, v in wanted.items() if c.lower() not in have}
    out = {'due': len(todo), 'verified': 0, 'pending': 0, 'unsupported': 0, 'complete': True}
    if not todo:
        return out
    cache = legacy.ProofCache(DIR / 'proofs.jsonl')
    own = session is None
    rpc = chain.Session(DIR) if own else session
    v2 = {c: v for c, v in todo.items() if settlement_v2.identity(c, v[0])}
    old = sorted((c for c in todo if c not in v2), key=lambda c: (todo[c][1], c))
    try:
        verifier = None
        for n, cid in enumerate(sorted(v2)):
            if verifier is None or n % 100 == 0:                  # a fresh pinned block, so the endpoint still holds its state
                verifier = settlement_v2.Verifier(rpc)
            record = verifier.verify(cid, v2[cid][0])
            if record['status'] == 'verified':
                cache.store(record)
            out[record['status']] += 1
        ended = [c for c in old if todo[c][1] < now]
        out['pending'] += len(old) - len(ended)
        latest = int(rpc.call('eth_blockNumber'), 16) if ended else None
        for n, cid in enumerate(ended):
            if n >= LEGACY_SETTLEMENTS_PER_RUN:
                out['pending'] += len(ended) - n
                out['complete'] = False
                break
            tokens = [str(x) for x in todo[cid][0]]
            hint = _sealed_hint(vike, cid)
            if not hint:
                vike.get('replay settlement', f'/v1/polymarket/settlements/{cid}', fresh=True, outcome_cids={cid})
                hint = _sealed_hint(vike, cid)
            if not hint:
                out['pending'] += 1
                continue
            record = legacy.fetch_record(cid, tokens, vike_get=None, rpc=rpc, latest_block=latest, stored_hint=[hint])
            if record['status'] == 'verified':
                cache.store(record)
                out['verified'] += 1
            else:
                out['pending'] += 1
    except (Stop, RuntimeError) as exc:                          # a refusal or a transport failure: stop once, never loop
        progress(f'settlement stopped, the rest stays pending: {exc}')
        out |= {'complete': False, 'stopped': str(exc)}
    finally:
        rpc.close() if own else rpc.flush()
    return out


def _sealed_hint(vike: Vike, cid: str):
    """The latest provider row that names a resolution block. It only says where to look and proves nothing."""
    found = None
    for line in vike.sealed.read_text().splitlines() if vike.sealed.exists() else []:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get('condition_id') == cid and row.get('resolved_block'):
            found = row
    return found


def settle(vike: Vike, now: float, progress=print, session=None) -> dict:
    """Every position without a proof, whatever happened to it in an earlier run."""
    wanted = {}
    for positions in accounts(store.journals(DIR)).values():
        for p in positions:
            wanted[p['cid']] = (None, 0)
    if not wanted:
        return {'due': 0}
    rows = {r['cid']: r for record in store.journals(DIR) for r in record.get('rows', [])}
    return verify_conditions(vike, {c: ((rows[c]['token_a'], rows[c]['token_b']), rows[c]['end_ts']) for c in wanted}, now, progress,
                             session)


# --- run ----------------------------------------------------------------------------------------------------------------------
def run(now: float | None = None, progress=print) -> dict:
    """The only entry point of the daily command. Raises binding.Incompatible or preflight.Blocked before any request."""
    from . import binding, chain, preflight, replay_eval, replay_status
    now = now or time.time()
    out: dict = {}
    with store.lock(DIR):
        preflight.require(binding.check())
        binding.check_journals(store.journals(DIR))       # a changed or missing frozen file also stops everything here
        vike = Vike('replay')
        session = chain.Session(DIR)                      # one RPC budget and one refusal latch for the whole run
        steps = (('settlement', lambda: settle(vike, now, progress, session)), ('instants', lambda: replay_due(vike, now, progress)),
                 ('next_snapshot', lambda: take_snapshot(vike, now, progress)),
                 ('evaluation', lambda: replay_eval.run_due(vike, now, progress, session)))
        try:
            for name, step in steps:
                try:
                    out[name] = step()
                except Stop as exc:
                    out.setdefault('stopped', {})[name] = str(exc)
                except Exception as exc:              # reported, never swallowed: the next steps still run
                    out.setdefault('errors', {})[name] = f'{type(exc).__name__}: {exc}'
        finally:
            session.close()
        out['storage'] = storage.snapshot(vike.storage, STATE)          # amendment A17: the active-storage ceiling is checked by every request
        out['report'] = str(replay_status.write(now, out))
    return out


def status() -> dict:
    from . import replay_status
    return replay_status.summary(time.time())
