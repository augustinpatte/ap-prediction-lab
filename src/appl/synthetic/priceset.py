"""Synthetic dataset A written in the raw format, for end-to-end tests with known truth.

Each market has one price p72 held (with small noise) over its whole life, so every horizon sees the same price. The outcome is Bernoulli(p72 + bias(p72)).
With bias = 0 the market is perfectly calibrated: the analysis must find nothing."""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone

import numpy as np

from ..ingestion.priceset import rank


def _ts(day: str, hour=12) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").timestamp())


def generate(cfg, n_events: int = 900, seed: int = 0, bias=lambda p: 0.0, per_event: int = 3) -> None:
    rng = np.random.default_rng(seed)
    raw = cfg.path("data", "raw", "priceset")
    (raw / "series").mkdir(parents=True, exist_ok=True)
    cats = ["sports", "crypto", "politics", "weather"]
    days = [f"2026-{m:02d}-{d:02d}" for m in range(2, 10) for d in (3, 10, 17, 24)]
    splits = cfg.prereg_v2["splits_A"]
    ev_lines = []
    for e in range(n_events):
        day = days[e % len(days)]
        E = _ts(day)
        split = next(s for s in ("development", "validation") if splits[s][0] <= day <= splits[s][1])
        mks = []
        for k in range(per_event):
            cid = f"0x{e:05d}{k:02d}"
            p72 = float(rng.uniform(0.03, 0.97))
            y = float(rng.random() < np.clip(p72 + bias(p72), 0, 1))
            start = E - 40 * 86400
            def grid(t0, t1, step):
                t = np.arange(t0, t1, step)
                noise = rng.normal(0, 0.004, t.size)
                p = p72 + noise      # uninformative path: calibrated at every horizon when bias = 0
                p = np.clip(p, 0.001, 0.999)
                return [[int(a), float(b)] for a, b in zip(t, np.round(p, 4))]
            doc = {"cid": cid, "E": E, "daily": {"pts": grid(start, E - 3600, 86400)},
                   "hourly": {"pts": grid(E - 14 * 86400, E - 600, 3600)},
                   "five": {"pts": grid(E - 2 * 86400, E - 600, 300)}}
            with gzip.open(raw / "series" / f"{cid}.json.gz", "wt") as f:
                f.write(json.dumps(doc))
            mks.append({"conditionId": cid, "question": f"Will thing {e} happen by {['March', 'April', 'May'][k % 3]} 10, 2026?", "outcomes": '["Yes", "No"]',
                        "outcomePrices": '["1", "0"]' if y == 1 else '["0", "1"]', "clobTokenIds": '["a", "b"]',
                        "closed": True, "closedTime": datetime.fromtimestamp(E + 3600, timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00"),
                        "startDate": datetime.fromtimestamp(start, timezone.utc).isoformat(),
                        "endDate": datetime.fromtimestamp(E, timezone.utc).isoformat(),
                        "calib": True, "yes_no_labels": True, "token_yes": "a"})
        ev_lines.append(json.dumps({"id": str(e), "category": cats[e % 4], "split": split, "partial": False,
                                    "n_markets_listed": per_event, "negRisk": True, "listing_tag": cats[e % 4],
                                    "title": f"E{e}", "endDate": datetime.fromtimestamp(E, timezone.utc).isoformat(),
                                    "markets": mks}))
    (raw / "events.jsonl").write_text("\n".join(ev_lines) + "\n")
