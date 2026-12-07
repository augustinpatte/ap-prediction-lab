"""Scheduled-snapshot selector: which markets enter the prospective universe, and when each decision instant falls.

Outcome-blind. Reads identifiers, tags, scheduled end dates and rule text recorded AT THE TIME OF OBSERVATION. It never uses a
resolution timestamp, an outcome, a price or the end date as it turned out to be. Every exclusion is counted by reason.

Admission (all must hold, checked in this order so the first failing reason is the one counted):
  1. market and event pass the existing conservative Gamma checks (appl.em1_paper.public.normalize_market);
  2. category: the event's tags map to a category of the registered universe (config/prospective.yaml). An excluded tag
     (sports, esports, crypto) wins over everything. No mapped tag = out of universe;
  3. settlement is supportable: the ordered token ids equal the CTF position ids of the condition (ordinary USDC.e or the
     neg-risk wrapped collateral). Otherwise no payout can be verified on chain, so no decision is taken;
  4. not previously studied (experiments 1 and 2): the same identifiers cannot give fresh evidence;
  5. protected-holdout identity guard (appl.multi_strategy.holdout_identity): event, condition, token, related series, scheduled
     end inside the sealed window widened by the owner-set margin, and every decision instant inside the window;
  6. at least one decision instant lies in the future by `min_lead_seconds`.
Objectivity (preference, not exclusion): 'objective' = non-empty resolution source and rule text; 'standard' = rule text only;
'thin' = neither. It sets the stratum reported and the polling order inside a tier; it never changes a decision.
"""
from __future__ import annotations

import hashlib
import json
import re

from appl.em1_paper.engine import HORIZONS, RATES
from appl.em1_paper.public import normalize_market
from appl.multi_strategy import holdout_identity as H
from appl.multi_strategy.negrisk import structure_of

OBJECTIVITY = ('objective', 'standard', 'thin')


def _slugs(event: dict) -> list[str]:
    return [str(t.get('slug')).lower() for t in (event.get('tags') or []) if isinstance(t, dict) and t.get('slug')]


def classify_category(event: dict, settings: dict) -> tuple[str | None, str | None]:
    """(category, None) or (None, reason). Pure and deterministic."""
    u = settings['universe']
    slugs = set(_slugs(event))
    if not slugs:
        return None, 'no_event_tags'
    if slugs & set(u['excluded_tags']):
        return None, 'excluded_category'
    best = None
    for category, tags in u['tag_map'].items():          # dict order is the registered order
        if slugs & set(tags):
            tier = settings['_category_tier'][category]
            if best is None or tier < best[0]:
                best = (tier, category)
    return (best[1], None) if best else (None, 'out_of_universe')


def rule_fingerprint(raw: dict) -> dict:
    text = str(raw.get('description') or '').strip()
    source = str(raw.get('resolutionSource') or '').strip()
    digest = hashlib.sha256(json.dumps({'description': text, 'resolution_source': source}, sort_keys=True).encode()).hexdigest()
    if text and source:
        label = 'objective'
    elif text:
        label = 'standard'
    else:
        label = 'thin'
    return {'rule_sha256': digest, 'objectivity': label, 'description': text, 'resolution_source': source}


def schedule(end: float, observed: float, min_lead: float = 0.) -> list[tuple[str, float]]:
    """Decision instants known from the scheduled end AS OBSERVED. Identical arithmetic to Engine._admit_locked."""
    return [(h, float(end) - s) for h, s in HORIZONS.items() if float(end) - s > observed + min_lead]


def select_market(raw: dict, event: dict, settings: dict, *, observed: float, registry: H.ProtectedRegistry | None,
                  consumed: dict | None) -> tuple[dict | None, str | None]:
    """Return (record, None) for an admitted market or (None, reason). `record['market']` is the dict the engine admits."""
    category, why = classify_category(event, settings)
    if why:
        return None, why
    market, why = normalize_market(raw, event, category)
    if why:
        return None, 'normalize:' + why
    if category not in RATES:
        return None, 'category_without_fee_rate'
    if structure_of(market['id'], market['tokens']) is None:
        return None, 'settlement_unsupported_token_mapping'
    consumed = consumed or {}
    slug = str(raw.get('slug') or '')
    if (market['id'] in set(consumed.get('conditions', ())) or set(market['tokens']) & set(consumed.get('tokens', ()))
            or market['event_id'] in set(consumed.get('events', ())) or (slug and H.slug_family(slug) in set(consumed.get('families', ())))):
        return None, 'previously_studied'
    instants = schedule(market['end'], observed, settings['observation']['min_lead_seconds'])
    if not instants:
        return None, 'no_future_decision_instant'
    if registry is not None:
        ok, reasons = H.classify(registry, condition_id=market['id'], token_ids=market['tokens'], event_id=market['event_id'], slug=slug or None,
                                 scheduled_end=market['end'], observation_dates=[due for _, due in instants])
        if not ok:
            return None, 'holdout:' + reasons[0]
    fp = rule_fingerprint(raw)
    market = {**market, 'slug': slug, 'tier': settings['_category_tier'][category], 'objectivity': fp['objectivity'], 'rule_sha256': fp['rule_sha256'],
              'event_identity': 'gamma_event_id', 'tags': sorted(_slugs(event))}
    for volatile in ('metadata_version', 'restriction_flags', 'accepting'):
        market.pop(volatile, None)       # versions are tracked by the store, not by the engine's identity record
    return {'market': market, 'rule': fp, 'instants': instants}, None


def select_universe(events: list[dict], settings: dict, *, observed: float, registry=None, consumed=None, rejected: dict | None = None):
    """Select from Gamma-shaped events (each with embedded `markets`). Returns (records, exclusion counts); `rejected`, if given, is
    filled with {condition_id: reason} so a market admitted earlier can be disabled."""
    records, counts, seen = [], {}, set()
    for event in events:
        for raw in event.get('markets') or []:
            cid = str(raw.get('conditionId') or '').lower()
            if cid in seen:
                counts['duplicate'] = counts.get('duplicate', 0) + 1
                continue
            rec, why = select_market(raw, event, settings, observed=observed, registry=registry, consumed=consumed)
            if why:
                if rejected is not None and cid:
                    rejected[cid] = why
                key = re.sub(r'[0-9]+', '#', why)
                counts[key] = counts.get(key, 0) + 1
                continue
            seen.add(cid)
            records.append(rec)
    records.sort(key=lambda r: (r['market']['tier'], OBJECTIVITY.index(r['market']['objectivity']), r['market']['end'], r['market']['id']))
    return records, counts
