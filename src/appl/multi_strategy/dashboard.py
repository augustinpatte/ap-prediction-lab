"""Self-contained local dashboard: one HTML file, data embedded, no network request, no external asset, no server.

Open it with `open reports/multi_strategy_economic/dashboard.html`; refresh it with
`.venv/bin/python scripts/multi_strategy_pilot.py dashboard` (reads local files only, never the provider or the chain).
A fixture dashboard (`data_kind='SYNTHETIC-FIXTURE'`) is refused if it would be written inside the results directory.
"""
from __future__ import annotations

import json
from pathlib import Path

from appl.multi_strategy import dashboard_data

TEMPLATE = Path(__file__).with_name('dashboard_template.html')


def render(data: dict) -> str:
    blob = json.dumps(data, sort_keys=True, default=str, allow_nan=False)
    blob = blob.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    return TEMPLATE.read_text().replace('__DATA__', blob)


def write(root, path=None, *, data=None) -> Path:
    root = Path(root)
    data = data or dashboard_data.build(root)
    target = Path(path) if path else root / dashboard_data.OUT_NAME / 'dashboard.html'
    results = (root / dashboard_data.OUT_NAME).resolve()
    if data['meta']['data_kind'] != 'RECORDED' and results in (target.resolve().parent, *target.resolve().parents):
        raise SystemExit('a synthetic fixture dashboard must never be written into the results directory')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render(data))
    return target
