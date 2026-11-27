"""Official public Polymarket APIs (read-only, unauthenticated).

STATUS: written against the documentation read on 2026-11-26 (Gamma OpenAPI, Data API v2).
NEVER executed against the live service: the build environment's network policy blocks it.
Treated as assumptions until a live smoke test passes:
  * the wrapper key of /markets/keyset responses ("markets" or "data")
  * the date-window parameter names end_date_min / end_date_max
Market selection is a hash sample of every closed market in a date window. It never filters on
outcome, final volume or later performance.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

from ..config import Config
from .http import ReadOnlyClient
from .storage import Checkpoint, check_budget

GAMMA = "https://gamma-api.polymarket.com"
DATA = "https://data-api.polymarket.com"


def list_closed_markets(client: ReadOnlyClient, end_min: str, end_max: str, max_pages: int = 2000) -> list[dict]:
    markets, cursor = [], None
    for _ in range(max_pages):
        params = {"closed": "true", "limit": 100, "include_tag": "true",
                  "end_date_min": end_min, "end_date_max": end_max}
        if cursor:
            params["after_cursor"] = cursor
        page = client.get_json(f"{GAMMA}/markets/keyset", params)
        items = page.get("markets", page.get("data"))
        if items is None:
            raise ValueError(f"unexpected Gamma response keys: {sorted(page)}. The schema has changed.")
        markets.extend(items)
        cursor = page.get("next_cursor")
        if not cursor:
            return markets
    raise RuntimeError("listing exceeded max_pages: narrow the date window (a partial list would bias the sample)")


def hash_sample(markets: list[dict], n: int, seed: int) -> list[dict]:
    unique = {m["conditionId"]: m for m in markets if m.get("conditionId")}
    ranked = sorted(unique, key=lambda c: hashlib.sha256(f"{seed}:{c}".encode()).hexdigest())
    return [unique[c] for c in ranked[:n]]


def fetch_trades(client: ReadOnlyClient, condition_id: str, max_trades: int) -> tuple[list[dict], bool]:
    """Return (trades, truncated). taker_only=true so each fill appears once, on the taker side."""
    rows, cursor, seen_cursors = [], None, set()
    while True:
        params = {"condition": condition_id, "limit": 1000, "taker_only": "true"}
        if cursor:
            params["cursor"] = cursor
        page = client.get_json(f"{DATA}/v2/trades", params)
        rows.extend(page["data"])
        cursor = (page.get("pagination") or {}).get("next_cursor")
        if not cursor:
            return rows, False
        if cursor in seen_cursors:
            raise RuntimeError("pagination cursor repeated")
        seen_cursors.add(cursor)
        if len(rows) >= max_trades:
            return rows, True


def ingest(cfg: Config, profile: str, client: ReadOnlyClient | None = None, progress=print) -> Path:
    spec = cfg.sources["polymarket_public"]
    sel = spec[profile]
    name = "polymarket" if profile == "research" else "polymarket_smoke"
    raw = cfg.path("data", "raw", name)
    (raw / "trades").mkdir(parents=True, exist_ok=True)
    client = client or ReadOnlyClient(spec["requests_per_second"],
                                      max_download_bytes=int(cfg.budgets.max_download_gb * 1e9))
    sample_file = raw / "markets.json"
    if sample_file.exists():
        sample = json.loads(sample_file.read_text())
    else:
        listed = list_closed_markets(client, sel["end_date_min"], sel["end_date_max"])
        sample = hash_sample(listed, sel["max_markets"], cfg.seed)
        sample_file.write_text(json.dumps(sample))
        progress(f"  listed {len(listed)} closed markets, sampled {len(sample)}")
    ck = Checkpoint(raw / "checkpoint.json")
    for i, m in enumerate(sample):
        cid = m["conditionId"]
        if ck.done(cid):
            continue
        if not cid.replace("0x", "").isalnum():
            raise ValueError("unexpected condition id format")
        check_budget(cfg.path("data"), cfg.budgets.max_storage_gb, extra_bytes=20_000_000)
        trades, truncated = fetch_trades(client, cid, sel["max_trades_per_market"])
        keep = ("proxy_wallet", "side", "token_id", "condition_id", "size", "price", "timestamp",
                "outcome", "outcome_index", "transaction_hash")  # profile names/bios are NOT stored
        with gzip.open(raw / "trades" / f"{cid}.jsonl.gz", "wt") as f:
            for t in trades:
                f.write(json.dumps({k: t.get(k) for k in keep}) + "\n")
        ck.mark(cid, {"rows": len(trades), "truncated": truncated})
        if i % 100 == 0:
            progress(f"  {i + 1}/{len(sample)} markets")
    return raw
