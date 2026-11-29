"""Bounded, outcome-blind Gamma discovery and validated CLOB REST snapshots.

The public endpoints do not establish that trading is legally available. Records
marked restricted, or lacking explicit restriction status, are never admitted.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import re
import time

from appl.em1_paper.engine import HORIZONS, RATES

TAGS = {'sports': 'sports', 'politics': 'politics', 'economy': 'economics',
        'finance': 'finance', 'tech': 'technology', 'pop-culture': 'culture', 'other': 'world'}
CATEGORY_DISCOVERY_TAGS = ('sports','crypto','weather','politics','elections','geopolitics',
                           'economy','finance','tech','ai','pop-culture','other')


def _array(value):
    try:
        return json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError):
        return None


def restriction_classifications(raw, event):
    """Preserve separate metadata states; these flags do not establish data-use permission."""
    market, event_flag = raw.get('restricted'), event.get('restricted')
    result = []
    if market is None or not isinstance(market, bool):
        result.append('MARKET_RESTRICTION_UNKNOWN')
    if event_flag is None or not isinstance(event_flag, bool):
        result.append('EVENT_RESTRICTION_UNKNOWN')
    if market is True or event_flag is True:
        result.append('EXPLICITLY_RESTRICTED')
    if market is False and event_flag is False:
        result.append('EXPLICITLY_UNRESTRICTED')
    if isinstance(market, bool) and isinstance(event_flag, bool) and market != event_flag:
        result.append('CONFLICTING_RESTRICTION_METADATA')
    result.append('PUBLIC_RESEARCH_ACCESS_UNVERIFIED')
    return result


def normalize_market(raw, event, category):
    if raw.get('restricted') is not False or event.get('restricted') is not False:
        return None, 'restricted_or_unknown'
    if not (raw.get('active') is True and raw.get('closed') is False and
            raw.get('acceptingOrders') is True and raw.get('enableOrderBook') is True):
        return None, 'not_accepting'
    tokens, outcomes = _array(raw.get('clobTokenIds')), _array(raw.get('outcomes'))
    if not isinstance(tokens, list) or len(tokens) != 2 or not all(str(x).isdecimal() for x in tokens):
        return None, 'invalid_tokens'
    numeric_tokens = [int(x) for x in tokens]
    if any(x <= 0 or x >= 2**256 for x in numeric_tokens) or len(set(numeric_tokens)) != 2:
        return None, 'invalid_tokens'
    tokens = [str(x) for x in numeric_tokens]
    if not isinstance(outcomes, list) or len(outcomes) != 2 or not all(isinstance(x, str) and x for x in outcomes):
        return None, 'invalid_outcomes'
    condition, event_id = raw.get('conditionId'), event.get('id')
    try:
        end_date = datetime.fromisoformat(raw['endDate'].replace('Z', '+00:00'))
        if end_date.tzinfo is None or end_date.utcoffset() is None:
            raise ValueError('end date has no UTC offset')
        end = end_date.timestamp()
    except (KeyError, TypeError, ValueError):
        return None, 'invalid_end'
    if not isinstance(condition,str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',condition) or not event_id or category not in RATES:
        return None, 'invalid_identity_or_category'
    question = raw.get('question')
    if not isinstance(question,str) or not question.strip():
        return None, 'missing_market_question'
    market = {'venue':'polymarket-international', 'id': condition.lower(), 'event_id': str(event_id),
              'related_event': event.get('seriesSlug'), 'question':question,
              'tokens': list(map(str, tokens)), 'outcomes': outcomes, 'end': end,
              'category': category, 'accepting': True,
              'restriction_flags':{'market':raw.get('restricted'),'event':event.get('restricted')}}
    market['metadata_version'] = hashlib.sha256(json.dumps(market,sort_keys=True).encode()).hexdigest()
    return market, None


def discover(client, now, max_markets, duration):
    coverage = {'pages_requested': 0, 'markets_returned': 0, 'unique_events': 0,
                'category_distribution': {}, 'rejections': {}, 'upcoming_decisions': {h: 0 for h in HORIZONS}}
    rejected, categories, restrictions, events, seen, admitted = Counter(), Counter(), Counter(), set(), set(), []
    for category, tag in TAGS.items():
        for offset in (0, 1):
            response = client.get_json('https://gamma-api.polymarket.com/events',
                {'active': 'true', 'closed': 'false', 'tag_slug': tag, 'limit': 1, 'offset': offset})
            coverage['pages_requested'] += 1
            for event in response:
                events.add(str(event.get('id')))
                for raw in event.get('markets', []):
                    coverage['markets_returned'] += 1
                    categories[category] += 1
                    restrictions.update(restriction_classifications(raw, event))
                    market, reason = normalize_market(raw, event, category)
                    if reason:
                        rejected[reason] += 1
                        continue
                    if market['id'] in seen:
                        rejected['duplicate'] += 1
                        continue
                    seen.add(market['id'])
                    for h, seconds in HORIZONS.items():
                        if now < market['end'] - seconds <= now + duration:
                            coverage['upcoming_decisions'][h] += 1
                    admitted.append(market)
            if len(response) < 1:
                break
    # Also search each future horizon window, rather than relying on the first
    # events in a category. Category is admitted only when the source supplies it.
    for horizon, seconds in HORIZONS.items():
        lower = datetime.fromtimestamp(now + seconds, timezone.utc).isoformat()
        upper = datetime.fromtimestamp(now + seconds + duration, timezone.utc).isoformat()
        response = client.get_json('https://gamma-api.polymarket.com/markets',
            {'active':'true', 'closed':'false', 'end_date_min':lower, 'end_date_max':upper, 'limit':10})
        coverage['pages_requested'] += 1
        for raw in response:
            coverage['markets_returned'] += 1
            category = raw.get('category')
            categories[str(category or 'unknown')] += 1
            for event in raw.get('events') or []:
                events.add(str(event.get('id')))
                restrictions.update(restriction_classifications(raw, event))
                market, reason = normalize_market(raw, event, category)
                if reason:
                    rejected[reason] += 1
                    continue
                if market['id'] in seen:
                    rejected['duplicate'] += 1
                    continue
                seen.add(market['id'])
                for h, offset in HORIZONS.items():
                    if now < market['end'] - offset <= now + duration:
                        coverage['upcoming_decisions'][h] += 1
                admitted.append(market)
    admitted.sort(key=lambda m: (min((m['end'] - s for s in HORIZONS.values() if m['end'] - s > now), default=float('inf')), m['id']))
    coverage.update(unique_events=len(events), category_distribution=dict(categories), restriction_classifications=dict(restrictions), rejections=dict(rejected), admitted=len(admitted))
    return admitted[:max_markets], coverage


def validate_book(raw, token, condition, start, receipt):
    """Validate identity, depth, tick, minimum size, and request timing."""
    try:
        if raw['asset_id'] != token or raw['market'] != condition:
            raise ValueError('identity_mismatch')
        tick, minimum = float(raw['tick_size']), float(raw['min_order_size'])
        if not 0 < tick < 1 or not math.isfinite(minimum) or minimum <= 0:
            raise ValueError('invalid_parameters')
        if receipt < start or receipt - start > 10:
            raise ValueError('request_stale')
        exchange_ts = float(raw['timestamp']) / 1000
        if not math.isfinite(exchange_ts) or exchange_ts < start - 60 or exchange_ts > receipt + 2:
            raise ValueError('exchange_timestamp_stale_or_future')
        levels = {}
        for side in ('bids', 'asks'):
            levels[side] = []
            for item in raw[side]:
                price, size = float(item['price']), float(item['size'])
                if not (math.isfinite(price) and math.isfinite(size) and 0 < price < 1 and size > 0 and abs(price / tick - round(price / tick)) < 1e-7):
                    raise ValueError('invalid_level')
                levels[side].append([price, size])
        if any(len({p for p, _ in levels[side]}) != len(levels[side]) for side in ('bids', 'asks')):
            raise ValueError('duplicate_price_level')
        if not levels['bids'] or not levels['asks'] or max(p for p, _ in levels['bids']) >= min(p for p, _ in levels['asks']):
            raise ValueError('empty_or_crossed')
        payload = {'source': 'https://clob.polymarket.com/book', 'token_id': token,
                   'condition_id': condition, 'request_started_at': start, 'received_at': receipt,
                   'exchange_timestamp': raw.get('timestamp'), 'exchange_hash': raw.get('hash'),
                   'tick_size': tick, 'min_order_size': minimum, **levels, 'verified': True}
        payload['book_id'] = hashlib.sha256(json.dumps([token, raw.get('hash'), levels], sort_keys=True).encode()).hexdigest()
        return payload, None
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        return None, str(exc)


def discover_keyset(client, engine, now, max_pages=4, page_size=50, independence=None, verify_market_info=False, tag_slug=None, clock=None):
    """Checkpoint each completed keyset page; failed pages are replayed safely.

    This is a diagnostic listing only. Embedded event tags and both explicit
    restriction flags are required. No inference about public-use permission or
    independence is made. The caller must keep confirmation disabled.
    """
    if not 1 <= page_size <= 100 or not 1 <= max_pages <= 20:
        raise ValueError('invalid discovery page bounds')
    if tag_slug is not None and tag_slug not in CATEGORY_DISCOVERY_TAGS:
        raise ValueError('unsupported discovery tag')
    scope = 'markets' if tag_slug is None else 'events:'+tag_slug
    db = engine.db
    db.execute('CREATE TABLE IF NOT EXISTS discovery_cursor (name TEXT PRIMARY KEY, cursor TEXT, cycle INTEGER NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS discovery_cursors_seen (cycle INTEGER NOT NULL, cursor TEXT NOT NULL, PRIMARY KEY(cycle,cursor))')
    db.execute('CREATE TABLE IF NOT EXISTS discovery_scoped_cursors_seen (scope TEXT NOT NULL, cycle INTEGER NOT NULL, cursor TEXT NOT NULL, PRIMARY KEY(scope,cycle,cursor))')
    db.execute('CREATE TABLE IF NOT EXISTS discovery_event_cache (id TEXT PRIMARY KEY, observed REAL NOT NULL, payload TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS discovery_seen_conditions (id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS discovery_seen_tokens (id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS discovery_seen_events (id TEXT PRIMARY KEY)')
    db.execute('CREATE TABLE IF NOT EXISTS discovery_seen_groups (id TEXT PRIMARY KEY)')
    db.execute('INSERT OR IGNORE INTO discovery_cursor VALUES (?,NULL,0)',(scope,))
    db.commit()
    state = db.execute('SELECT cursor,cycle FROM discovery_cursor WHERE name=?',(scope,)).fetchone()
    if state is None or not isinstance(state['cycle'], int) or state['cycle'] < 0 or (state['cursor'] is not None and (not isinstance(state['cursor'],str) or not state['cursor'])):
        raise ValueError('invalid discovery checkpoint')
    cursor, cycle = state['cursor'], state['cycle']
    counts = Counter()
    seen_conditions, seen_tokens, seen_events, seen_groups = set(), set(), set(), set()
    admitted = []
    progression = []
    event_fetches = 0
    last_observed = float(now)
    categories = [('sports','sports'), ('crypto','crypto'), ('weather','weather'),
                  ('politics','politics'), ('elections','politics'), ('geopolitics','geopolitics'),
                  ('economy','economy'), ('finance','finance'), ('tech','tech'),
                  ('ai','tech'), ('pop-culture','pop-culture'), ('other','other')]
    for _ in range(max_pages):
        params = {'closed':'false', 'limit':page_size, 'include_tag':'true'} if tag_slug is None else {'closed':'false','limit':min(page_size,5),'tag_slug':tag_slug}
        if cursor:
            params['after_cursor'] = cursor
        endpoint='markets' if tag_slug is None else 'events'
        response = client.get_json('https://gamma-api.polymarket.com/'+endpoint+'/keyset', params)
        if not isinstance(response, dict) or not isinstance(response.get(endpoint), list):
            raise ValueError('invalid keyset response')
        counts['requests'] += 1
        counts['pages'] += 1
        next_cursor = response.get('next_cursor')
        if next_cursor is not None and (not isinstance(next_cursor, str) or not next_cursor):
            raise ValueError('invalid keyset cursor')
        if next_cursor and (next_cursor == cursor or db.execute(
                'SELECT 1 FROM discovery_scoped_cursors_seen WHERE scope=? AND cycle=? AND cursor=?', (scope,cycle,next_cursor)).fetchone()):
            raise ValueError('keyset cursor repeated')
        if tag_slug is None:
            counts['market_rows_truncated'] += max(0,len(response['markets'])-page_size)
            rows=response['markets'][:page_size]
        else:
            rows=[]
            event_limit=min(page_size,5)
            counts['event_rows_truncated'] += max(0,len(response['events'])-event_limit)
            for event in response['events'][:event_limit]:
                counts['event_rows'] += 1
                if not isinstance(event,dict):
                    counts['invalid_event'] += 1
                    continue
                tags=event.get('tags')
                if not isinstance(tags,list) or tag_slug not in {t.get('slug') for t in tags if isinstance(t,dict)}:
                    counts['tag_filter_unverified_or_mismatched'] += 1
                    continue
                markets=event.get('markets')
                if not isinstance(markets,list):
                    counts['event_markets_missing'] += 1
                    continue
                # Cap processing of large embedded event payloads and disclose
                # truncation. The HTTP client's separate body cap remains active.
                counts['event_markets_truncated'] += max(0,len(markets)-100)
                identity={k:event.get(k) for k in ('id','restricted','tags','seriesSlug')}
                rows.extend({**market,'events':[identity]} for market in markets[:100] if isinstance(market,dict))
        for raw in rows:
            counts['market_rows'] += 1
            counts['active_markets'] += raw.get('active') is True
            counts['accepting_markets'] += raw.get('acceptingOrders') is True
            cid = raw.get('conditionId')
            if not isinstance(cid,str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',cid):
                counts['invalid_condition'] += 1
                continue
            cid=cid.lower()
            if cid in seen_conditions:
                counts['duplicate_condition'] += 1
                continue
            seen_conditions.add(cid)
            tokens = _array(raw.get('clobTokenIds'))
            if isinstance(tokens, list):
                seen_tokens.update(str(int(x)) for x in tokens if str(x).isdecimal() and 0 < int(x) < 2**256)
            events = raw.get('events') or []
            if len(events) != 1:
                counts['ambiguous_event'] += 1
                continue
            event = events[0]
            event_id = str(event.get('id') or '')
            if event_id: seen_events.add(event_id)
            if event.get('seriesSlug'): seen_groups.add(str(event['seriesSlug']))
            # Retrieve authoritative event details only for potentially admissible
            # market records; a missing flag is never converted into false.
            if raw.get('restricted') is False and event_id.isdecimal() and (event.get('restricted') is None or not event.get('tags')):
                cached = db.execute('SELECT observed,payload FROM discovery_event_cache WHERE id=?', (event_id,)).fetchone()
                if cached and 0 <= now-cached['observed'] <= 300:
                    event = json.loads(cached['payload'])
                elif event_fetches < 10:
                    detail = client.get_json('https://gamma-api.polymarket.com/events/'+event_id)
                    counts['requests'] += 1
                    event_fetches += 1
                    if isinstance(detail, dict) and str(detail.get('id')) == event_id:
                        event = {k:detail.get(k) for k in ('id', 'restricted', 'tags', 'seriesSlug')}
                        if not event.get('tags'):
                            tags_response = client.get_json('https://gamma-api.polymarket.com/events/'+event_id+'/tags')
                            counts['requests'] += 1
                            if isinstance(tags_response, list):
                                event['tags'] = tags_response
                        with db:
                            db.execute('INSERT OR REPLACE INTO discovery_event_cache VALUES (?,?,?)', (event_id, now, json.dumps(event, sort_keys=True)))
                    else:
                        counts['event_detail_identity_error'] += 1
            if event.get('seriesSlug'): seen_groups.add(str(event['seriesSlug']))
            for flag in restriction_classifications(raw, event):
                counts['restriction:'+flag] += 1
            tags = event.get('tags')
            if not isinstance(tags, list) or not tags:
                counts['missing_event_tags'] += 1
                continue
            slugs = {x.get('slug') for x in tags if isinstance(x, dict)}
            # Preserve the registered first-match precedence. The historical
            # wildcard assigned every other slug to "other", but a generic or
            # unrelated tag does not establish that mapping prospectively.
            category = next((cat for tag, cat in categories if tag in slugs), None)
            if category is None:
                counts['unmapped_category'] += 1
                continue
            market, reason = normalize_market(raw, event, category)
            if reason:
                counts['rejected:'+reason] += 1
                continue
            if verify_market_info:
                from appl.em1_paper.market_metadata import observe_market_info
                try:
                    market['current_market_info'] = observe_market_info(client,market['id'],raw)
                    counts['requests'] += 1
                except ValueError as exc:
                    market['current_market_info'] = {'verified':False,'reason':str(exc)}
            observed = float(clock()) if clock is not None else float(now)
            if not math.isfinite(observed) or observed < last_observed:
                raise ValueError('invalid discovery receipt time')
            last_observed = observed
            market['independence'] = independence(market, observed) if independence else {'status':'UNKNOWN_INDEPENDENCE','reasons':['screening not configured']}
            try:
                prior = db.execute('SELECT metadata FROM markets WHERE id=?', (market['id'],)).fetchone()
                if not prior or json.loads(prior['metadata']) != market:
                    engine.admit(market, observed)
            except ValueError:
                counts['identity_conflict'] += 1
                continue
            admitted.append(market)
            counts['admitted'] += 1
            counts['category:'+category] += 1
            for horizon,seconds in HORIZONS.items():
                if market['end']-seconds > observed:
                    counts['future_horizon:'+horizon] += 1
        # If interrupted before this point, replay is safe because admission is
        # idempotent and schedules/identity are keyed to the original market.
        with db:
            for table,values in (('discovery_seen_conditions',seen_conditions),('discovery_seen_tokens',seen_tokens),('discovery_seen_events',seen_events),('discovery_seen_groups',seen_groups)):
                db.executemany('INSERT OR IGNORE INTO '+table+' VALUES (?)',[(value,) for value in values])
            if next_cursor:
                db.execute('INSERT INTO discovery_scoped_cursors_seen VALUES (?,?,?)', (scope,cycle,next_cursor))
                db.execute('UPDATE discovery_cursor SET cursor=? WHERE name=?', (next_cursor,scope))
            else:
                db.execute('DELETE FROM discovery_scoped_cursors_seen WHERE scope=? AND cycle=?', (scope,cycle))
                db.execute('UPDATE discovery_cursor SET cursor=NULL,cycle=cycle+1 WHERE name=?',(scope,))
        progression.append({'cursor_in':cursor, 'cursor_out':next_cursor})
        cursor = next_cursor
        if not cursor:
            break
    return admitted, {**counts, 'pages_requested':counts['pages'], 'markets_returned':counts['market_rows'],
                      'unique_conditions':len(seen_conditions), 'unique_tokens':len(seen_tokens),
                      'unique_events':len(seen_events), 'unique_related_groups':len(seen_groups),
                      'cumulative_unique_conditions':db.execute('SELECT count(*) FROM discovery_seen_conditions').fetchone()[0],
                      'cumulative_unique_tokens':db.execute('SELECT count(*) FROM discovery_seen_tokens').fetchone()[0],
                      'cumulative_unique_events':db.execute('SELECT count(*) FROM discovery_seen_events').fetchone()[0],
                      'cumulative_unique_groups':db.execute('SELECT count(*) FROM discovery_seen_groups').fetchone()[0],
                      'cursor_progression':progression,
                      'protocol':'Gamma '+endpoint+' keyset; diagnostic only', 'scope':scope}
