"""Acquisition of the decision windows: one contiguous /events fetch per instant, t-600 s to t+660 s, first tokens only."""
from __future__ import annotations

import hashlib
import json

import polars as pl

from . import STATE
from .client import Stop, Vike

BEFORE_S, AFTER_S, CHUNK = 600, 660, 100
MAX_PAGES = 20      # per chunk (1,000,000 rows). Pages are cached one by one, so an interrupted window resumes where it stopped.
INDEX = STATE / 'windows.jsonl'


def plan(rows: pl.DataFrame) -> list[dict]:
    """Deterministic request plan: per instant, distinct first tokens in sha256 order, chunks of 100; instants in sha256 order, so a
    quota stop cannot favour a period."""
    out = []
    for t in sorted(rows['t'].unique().to_list(), key=lambda t: hashlib.sha256(f'window:{t}'.encode()).hexdigest()):
        tokens = sorted(set(rows.filter(pl.col('t') == t)['token_a'].to_list()), key=lambda x: hashlib.sha256(x.encode()).hexdigest())
        for i in range(0, len(tokens), CHUNK):
            out.append({'t': t, 'tokens': tokens[i:i + CHUNK]})
    return out


def done() -> list[dict]:
    """The completed-window index. A torn last line (interrupted write) is ignored: that window is simply fetched again."""
    out = []
    for line in INDEX.read_text().splitlines() if INDEX.exists() else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def covered() -> set:
    return {(w['t'], tok) for w in done() if w['complete'] for tok in w['tokens']}


def acquire(rows: pl.DataFrame, vike: Vike, label: str, progress=print) -> dict:
    have = covered()
    missing = rows.filter(~pl.struct(['t', 'token_a']).map_elements(lambda r: (r['t'], r['token_a']) in have, return_dtype=pl.Boolean))
    todo = plan(missing) if missing.height else []
    fetched = 0
    for n, w in enumerate(todo):
        t = w['t']
        try:
            events, complete = vike.events(f'{label} window {t} #{n}', w['tokens'], (t - BEFORE_S) * 1000, (t + AFTER_S) * 1000,
                                           max_pages=MAX_PAGES)
        except Stop as exc:
            return {'planned': len(todo), 'fetched': fetched, 'stopped': str(exc)}
        STATE.mkdir(parents=True, exist_ok=True)
        torn = INDEX.exists() and INDEX.stat().st_size and not INDEX.read_bytes().endswith(b'\n')
        with INDEX.open('a') as f:
            f.write('\n' if torn else '')
            f.write(json.dumps({'t': t, 'tokens': w['tokens'], 'complete': complete, 'rows': len(events)}) + '\n')
        fetched += 1
        if fetched % 5 == 0:
            progress(f'{fetched}/{len(todo)} windows, {vike.used()[0]} requests, {vike.used()[1] / 1e6:.0f} MB')
    return {'planned': len(todo), 'fetched': fetched, 'stopped': None}
