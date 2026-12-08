"""Delayed daily replay of the frozen forecast-only (W1) and culture (C1) models on recorded Vike quotes.

Foreground, started by hand, once a day after 14:11 UTC. NOT real-time execution: each decision is computed after the fact.
One run does three things, in this order:

  1. replay the instant (14:00 UTC) whose execution window closed in the last 24 hours, using ONLY the universe snapshot taken
     before that instant. An instant without such a snapshot, or older than 24 hours, is recorded as missed and never filled in;
  2. settle open positions (provider settlement, then the on-chain proof where the token mapping allows one);
  3. snapshot the universe for the next instant.

Positions are keyed (model, arm, condition, side): running twice changes nothing. No order exists anywhere.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import date, datetime, timedelta, timezone

import polars as pl

from ..config import Config
from . import ROOT, STATE, culture, dataset, discovery, economics, models, quotes, sample, weather
from .client import Stop, Vike

DIR = STATE / 'replay'
MODELS = ('W1', 'C1', 'EM1', 'EM2-MF-0')
ARMS = ('reference', 'TARGET50')
DAY = 86_400
CULTURE_QUERIES = discovery.CULTURE_WORDS
METADATA_PER_RUN = 60


def instants_between(first: float, now: float) -> list[int]:
    """14:00 UTC instants from `first` whose execution window has closed."""
    out, t = [], sample.decision_ts(datetime.fromtimestamp(first, timezone.utc).date())
    while t + quotes.AFTER_S <= now:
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


def state_load() -> dict:
    path = DIR / 'state.json'
    return json.loads(path.read_text()) if path.exists() else {'instants': {}, 'positions': {}}


def state_save(state: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = DIR / 'state.tmp'
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
    tmp.replace(DIR / 'state.json')


def snapshot_path(t: int):
    return DIR / f'universe_{t}.json'


def next_instant(now: float) -> int:
    t = sample.decision_ts(datetime.fromtimestamp(now, timezone.utc).date())
    return t if now < t - 600 else t + DAY


def take_snapshot(vike: Vike, now: float, progress=print) -> dict:
    """Markets that the next instant would decide on, as listed and described NOW (before the instant)."""
    t = next_instant(now)
    path = snapshot_path(t)
    if path.exists():
        return {'instant': t, 'status': 'already taken'}
    day = datetime.fromtimestamp(t, timezone.utc).date()
    stamp = day.isoformat()
    registry, seen_c, seen_t = sample.guards()
    cities = sample.city_metadata()
    target = day + timedelta(days=1)
    rows, why, partial = [], {}, None

    def refuse(reason):
        why[reason] = why.get(reason, 0) + 1

    for city in sorted(cities, key=lambda c: hashlib.sha256(f'{stamp}:{c}'.encode()).hexdigest()):       # a stop favours no city
        try:
            got = vike.get(f'snapshot weather {city} {stamp}', '/v1/polymarket/markets',
                           {'query': f'highest temperature {city.replace("-", " ")}', 'limit': 100}, fresh=True)
        except Stop as exc:                  # keep what was listed: the instant is not lost
            partial = str(exc)
            break
        for r in got:
            m = sample.WEATHER_SLUG.match(r['slug'])
            if not m or m.group(1) != city or date(2026, sample.MONTHS.index(m.group(2)) + 1, int(m.group(3))) != target:
                continue
            reason = sample.refusal(r, registry, seen_c, seen_t)
            if reason and reason != 'token_mapping_unverifiable':
                refuse(reason)
                continue
            lo, hi, unit = sample.parse_bracket(m.group(4))
            if unit != cities[city]['unit']:
                refuse('unit_conflicts_with_rules')
                continue
            rows.append({'study': 'weather', 'cid': r['condition_id'], 'token_a': str(r['token_ids'][0]), 'token_b': str(r['token_ids'][1]),
                         'event_id': f'wx:{city}:{target}', 'category': 'weather', 'domain': 'weather', 'city': city, 'lo': lo, 'hi': hi,
                         'unit': unit, 'station': cities[city]['station'], 'obs_date': str(target), 'exhaustive': False, 'horizon': '24h',
                         't': t, 'end_ts': r['end_date'] // 1000, 'verifiable': reason is None})
    ends = {day + timedelta(days=d): h for h, d in culture.HORIZON_DAYS.items()}
    listed = {}
    for word in () if partial else CULTURE_QUERIES:
        try:
            got = vike.get(f'snapshot culture {word} {stamp}', '/v1/polymarket/markets', {'query': word, 'active': 'true', 'limit': 100}, fresh=True)
        except Stop as exc:                  # keep the weather part rather than lose the whole instant
            partial = str(exc)
            break
        for r in got:
            if r.get('end_date') and sample.utc_date(r['end_date'] / 1000) in ends:
                listed[r['condition_id']] = r
    have = culture.metadata_cache()
    trained, families = culture.training_identity()
    spent = 0
    for cid, r in sorted(listed.items()):
        reason = sample.refusal(r, registry, seen_c, seen_t)
        if reason and reason != 'token_mapping_unverifiable':
            refuse(reason)
            continue
        if culture.H.slug_family(r['slug']) in families:
            refuse('family_in_training_pool')
            continue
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
            continue
        if str(meta['event_id']) in trained:
            refuse('event_in_datasets_A_or_A2')
            continue
        rows.append({'study': 'culture', 'cid': cid, 'token_a': str(r['token_ids'][0]), 'token_b': str(r['token_ids'][1]),
                     'event_id': f"ev:{meta['event_id']}", 'category': 'pop-culture', 'domain': 'pop-culture',
                     'horizon': ends[sample.utc_date(r['end_date'] / 1000)], 't': t, 'end_ts': r['end_date'] // 1000, 'verifiable': reason is None})
    DIR.mkdir(parents=True, exist_ok=True)
    if partial and not rows:
        raise Stop(partial)
    received = time.time()
    path.write_text(json.dumps({'instant': t, 'received': received, 'rows': rows, 'excluded': why, 'culture_incomplete': partial}))
    progress(f'universe for {stamp} 14:00 UTC: {len(rows)} markets; excluded {why}')
    return {'instant': t, 'rows': len(rows), 'status': 'taken' if received < t else 'TOO LATE: received after the instant'}


def replay_instant(vike: Vike, t: int, snap: dict, state: dict, progress=print) -> dict:
    if not snap['rows']:
        return {'rows': 0}
    rows = pl.DataFrame(snap['rows'], infer_schema_length=None)
    got = quotes.acquire(rows, vike, f'replay {t}', progress)
    if got['stopped']:
        raise Stop(got['stopped'])
    frame, why = dataset.build(rows)
    wx = frame.filter(pl.col('study') == 'weather')
    if wx.height:
        last = date.fromisoformat(wx['obs_date'].max())
        weather.extend_ranges(last)
    frame, _ = models.add_weather(frame, corrected=True)          # amendment A3
    frame = models.add_fixed(frame)
    scored = frame.filter(models.scored(frame))
    counts = {'rows': frame.height, 'scored': scored.height, 'quotes': why, 'signals': {}}
    record = {'instant': t, 'universe_received': snap['received'], 'computed': time.time(), 'signals': {}}
    verifiable = {r['cid']: r['verifiable'] for r in snap['rows']}
    for model in MODELS:
        sigs = economics.signals(scored, model)
        counts['signals'][model] = len(sigs)
        record['signals'][model] = sigs
        for arm in ARMS:
            book = state['positions'].setdefault(f'{model}|{arm}', {})
            open_now = [p for p in book.values() if p['payoff'] is None]
            equity = economics.CAPITAL + sum(p['shares'] * p['payoff'] - p['cost'] for p in book.values() if p['payoff'] is not None)
            for pos in open_positions(sigs, arm, open_now, equity):
                book.setdefault(f"{pos['cid']}|{pos['side']}", pos | {'verifiable': verifiable[pos['cid']], 'settlement': None})
    with (DIR / 'journal.jsonl').open('a') as f:
        f.write(json.dumps(record, sort_keys=True) + '\n')
    return counts


def open_positions(sigs: list, arm: str, held: list, equity: float) -> list:
    """The same limits as economics.simulate, applied to a persistent account with `held` open positions."""
    cash = equity - sum(p['cost'] for p in held)
    out, keys = [], {(p['cid'], p['side']) for p in held}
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
        out.append(s | {'shares': shares, 'cost': shares * (s['price'] + fee), 'fee': fee, 'payoff': None})
        keys.add((s['cid'], s['side']))
    return out


def settle(vike: Vike, state: dict, now: float, progress=print) -> dict:
    """Provider settlement first; the position is settled only when the chain proof agrees. Otherwise it stays pending."""
    from ..ingestion.rpc import RpcClient, RpcNotConfigured
    from ..multi_strategy import settlement as S
    waiting = {}
    for book in state['positions'].values():
        for pos in book.values():
            if pos['payoff'] is None and pos.get('settlement') != 'provider_reported_not_verifiable':
                waiting.setdefault(pos['cid'], []).append(pos)
    due = {c: ps for c, ps in waiting.items() if min(p['t'] for p in ps) + DAY < now}
    if not due:
        return {'due': 0}
    tokens = {}
    for path in DIR.glob('universe_*.json'):
        for r in json.loads(path.read_text())['rows']:
            tokens[r['cid']] = [r['token_a'], r['token_b']]
    cache = S.ProofCache(DIR / 'proofs.jsonl')
    try:
        rpc = RpcClient()
        latest = int(rpc.call('eth_blockNumber'), 16)
    except (RpcNotConfigured, RuntimeError) as exc:
        progress(f'chain reads unavailable, positions stay pending: {exc}')
        return {'due': len(due), 'settled': 0}
    settled = unverifiable = 0
    for cid, positions in sorted(due.items()):
        hint = vike.get('replay settlement', f'/v1/polymarket/settlements/{cid}', fresh=True, outcome_cids={cid})
        if not hint:
            continue
        sealed = [json.loads(x) for x in vike.sealed.read_text().splitlines() if cid.lower() in x]
        if not sealed:
            continue
        if not all(p['verifiable'] for p in positions):
            for p in positions:
                p['settlement'] = 'provider_reported_not_verifiable'
                p['provider_payouts'] = sealed[-1].get('payouts')
            unverifiable += 1
            continue
        rec = S.fetch_record(cid, tokens[cid], vike_get=None, rpc=rpc, latest_block=latest, stored_hint=[sealed[-1] | {'condition_id': cid.lower()}])
        cache.store(rec)
        if rec['status'] != 'verified':
            continue
        pay = rec['token_payouts']
        for p in positions:
            token = tokens[cid][0 if p['side'] == 'A' else 1]
            p['payoff'], p['settlement'] = pay[token], 'verified_on_chain'
        settled += 1
    rpc.close()
    return {'due': len(due), 'settled': settled, 'not_verifiable': unverifiable}


def run(now: float | None = None, progress=print) -> dict:
    now = now or time.time()
    vike = Vike('replay')
    state = state_load()
    first = state.setdefault('first_instant', sample.decision_ts(datetime(2026, 12, 8).date()))
    out = {'instants': {}}
    try:
        for t in instants_between(first, now):
            if str(t) in state['instants']:
                continue
            snap = json.loads(snapshot_path(t).read_text()) if snapshot_path(t).exists() else None
            verdict = classify_instant(t, now, None if snap is None else snap['received'])
            detail = replay_instant(vike, t, snap, state, progress) if verdict == 'replay' else {}
            state['instants'][str(t)] = {'verdict': verdict} | detail
            out['instants'][datetime.fromtimestamp(t, timezone.utc).date().isoformat()] = state['instants'][str(t)]
            state_save(state)
        out['settlement'] = settle(vike, state, now, progress)
        state_save(state)
        out['next_snapshot'] = take_snapshot(vike, now, progress)
    except Stop as exc:
        out['stopped'] = str(exc)
    state_save(state)
    return out


def status() -> dict:
    state = state_load()
    out = {'instants_processed': len(state['instants']),
           'verdicts': {v: sum(i['verdict'] == v for i in state['instants'].values()) for v in {i['verdict'] for i in state['instants'].values()}},
           'accounts': {}}
    for key, book in state['positions'].items():
        done = [p for p in book.values() if p['payoff'] is not None]
        claimed = [p for p in book.values() if p['payoff'] is None and p.get('settlement') == 'provider_reported_not_verifiable'
                   and p.get('provider_payouts')]
        out['accounts'][key] = {'positions': len(book), 'settled_verified': len(done), 'pending': len(book) - len(done),
                                'pending_with_provider_result_unverified': len(claimed),
                                'unverified_net_usd_not_counted': round(sum(
                                    p['shares'] * (p['provider_payouts'][0 if p['side'] == 'A' else 1] > 0) - p['cost'] for p in claimed), 2),
                                'net_settled_usd': round(sum(p['shares'] * p['payoff'] - p['cost'] for p in done), 2),
                                'committed_pending_usd': round(sum(p['cost'] for p in book.values() if p['payoff'] is None), 2)}
    return out
