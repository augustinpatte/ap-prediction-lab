"""Group correlated markets into event clusters, the unit of statistical inference."""
from __future__ import annotations

import re
from datetime import datetime, timezone

_SUFFIX = re.compile(
    r"\s+-\s+(Player Props|More Markets|Total Corners|Exact Score|Halftime Result|First Team to Score|"
    r"Second Half Result|First Half Result|Corners|Props)\s*$", re.I)


def match_name(event_label: str) -> str:
    """Strip market-family suffixes so every market on one match shares a cluster."""
    s = event_label
    while True:
        t = _SUFFIX.sub("", s)
        if t == s:
            break
        s = t
    if re.search(r"\svs\.?\s", s):
        s = re.split(r"\s\(|\s-\s", s, maxsplit=1)[0]
    return s.strip()


def cluster_id(chapter: str, category: str, event_label: str, open_ms: int) -> str:
    if category == "crypto":
        # All BTC windows opening in the same UTC hour share one price path.
        h = datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H")
        return f"crypto:{h}"
    return f"{category}:{match_name(event_label)}"
