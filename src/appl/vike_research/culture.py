"""CULT-CAL-1 sample: candidates from listing rows, official category and event identity from one metadata record each."""
from __future__ import annotations

import collections
import gzip
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone

import polars as pl

from ..config import Config
from ..multi_strategy import holdout_identity as H
from . import ROOT, STATE
from .client import Stop, Vike, day_ms, in_protected
from .discovery import CULTURE_WORDS, cached_listings, listing, order
from .sample import CULTURE_ENDS, HISTORY_FLOOR, RESERVED_FROM, decision_ts, guards, refusal, utc_date

PER_EVENT, HORIZON_DAYS = 4, {'24h': 1, '7d': 7}
SUBCATEGORIES = (('nominations', ('nominat',)),
                 ('awards', ('oscar', 'emmy', 'grammy', 'golden globe', 'game awards', 'award', 'win best', 'wins best')),
                 ('box_office', ('box office', 'opening weekend', 'gross', 'domestic opening')),
                 ('audience', ('views', 'netflix', 'viewers', 'ratings', 'streams', 'monthly listeners', 'subscribers', 'top us', 'rotten tomatoes')),
                 ('releases', ('release', 'released', 'announce', 'album before', 'trailer')),
                 ('media_milestones', ('tweets', 'posts', 'followers', 'billboard', 'spotify', '#1', 'no. 1')))


def subcategory(question: str, slug: str) -> str:
    text = f'{question} {slug.replace("-", " ")}'.lower()
    return next((name for name, words in SUBCATEGORIES if any(w in text for w in words)), 'other')


