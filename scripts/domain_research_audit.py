"""Step 1 of the domain-specific research gate: category attribution of the existing experiment 2 results.

Reads local frozen journals only (no network). Writes aggregate JSON into reports/domain_specific_research/.
Run: .venv/bin/python scripts/domain_research_audit.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.domain_research import audit_existing as ae  # noqa: E402

OUT = ROOT / 'reports' / 'domain_specific_research'


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    res = ae.build_existing_results(ROOT)
    (OUT / 'existing_results_by_category.json').write_text(ae.dumps(res))
    (OUT / 'existing_losses_attribution.json').write_text(ae.dumps(ae.build_loss_attribution(res)))
    print('wrote', OUT / 'existing_results_by_category.json')


if __name__ == '__main__':
    main()
