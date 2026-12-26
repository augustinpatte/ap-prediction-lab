"""Selective reads of a remote Parquet file: footer, then only the column chunks of the row groups that can hold a wanted token.

Fetched byte ranges are kept as separate chunk files. Reading a byte that was never fetched raises; nothing is ever zero-filled,
so an incomplete download cannot pass for data. Once fetched, every later step runs offline from the chunk files.
"""
from __future__ import annotations

import bisect
import io
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

TAIL = 65_536          # pyarrow reads up to this much from the end when it opens a file
MERGE_GAP = 65_536     # neighbouring ranges closer than this are fetched in one request


class Unfetched(RuntimeError):
    pass


class ChunkStore:
    def __init__(self, folder: Path, size: int):
        self.folder, self.size = Path(folder), int(size)
        self.folder.mkdir(parents=True, exist_ok=True)

    def chunks(self) -> list[tuple[int, int, Path]]:
        out = []
        for p in self.folder.glob('*.bin'):
            a, b = p.stem.split('-')
            out.append((int(a), int(b), p))
        return sorted(out)

    def missing(self, ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """Parts of the half-open `ranges` that no chunk holds."""
        out = []
        have = self.chunks()
        for a, b in ranges:
            at = a
            for c, d, _ in have:
                if d <= at or c >= b:
                    continue
                if c > at:
                    out.append((at, c))
                at = max(at, d)
            if at < b:
                out.append((at, b))
        return out

    def path_for(self, a: int, b: int) -> Path:
        return self.folder / f'{a}-{b}.bin'

    def read(self, at: int, n: int) -> bytes:
        end = min(self.size, at + n)
        out = bytearray()
        for c, d, path in self.chunks():
            here = at + len(out)
            if here >= end:
                break
            if c <= here < d:
                with path.open('rb') as handle:
                    handle.seek(here - c)
                    out += handle.read(min(d, end) - here)
        if at + len(out) < end:
            raise Unfetched(f'bytes {at + len(out)}..{end} of {self.folder.name} were never fetched')
        return bytes(out)


class RangeFile(io.RawIOBase):
    def __init__(self, store: ChunkStore):
        self.store, self.at = store, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, pos, whence=0):
        self.at = pos if whence == 0 else (self.at + pos if whence == 1 else self.store.size + pos)
        return self.at

    def tell(self):
        return self.at

    def read(self, n=-1):
        n = self.store.size - self.at if n is None or n < 0 else min(n, self.store.size - self.at)
        data = self.store.read(self.at, max(0, n))
        self.at += len(data)
        return data


def parquet(store: ChunkStore) -> pq.ParquetFile:
    return pq.ParquetFile(pa.PythonFile(RangeFile(store), mode='r'))


def footer_ranges(store: ChunkStore, fetch) -> None:
    """Fetch the end of the file: the last TAIL bytes, then more if the footer is longer. `fetch(a, b)` fills the store."""
    start = max(0, store.size - TAIL)
    for a, b in store.missing([(start, store.size)]):
        fetch(a, b)
    last = store.read(store.size - 8, 8)
    if last[4:] != b'PAR1':
        raise ValueError('the file does not end as a Parquet file: its size differs from the manifest or it is not Parquet')
    need = store.size - 8 - int.from_bytes(last[:4], 'little')
    for a, b in store.missing([(need, store.size)]):
        fetch(a, b)


def groups_for(metadata, token: str, column: str = 'token_id') -> list[int]:
    """Row groups whose statistics allow `token`. A group without statistics is always included."""
    i = metadata.schema.names.index(column)
    out = []
    for g in range(metadata.num_row_groups):
        s = metadata.row_group(g).column(i).statistics
        if s is None or not s.has_min_max or _text(s.min) <= token <= _text(s.max):
            out.append(g)
    return out


def _text(v) -> str:
    return v.decode() if isinstance(v, bytes) else str(v)


def column_ranges(metadata, group: int, columns: list[str]) -> list[tuple[int, int]]:
    out = []
    g = metadata.row_group(group)
    for i in range(g.num_columns):
        c = g.column(i)
        if c.path_in_schema not in columns:
            continue
        start = c.data_page_offset
        if c.dictionary_page_offset is not None and 0 < c.dictionary_page_offset < start:
            start = c.dictionary_page_offset
        out.append((start, start + c.total_compressed_size))
    return out


def merge(ranges: list[tuple[int, int]], gap: int = MERGE_GAP) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in sorted(ranges):
        if out and a - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def select(metadata, markets: list[dict], order: list[int], columns: list[str], budget: int) -> dict:
    """Markets (in the registered hash `order`) are added while the column chunks of all their row groups stay within `budget`.
    A market is taken with both tokens or not at all."""
    size = [sum(b - a for a, b in column_ranges(metadata, g, columns)) for g in range(metadata.num_row_groups)]
    mins, maxs = _bounds(metadata)
    groups: set = set()
    taken, total = [], 0
    for i in order:
        need = set()
        for token in markets[i]['tokens']:
            need |= set(_lookup(mins, maxs, token))
        extra = sum(size[g] for g in need - groups)
        if total + extra > budget:
            continue
        groups |= need
        total += extra
        taken.append(i)
    return {'taken': taken, 'groups': sorted(groups), 'bytes': total}


def _bounds(metadata, column: str = 'token_id'):
    i = metadata.schema.names.index(column)
    mins, maxs = [], []
    for g in range(metadata.num_row_groups):
        s = metadata.row_group(g).column(i).statistics
        mins.append(_text(s.min) if s is not None and s.has_min_max else None)
        maxs.append(_text(s.max) if s is not None and s.has_min_max else None)
    return mins, maxs


def _lookup(mins, maxs, token: str) -> list[int]:
    if any(m is None for m in mins) or any(a > b for a, b in zip(maxs, mins[1:])):          # not sorted: test every group
        return [g for g in range(len(mins)) if mins[g] is None or mins[g] <= token <= maxs[g]]
    first = bisect.bisect_left(maxs, token)
    out = []
    while first < len(mins) and mins[first] <= token:
        out.append(first)
        first += 1
    return out


def save_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True) + '\n')
    tmp.replace(path)
