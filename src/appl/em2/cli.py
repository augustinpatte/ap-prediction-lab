"""Stage dispatch for scripts/em2.py. Every stage verifies the registration first."""
from __future__ import annotations

import importlib
import json

import polars as pl

from ..config import Config
from . import registration
from .common import STATE, clean, jdump, registry


def stage_features():
    from . import data as D
    full, counts = D.build(Config())
    jdump(STATE / 'feature_build.json', clean({'exclusions': counts, 'coverage': D.coverage(full)}))
    return counts


def stage_rejections():
    from . import rejections
    return {k: v for k, v in rejections.run().items() if k in ('model_evaluations', 'first_binding_cause')}


def stage_walkforward():
    from . import data as D
    from . import walkforward as W
    cfg = Config()
    pool = D.labelled(cfg, pl.read_parquet(STATE / 'features.parquet'))
    pred, info = W.run(pool, embargo_days=2)
    pred.write_parquet(STATE / 'predictions.parquet')
    sens, sinfo = W.run(pool, embargo_days=7, full=False)
    sens.write_parquet(STATE / 'predictions_embargo7.parquet')
    jdump(STATE / 'walkforward_info.json', clean({'primary': info, 'embargo7': sinfo, 'labelled_rows': pool.height,
                                                  'labelled_non_sport_rows': pool.filter(~pl.col('is_sport')).height}))
    registry({'stage': 'walkforward', 'rows': pred.height, 'blocks': len(info['blocks']), 'registration_sha256': registration.record()['body_sha256']})
    return {'rows': pred.height, 'events': pred['event_id'].n_unique(), 'blocks': len(info['blocks']), 'flow': info.get('flow')}


STAGES = {'features': stage_features, 'rejections': stage_rejections, 'walkforward': stage_walkforward}


LATE = {'evaluate': ('evaluate', 'run'), 'l2': ('economics', 'run'), 'freeze': ('replay', 'freeze'), 'replay': ('replay', 'replay'),
        'settle': ('replay', 'settle'), 'probes': ('probes', 'run'), 'reports': ('report', 'run'), 'dashboard': ('dashboard', 'run')}


def _late(name):
    module, fn = LATE[name]
    return getattr(importlib.import_module(f'appl.em2.{module}'), fn)


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    for name in argv:
        registration.verify()
        fn = STAGES.get(name) or _late(name)
        print(f'== {name}')
        print(json.dumps(clean(fn()), indent=1, default=str))