def slugify(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', str(text).lower()).strip('-')


def training_identity() -> tuple[set, set]:
    """Event ids of datasets A and A2, and slug families of the culture training questions."""
    cfg = Config(ROOT)
    events, families = set(), set()
    for name in ('priceset', 'priceset_a2'):
        d = cfg.path('data', 'processed', name)
        events |= {str(x) for x in pl.read_parquet(d / 'events.parquet', columns=['event_id'])['event_id'].to_list()}
        m = pl.read_parquet(d / 'markets.parquet', columns=['category', 'question']).filter(pl.col('category') == 'pop-culture')
        families |= {H.slug_family(slugify(q)) for q in m['question'].to_list()}
    return events, families


def end_admitted(end_ts: float) -> bool:
    return any(a <= utc_date(end_ts) <= b for a, b in CULTURE_ENDS)


def candidates() -> tuple[list, collections.Counter]:
    """Listing rows found by the culture words that may be asked for metadata, grouped by (slug family, end date)."""
    registry, seen_c, seen_t = guards()
    _, families = training_identity()
    groups, why = collections.defaultdict(list), collections.Counter()
    words = set(CULTURE_WORDS)
    for r in cached_listings().values():
        if not r['queries'] & words:
            continue
        if r.get('end_date') is None or not end_admitted(r['end_date'] / 1000):
            why['end_outside_registered_periods'] += 1
            continue
        reason = refusal(r, registry, seen_c, seen_t) or ('family_in_training_pool' if H.slug_family(r['slug']) in families else None)
        if reason:
            why[reason] += 1
            continue
        groups[(H.slug_family(r['slug']), r['end_date'])].append(r)
    return [sorted(groups[g], key=market_order) for g in sorted(groups, key=group_order)], why


def group_order(group: tuple) -> str:
    """Order in which (slug family, end date) groups are asked for metadata (registered)."""
    return hashlib.sha256(f'culture-family:{group[0]}:{group[1]}'.encode()).hexdigest()


def market_order(row: dict) -> str:
    """Order of the markets of a group and of an event, for the registered limit of PER_EVENT."""
    return hashlib.sha256(f"culture:{row['condition_id']}".encode()).hexdigest()


def discover(vike: Vike, max_pages: int = 5, progress=print) -> None:
    floor = day_ms(CULTURE_ENDS[0][0])
    for word in order(CULTURE_WORDS, 'culture-word'):
        try:
            rows = listing(vike, word, max_pages=max_pages, closed=True, until_end_ms=floor)
        except Stop as exc:
            progress(f'stopped at {word}: {exc}')
            return
        progress(f'{word}: {len(rows)} rows, {sum(end_admitted(r["end_date"] / 1000) for r in rows if r.get("end_date"))} in the periods')


def metadata_cache() -> dict:
    out = {}
    for path in sorted((STATE / 'cache').glob('markets__*.json.gz')):
        with gzip.open(path, 'rt') as f:
            d = json.load(f)
        if 'query' not in d['params']:
            cid = d['path'].rsplit('/', 1)[-1]
            out[cid] = d['body'][0] if d['body'] else None
    return out


def fetch_metadata(vike: Vike, budget: int, progress=print) -> dict:
    """Up to PER_EVENT markets per group, groups in hash order, until `budget` requests. A group whose first market is not
    culture is left at one request (an exclusion only, never an admission)."""
    groups, _ = candidates()
    have = metadata_cache()
    spent = 0
    for n, group in enumerate(groups):
        for i, r in enumerate(group[:PER_EVENT]):
            cid = r['condition_id']
            if cid not in have:
                if spent >= budget:
                    return {'spent': spent, 'groups_reached': n, 'groups': len(groups), 'stopped': 'allocation spent'}
                try:
                    got = vike.get(f'meta culture {n}.{i}', f'/v1/polymarket/markets/{cid}')
                except Stop as exc:
                    return {'spent': spent, 'groups_reached': n, 'groups': len(groups), 'stopped': str(exc)}
                have[cid] = got[0] if got else None
                spent += 1
                if spent % 25 == 0:
                    progress(f'{spent} metadata requests, group {n + 1}/{len(groups)}')
            if i == 0 and (have[cid] is None or have[cid].get('category') != 'pop-culture'):
                break
    return {'spent': spent, 'groups_reached': len(groups), 'groups': len(groups), 'stopped': None}


def extend(vike: Vike, groups_to_read: int, progress=print) -> dict:
    """Amendment A1: quotes first for the first market of further groups, then metadata only where a quote can be scored."""
    from . import dataset, models, quotes
    groups, _ = candidates()
    have = metadata_cache()
    quoted = {token for _, token in quotes.covered()}
    firsts = [g[0] for g in groups if g[0]['condition_id'] not in have and str(g[0]['token_ids'][0]) not in quoted][:groups_to_read]
    rows = [{'cid': r['condition_id'], 'token_a': str(r['token_ids'][0]), 't': t, 'event_id': r['condition_id'], 'horizon': h}
            for r in firsts for h, t in decision_instants(r['end_date'] / 1000)]
    if not rows:
        return {'groups': 0}
    frame = pl.DataFrame(rows)
    got = quotes.acquire(frame, vike, 'culture extension', progress)
    if got['stopped']:
        return {'stopped': got['stopped']}
    built, _ = dataset.build(frame)
    wanted = sorted(set(built.filter(models.scored(built))['cid'].to_list()),
                    key=lambda c: next(i for i, r in enumerate(firsts) if r['condition_id'] == c))
    for cid in wanted:
        vike.get('meta culture extension', f'/v1/polymarket/markets/{cid}')
    return {'groups': len(firsts), 'windows': got['fetched'], 'metadata_requests': len(wanted)}


def decision_instants(end_ts: float) -> list:
    out = []
    for horizon, days in HORIZON_DAYS.items():
        t = decision_ts(utc_date(end_ts) - timedelta(days=days))
        if HISTORY_FLOOR <= t < min(end_ts, RESERVED_FROM) and not in_protected(t * 1000):
            out.append((horizon, t))
    return out


def sample() -> tuple[pl.DataFrame, dict]:
    registry, seen_c, seen_t = guards()
    events, _ = training_identity()
    groups, why = candidates()
    have = metadata_cache()
    per_event: dict = collections.Counter()
    rows = []
    for group in groups:
        for r in group[:PER_EVENT]:
            meta = have.get(r['condition_id'])
            if r['condition_id'] not in have:
                why['metadata_not_requested'] += 1
                continue
            if meta is None:
                why['metadata_empty'] += 1
                continue
            if meta.get('category') != 'pop-culture':
                why[f"category:{meta.get('category') or 'unknown'}"] += 1
                continue
            event = meta.get('event_id')
            if event is None:
                why['no_event_id'] += 1
                continue
            if str(event) in events:
                why['event_in_datasets_A_or_A2'] += 1
                continue
            reason = refusal(r, registry, seen_c, seen_t, event_id=event)
            if reason:
                why[reason] += 1
                continue
            if per_event[str(event)] >= PER_EVENT:
                why['over_markets_per_event_cap'] += 1
                continue
            instants = decision_instants(r['end_date'] / 1000)
            if not instants:
                why['no_admissible_decision_instant'] += 1
                continue
            per_event[str(event)] += 1
            for horizon, t in instants:
                rows.append({'cid': r['condition_id'], 'token_a': str(r['token_ids'][0]), 'token_b': str(r['token_ids'][1]),
                             'slug': r['slug'], 'end_ts': r['end_date'] // 1000, 'study': 'culture', 'event_id': f'ev:{event}',
                             'domain': 'pop-culture', 'category': 'pop-culture', 'horizon': horizon, 't': t,
                             'subcategory': subcategory(meta.get('question') or '', r['slug'])})
    if not rows:
        return pl.DataFrame(), {'markets': 0, 'excluded': dict(why)}
    frame = pl.DataFrame(rows, infer_schema_length=None)
    return frame, {'rows': frame.height, 'markets': frame['cid'].n_unique(), 'events': frame['event_id'].n_unique(),
                   'by_horizon': dict(collections.Counter(frame['horizon'])), 'by_subcategory': dict(collections.Counter(frame['subcategory'])),
                   'excluded': dict(why), 'candidate_groups': len(groups)}
