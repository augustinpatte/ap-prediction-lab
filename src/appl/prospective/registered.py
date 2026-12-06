"""Load the FROZEN strategies exactly as registered. Nothing is refitted, re-tuned or re-parameterised.

Refuses unless the original multi-strategy registration verifies (frozen, hash matching, frozen parameter file byte-identical, every
rule-based strategy rebuilding to its registered configuration hash) and the EM1 manifest passes the audited-model check.
Priority strategies (EM1, CAL60-30D) come first; the others are kept as secondary comparisons.
"""
from __future__ import annotations

import json
from pathlib import Path

from appl.em1_paper.readiness import FROZEN_MANIFEST_SHA256, verify_frozen_model
from appl.entry_models.em1 import Bundle
from appl.multi_strategy import registration, runner


def load(root, settings) -> dict:
    root = Path(root)
    registration.verify(root)
    check = verify_frozen_model(root)
    if not check['passed']:
        raise SystemExit('the frozen EM1 model no longer matches its audited manifest: ' + ', '.join(check['errors']))
    frozen = json.loads((root / registration.FROZEN_FILE).read_text())
    bundle = Bundle.from_state(json.loads((root / 'experiments/manifests/frozen_v3_candidates.json').read_text())['body']['entry_model'])
    built = runner.build_strategies(frozen, bundle)
    if built['EM1'].config['manifest_sha256'] != FROZEN_MANIFEST_SHA256:
        raise SystemExit('EM1 is not bound to the audited manifest hash')
    priority, secondary = settings['strategies']['priority'], settings['strategies']['secondary']
    wanted = [s for s in priority + secondary if s in built]
    missing = [s for s in priority if s not in built]
    if missing:
        raise SystemExit(f'priority strategy not instantiable from the frozen file: {missing}')
    return {sid: built[sid] for sid in wanted}
