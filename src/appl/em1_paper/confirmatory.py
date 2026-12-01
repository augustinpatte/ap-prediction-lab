"""Confirmatory session runner: frozen registration -> authorized observation loop -> resumable state -> evaluation.

Lifecycle states are kept distinct and recorded in the state database:
  implemented            the code exists (capability())
  initialized            registration, authorization and configuration verified; empty journal created
  observing              the registered source is being processed inside [start_utc, end_utc]
  observation_complete   the period ended or a registered stop was reached; no more observations are accepted
  evaluated              outcomes were applied through the settlement adapter and the evaluation was written

Two independent gates are never bypassed: external data-use authorization (readiness.py: access, independence,
reference price, fees, settlement, ...) and the owner's authorization record bound to THIS registration hash.
A synthetic registered source can exercise the whole runner without either external gate, but only for a
registration that declares itself synthetic, and its state can never be resumed or promoted as real evidence.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from appl.em1_paper.readiness import check_readiness, verify_frozen_model
from appl.em1_paper.registration import verify_registration  # noqa: F401  (re-exported)

AUTHORIZATION_RECORD = 'data/confirmatory_authorization.json'
STATES = ('initialized', 'observing', 'observation_complete', 'evaluated')


def configuration_fingerprint(root, *, arms, initial_capital, configuration_id):
    """Hash of everything that would change a decision or a portfolio result."""
    from appl.em1_paper import engine as e
    manifest = (Path(root) / 'experiments/manifests/frozen_v3_candidates.json').read_bytes()
    blob = {'manifest_sha256': hashlib.sha256(manifest).hexdigest(), 'configuration_id': configuration_id,
            'arms': sorted(arms), 'initial_capital': float(initial_capital),
            'allocations': e.ALLOCATIONS, 'event_cap_fraction': e.EVENT_CAP_FRACTION, 'latencies': list(e.LATENCIES),
            'rates': e.RATES, 'horizons': e.HORIZONS}
    return hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest()


def _authorization(root, registration_hash):
    path = Path(root) / AUTHORIZATION_RECORD
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    return (record.get('authorized') is True and isinstance(record.get('operator_note'), str)
            and bool(record.get('operator_note').strip())
            and isinstance(record.get('registration_hash'), str)
            and (registration_hash is None or record['registration_hash'] == registration_hash))


def capability(root, registration_hash=None):
    """Whether the runner exists and whether THIS registration is authorized by the owner."""
    return {'implemented': True, 'authorized': _authorization(root, registration_hash),
            'authorization_record': AUTHORIZATION_RECORD,
            'bound_to_registration_hash': registration_hash is not None,
            'note': 'Implementation alone does not authorize a session. The record must carry this registration hash.'}


def preflight(root, registration_path, *, now=None):
    """Combine readiness, registration and authorization without starting anything."""
    readiness = check_readiness(root)
    registration = verify_registration(registration_path, now=now)
    blockers = [b for b in readiness['blockers'] if b != 'registration']
    if not registration['valid']:
        blockers.append('registration')
    cap = capability(root, registration['registration_hash'] if registration['valid'] else None)
    if not cap['authorized']:
        blockers.append('confirmatory_authorization')
    return {'ready': not blockers, 'blockers': blockers, 'readiness': readiness,
            'registration': registration, 'capability': cap}


# ----------------------------------------------------------------------------- observation sources

class RecordedArchiveSource:
    """Registered adapter over an in-memory recorded archive (a QuoteTable plus its market list).

    A live adapter would implement the same two members. `synthetic` marks test sources, which are refused
    for any registration that does not declare itself synthetic.
    """

    retrospective = True      # a recorded archive is replayed after the fact: never prospective evidence

    def __init__(self, markets, table, *, synthetic=False, dataset_sha256=None):
        self.markets, self.table, self.synthetic = list(markets), table, bool(synthetic)
        self.dataset_sha256 = dataset_sha256 or table.source.sha256

    def restricted(self, lo_ts, hi_ts):
        """A view containing only observations received inside [lo_ts, hi_ts] (epoch seconds)."""
        from appl.em1_paper.genuine import QuoteTable
        view = QuoteTable(self.table.source)
        lo, hi = int(lo_ts * 1000), int(hi_ts * 1000)
        for token, r in self.table.rows.items():
            keep = [i for i, t in enumerate(r['local_ts']) if lo <= t <= hi]
            if keep:
                view.rows[token] = {k: ([v[i] for i in keep] if isinstance(v, list) else v) for k, v in r.items()}
        return view


def _is_confirmatory(path):
    import sqlite3
    db = sqlite3.connect(str(path))
    try:
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='confirmatory_meta'").fetchone())
    finally:
        db.close()


def _has_rows(path):
    import sqlite3
    db = sqlite3.connect(str(path))
    try:
        return any(db.execute(f'SELECT 1 FROM {t} LIMIT 1').fetchone() for t in ('markets', 'decisions', 'positions')
                   if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (t,)).fetchone())
    finally:
        db.close()


def _existing_arms(path):
    import sqlite3
    db = sqlite3.connect(str(path))
    try:
        return tuple(r[0] for r in db.execute('SELECT arm FROM cash ORDER BY arm')) or None
    except sqlite3.DatabaseError:
        return None
    finally:
        db.close()


def _row(engine, key):
    r = engine.db.execute('SELECT value FROM confirmatory_meta WHERE key=?', (key,)).fetchone()
    return json.loads(r[0]) if r else None


def _put(engine, key, value):
    with engine.db:
        engine.db.execute('INSERT INTO confirmatory_meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                          (key, json.dumps(value, sort_keys=True, default=str)))


def session_status(state_path):
    """Read-only lifecycle summary of a state file."""
    from appl.em1_paper.engine import Engine
    if not Path(state_path).exists():
        return {'state': 'not_initialized'}
    engine = Engine(state_path, None, arms=_existing_arms(state_path), research_mode=True)
    try:
        has = engine.db.execute("SELECT 1 FROM sqlite_master WHERE name='confirmatory_meta'").fetchone()
        return {'state': (_row(engine, 'state') if has else 'not_confirmatory'),
                'registration_hash': _row(engine, 'registration_hash') if has else None,
                'cursor_utc': _row(engine, 'cursor') if has else None,
                'mode': _row(engine, 'mode') if has else None}
    finally:
        engine.close()


def run(cfg, registration_path, *, state_path, arms, source, initial_capital=1000., authorize=False,
        now=None, until=None, chunk_seconds=3600, max_events=None, resource_stop=None, synthetic=False):
    """Run (or resume) one registered confirmatory session up to `until` (default: the registered end).

    `now` is the wall-clock instant for a live source; for a recorded archive the replay clock advances in
    `chunk_seconds` steps and never beyond min(until, end_utc, now).
    """
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.genuine import CONFIGURATION_R1, Replay
    from appl.entry_models.em1 import Bundle
    if authorize is not True:
        raise ValueError('confirmatory session requires explicit authorization')
    now = now or datetime.now(timezone.utc)
    reg = verify_registration(registration_path, now=now)
    if not reg['valid']:
        raise ValueError('registration invalid: ' + '; '.join(reg['errors']))
    document, reg_hash = reg['document'], reg['registration_hash']
    if synthetic != bool(document.get('synthetic')) or synthetic != bool(source.synthetic):
        raise ValueError('synthetic source, registration and run mode must agree; synthetic state is never real evidence')
    fingerprint = configuration_fingerprint(cfg.root, arms=arms, initial_capital=initial_capital,
                                            configuration_id=document.get('configuration_id', CONFIGURATION_R1))
    if document.get('configuration_fingerprint') != fingerprint:
        raise ValueError('incompatible configuration: the run does not match the frozen registration fingerprint')
    if document.get('source_sha256') != source.dataset_sha256:
        raise ValueError('incompatible source: dataset digest differs from the registration')
    if not _authorization(cfg.root, reg_hash):
        raise ValueError('owner authorization record missing or bound to a different registration hash')
    if synthetic:
        model = verify_frozen_model(cfg.root)
        if not model['passed']:
            raise ValueError('frozen model verification failed: ' + ', '.join(model['errors']))
    else:
        pre = preflight(cfg.root, registration_path, now=now)
        if not pre['ready']:
            raise ValueError('confirmatory preflight failed: ' + ', '.join(pre['blockers']))
    manifest = json.loads(cfg.path('experiments', 'manifests', 'frozen_v3_candidates.json').read_text())
    bundle = Bundle.from_state(manifest['body']['entry_model'])
    state = Path(state_path)
    existed = state.exists()
    if existed and not _is_confirmatory(state) and _has_rows(state):
        raise ValueError('existing database is not a confirmatory session; never promote a diagnostic database')
    state.parent.mkdir(parents=True, exist_ok=True)
    engine = Engine(state, bundle, arms=arms, initial_capital=initial_capital, decision_book_max_age=86400, research_mode=True)
    try:
        engine.db.execute('CREATE TABLE IF NOT EXISTS confirmatory_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        if existed and _row(engine, 'registration_hash') is not None:
            # Resume. A different registration never silently replaces the original one.
            if _row(engine, 'registration_hash') != reg_hash:
                raise ValueError('state belongs to a different registration; refusing to create a new one on resume')
            if _row(engine, 'mode') != ('synthetic' if synthetic else 'real'):
                raise ValueError('state mode mismatch: synthetic and real sessions are never mixed')
            if _row(engine, 'state') == 'evaluated':
                raise ValueError('session already evaluated')
        else:
            if now > reg['end'] and not getattr(source, 'retrospective', False):
                raise ValueError('registered period has ended; a live session cannot be initialized')
            _put(engine, 'registration_hash', reg_hash)
            _put(engine, 'mode', 'synthetic' if synthetic else 'real')
            _put(engine, 'evidence_class', 'retrospective_replay' if getattr(source, 'retrospective', False) else 'prospective_live')
            _put(engine, 'fingerprint', fingerprint)
            _put(engine, 'registration', document)
            _put(engine, 'initialized_at', now.timestamp())
            _put(engine, 'state', 'initialized')
        start, end = reg['start'].timestamp(), reg['end'].timestamp()
        horizon = min(end, now.timestamp(), until if until is not None else end)
        if horizon < start:
            return {'state': _row(engine, 'state'), 'registration_hash': reg_hash, 'processed_events': 0,
                    'note': 'before the registered start: no observation is accepted'}
        view = source.restricted(start, horizon)           # nothing before start, nothing after the horizon
        replay = Replay(engine, source.markets, view, horizons=document.get('horizons'))
        replay.admit_all()
        cursor = _row(engine, 'cursor') or start
        processed, stop_reason = 0, None
        while cursor < horizon:
            cursor = min(horizon, cursor + chunk_seconds)
            processed += replay.step(until=cursor)
            _put(engine, 'cursor', cursor)
            _put(engine, 'state', 'observing')
            if resource_stop and resource_stop():
                stop_reason = 'resource_stop'
                break
            if max_events is not None and processed >= max_events:
                stop_reason = 'max_events'
                break
            stopping = document.get('stopping') or {}
            if stopping.get('max_simulated_acquisitions') is not None:
                filled = engine.db.execute("SELECT count(*) FROM positions").fetchone()[0]
                if filled >= stopping['max_simulated_acquisitions']:
                    stop_reason = 'registered_acquisition_limit'
                    break
        if stop_reason in (None,) and cursor >= end - 1e-6:
            _put(engine, 'state', 'observation_complete')
        elif stop_reason == 'registered_acquisition_limit':
            _put(engine, 'state', 'observation_complete')
        _put(engine, 'stop_reason', stop_reason)
        return {'state': _row(engine, 'state'), 'registration_hash': reg_hash, 'cursor_utc': cursor,
                'processed_events': processed, 'stop_reason': stop_reason, 'mode': _row(engine, 'mode'),
                'counts': replay.counts}
    finally:
        engine.close()


def finalize(cfg, state_path, settle, *, arms=None, now=None):
    """Apply outcomes through `settle(engine)` (a settlement adapter) and write the final evaluation.

    Only allowed once observation is complete. Outcomes are read here and nowhere earlier.
    """
    from appl.em1_paper.engine import Engine
    from appl.em1_paper.evaluation import evaluate_arm
    engine = Engine(state_path, None, arms=_existing_arms(state_path), research_mode=True)
    try:
        if _row(engine, 'state') != 'observation_complete':
            raise ValueError('evaluation requires a completed observation period')
        digest = hashlib.sha256(json.dumps([list(r) for r in engine.db.execute(
            'SELECT id,payload FROM decisions UNION ALL SELECT id,payload FROM executions ORDER BY 1')], sort_keys=True).encode()).hexdigest()
        _put(engine, 'journal_digest_before_outcomes', digest)
        settle(engine)
        now = (now or datetime.now(timezone.utc)).timestamp()
        arms = arms or [r[0] for r in engine.db.execute('SELECT arm FROM cash ORDER BY arm')]
        result = {arm: evaluate_arm(engine, arm, now) for arm in arms}
        _put(engine, 'evaluation', result)
        _put(engine, 'state', 'evaluated')
        return {'state': 'evaluated', 'journal_digest_before_outcomes': digest, 'evaluation': result,
                'mode': _row(engine, 'mode')}
    finally:
        engine.close()
