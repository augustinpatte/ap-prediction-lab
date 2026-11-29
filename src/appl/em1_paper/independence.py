"""Outcome-blind overlap screening for prospective observations.

Only explicitly supplied identity manifests are read. This module never opens
outcome files and unknown dimensions never count as confirmed independence.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import hashlib
import json
import re


@dataclass(frozen=True)
class OverlapManifest:
    conditions: frozenset[str]
    events: frozenset[str]
    tokens: frozenset[str]
    related_groups: frozenset[str]
    complete_dimensions: frozenset[str]
    sources: tuple[tuple[str, str], ...]
    decision_cutoff: float | None = None


def from_market_metadata(paths, *, decision_cutoff=None):
    """Read only condition and event columns, never result or outcome columns.

    The existing parquet metadata has no token or related-event identifiers, so
    this source alone cannot establish full independence.
    """
    import polars as pl
    conditions, events, sources = set(), set(), []
    for name in paths:
        path=Path(name)
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        rows=pl.scan_parquet(path).select('cid','event_id').collect()
        conditions.update(str(x).lower() for x in rows['cid'].drop_nulls())
        events.update(str(x) for x in rows['event_id'].drop_nulls())
        sources.append((str(path),digest))
    return OverlapManifest(frozenset(conditions),frozenset(events),frozenset(),frozenset(),
                           frozenset(),tuple(sources),decision_cutoff)


def from_token_manifests(paths):
    """Read prior diagnostic identities only; their decision period is unknown."""
    conditions,tokens,sources=set(),set(),[]
    for name in paths:
        path=Path(name)
        raw=path.read_bytes()
        rows=json.loads(raw)
        if not isinstance(rows,list):
            raise ValueError('invalid prior token manifest')
        for row in rows:
            if not isinstance(row,dict):
                raise ValueError('invalid prior identity row')
            condition=row.get('condition_id')
            values=[row.get('token'),row.get('token_other')]
            if not isinstance(condition,str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',condition):
                raise ValueError('invalid prior condition identifier')
            if any(not str(value).isdecimal() or not 0<int(value)<2**256 for value in values):
                raise ValueError('invalid prior token identifier')
            conditions.add(condition.lower())
            tokens.update(str(int(value)) for value in values)
        sources.append((str(path),hashlib.sha256(raw).hexdigest()))
    return OverlapManifest(frozenset(conditions),frozenset(),frozenset(tokens),frozenset(),
                           frozenset(),tuple(sources),None)


def screen(market, decision_ts, manifests):
    """Return independent, overlap, or unknown with explicit dimension reasons."""
    if not manifests:
        return {'status':'UNKNOWN_INDEPENDENCE','reasons':['no prior manifests']}
    def canonical_token(value):
        value=str(value)
        return str(int(value)) if value.isdecimal() else value
    dims = {'conditions':{str(market['id']).lower()} if market.get('id') else set(),
            'events':{str(market['event_id'])} if market.get('event_id') else set(),
            'tokens':{canonical_token(value) for value in market.get('tokens') or []},
            'related_groups':{str(market['related_event'])} if market.get('related_event') else set()}
    overlap, unknown = [], []
    for manifest in manifests:
        for dim, values in dims.items():
            if not values:
                unknown.append(dim+': candidate missing')
            elif values & getattr(manifest,dim):
                overlap.append(dim)
            elif dim not in manifest.complete_dimensions:
                unknown.append(dim+': prior coverage incomplete')
        if manifest.decision_cutoff is None:
            unknown.append('historical decision period unknown')
        elif decision_ts <= manifest.decision_cutoff:
            overlap.append('decision period')
    if overlap:
        return {'status':'OVERLAP','reasons':sorted(set(overlap)), 'unknown':sorted(set(unknown))}
    if unknown:
        return {'status':'UNKNOWN_INDEPENDENCE','reasons':sorted(set(unknown))}
    return {'status':'CONFIRMED_INDEPENDENT','reasons':[]}
