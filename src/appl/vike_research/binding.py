"""What VIKE-REPLAY-1 is bound to (amendment REPLAY-1-A13): registration, amendments, frozen models, weather rules, identity
records and the fixed policy constants. config/vike_replay_binding.json pins their hashes. Any difference stops the replay and
the preflight before a request. A deliberate change needs a dated amendment and a newly written binding; journals made under an
earlier binding are accepted only when that binding is listed under `superseded`.
"""
from __future__ import annotations

import hashlib
import inspect
import json

from . import ROOT

MANIFEST = ROOT / 'config/vike_replay_binding.json'
BOUND_FILES = (
    'reports/vike_expanded_research/replay_registration.yaml',
    'reports/vike_expanded_research/sampling_registration.yaml',
    'reports/vike_expanded_research/culture_research_registration.yaml',
    'reports/vike_replay_readiness/registration_amendments.yaml',
    'config/weather_series_rules.json',
    'config/amendment_holdout_identity_1.yaml',
    'experiments/manifests/frozen_v3_candidates.json',        # EM1
    'experiments/manifests/em2_frozen.json',                  # EM2-MF-0
    'experiments/manifests/vike_culture_frozen.json',         # C1
    'src/appl/vike_research/weather.py',                      # W1 has no coefficient file: its definition is this code
    'src/appl/vike_research/culture_model.py',
    'src/appl/vike_research/economics.py',                    # acquisition rule
    'src/appl/vike_research/books.py',                        # quote and execution rules
)
BOUND_DATA = ('data/protected/identity_registry.json', 'data/prospective/snap1/consumed_ids.json')   # local, not in git


class Incompatible(RuntimeError):
    pass


def policy() -> dict:
    from ..em1_paper.engine import RATES
    from . import culture, discovery, evaluation, models, preflight, quotes, replay, replay_eval
    allocation = ''.join(inspect.getsource(f) for f in (replay.open_positions, replay.allocate, replay.decide))
    return {'fee_rates': {k: RATES[k] for k in ('weather', 'pop-culture')}, 'max_spread': models.MAX_SPREAD,
            'spread1_max': replay.SPREAD1_MAX, 'accounts': {s: list(m) for s, m in replay.STUDY_MODELS.items()}, 'arms': list(replay.ARMS),
            'allocation_rule_sha256': hashlib.sha256(allocation.encode()).hexdigest(),
            'first_day': str(replay.FIRST_DAY), 'instants': replay.CAMPAIGN_INSTANTS, 'window_s': [quotes.BEFORE_S, quotes.AFTER_S],
            'markets_per_event': culture.PER_EVENT, 'horizons': culture.HORIZON_DAYS, 'culture_words': list(discovery.CULTURE_WORDS),
            'metadata_per_run': replay.METADATA_PER_RUN,
            'r_w': [replay_eval.R_W_POSITIONS, replay_eval.R_W_DATES], 'r_c_events': replay_eval.R_C_EVENTS,
            'grace_s': replay_eval.GRACE, 'deadline_days': [replay_eval.DEADLINE_DAYS, replay_eval.HARD_DEADLINE_DAYS],
            'band': list(replay_eval.BAND), 'bootstrap': [evaluation.B, evaluation.SEED],
            'preflight': [[str(d) for d in preflight.DATES], preflight.MIN_PAIRED_SHARE]}


def current() -> dict:
    """{files: path -> sha256 or None, policy}: what is on disk and in the code now."""
    files = {}
    for name in BOUND_FILES + BOUND_DATA:
        path = ROOT / name
        files[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
    return {'files': files, 'policy': json.loads(json.dumps(policy()))}


def fingerprint(state: dict | None = None) -> str:
    return hashlib.sha256(json.dumps(state or current(), sort_keys=True).encode()).hexdigest()


def check() -> str:
    """The fingerprint of the bound state, or Incompatible naming everything that differs from the committed binding."""
    if not MANIFEST.exists():
        raise Incompatible('config/vike_replay_binding.json is missing')
    pinned, now = json.loads(MANIFEST.read_text()), current()
    changed = [name for name, sha in now['files'].items() if sha is None or pinned['files'].get(name) != sha]
    changed += sorted(set(pinned['files']) - set(now['files']))
    changed += [f'policy:{k}' for k in sorted(set(now['policy']) | set(pinned['policy'])) if now['policy'].get(k) != pinned['policy'].get(k)]
    if changed:
        raise Incompatible('differs from the frozen binding: ' + ', '.join(changed))
    return fingerprint(now)


def check_journals(records: list) -> None:
    """Every earlier instant must have been processed under this binding or one declared superseded."""
    accepted = {fingerprint()} | {s['fingerprint'] for s in json.loads(MANIFEST.read_text()).get('superseded', [])}
    foreign = [r.get('date') for r in records if r.get('binding') is not None and r['binding'] not in accepted]
    if foreign:
        raise Incompatible(f'journals of {foreign[:5]} were made under a binding that is not declared superseded')


def write(date: str, superseded: list | None = None) -> dict:
    """Write the manifest from what is on disk. Used only together with a dated amendment, never by the daily command."""
    out = {'registration': 'VIKE-REPLAY-1', 'bound_utc': date, 'superseded': superseded or []} | current()
    missing = [n for n, sha in out['files'].items() if sha is None]
    if missing:
        raise Incompatible(f'cannot bind missing files: {missing}')
    MANIFEST.write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    return out
