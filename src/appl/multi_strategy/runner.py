"""Run every registered strategy over ONE shared observation table and ONE shared outcome-blind market universe.

Each strategy gets its own engine database (its own $1000 portfolio and arms) but is fed the identical quotes through
the same Replay code, so execution, fees, depth and cash accounting are the same code path for every strategy.
Journals are frozen: an existing database is resumed (replay is idempotent) but never overwritten, and the combined
journal digest is recorded before any outcome is read.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from appl.em1_paper import genuine
from appl.multi_strategy.interface import canonical_hash
from appl.multi_strategy.strategies import CellStrategy, EM1Strategy, FavouriteBenchmark, RecalStrategy

INITIAL_CAPITAL = 1000.
EM1_ARMS = ('S1-P0-T300', 'S1-P0-T600', 'S1-P1-T300', 'S1-P1-T600', 'S1-P2R-T300', 'S1-P2R-T600', 'S1-P2-T300', 'S1-P2-T600',
            'S1-PC-T600', 'S2-P2-T600', 'S5-P0-T600', 'S10-P0-T600')
PRIMARY_ARM = 'S1-P0-T600'
# Stage A uses ONE standard portfolio and ONE latency for every strategy. Stage B is a small prespecified set.
STAGE_A_ARMS = (PRIMARY_ARM,)
STAGE_B_ARMS = ('S1-P0-T300', 'S1-P2R-T600', 'S1-PC-T600')
OTHER_ARMS = STAGE_A_ARMS + STAGE_B_ARMS
STATE_ARMS = ('S1-P0-T300', 'S1-P0-T600')          # state-in-force sensitivity (amendment A1 of the EM1 pilot)
MODES = ('first_row_in_window', 'state_in_force')
# Standardised allocation comparison registered by config/amendment_multi_strategy_A1_target50.yaml (before any outcome access):
# ONE extra portfolio per executable strategy, same latency as the primary reference arm, same execution engine.
TARGET_ARM = 'TARGET50-T600'
REFERENCE_ARM = PRIMARY_ARM


def arms_for(strategy_id, mode):
    if mode == 'state_in_force':
        return STATE_ARMS
    return (EM1_ARMS if strategy_id == 'EM1' else OTHER_ARMS) + (TARGET_ARM,)


def build_strategies(frozen: dict, bundle=None) -> dict:
    """Instantiate the registered strategies from the frozen parameter file. Cells whose frozen estimate was not
    usable (too few training clusters) are not instantiated and are listed by the caller as unavailable."""
    out = {}
    if bundle is not None:
        out['EM1'] = EM1Strategy(bundle, k=frozen['em1']['k'], manifest_sha256=frozen['em1']['manifest_sha256_registered'])
    for sid, c in frozen['cells'].items():
        if c['usable']:
            out[sid] = CellStrategy(sid, lead_id=c['lead_id'], horizon=c['horizon'], side=c['side'], lo=c['lo'], hi=c['hi'],
                                    frequency=c['frequency'], se=c['se'], k=c['k'], n_clusters=c['n_clusters'],
                                    family='FAV' if sid.startswith('FAV') else 'CAL', frozen_from=c['frozen_from'])
    for sid, kind in (('C5-LOGISTIC-1H', 'logistic'), ('C5-HIER-1H', 'hierarchical')):
        out[sid] = RecalStrategy(sid, kind, frozen['c5'][kind])
    out['B1-FAV-BENCH'] = FavouriteBenchmark(max_price=frozen['controls']['B1-FAV-BENCH']['max_price'])
    return out


def db_name(strategy_id, mode):
    return f'{strategy_id}__{mode}.db'


def run_all(markets, table, strategies: dict, state_dir, *, initial_capital=INITIAL_CAPITAL, modes=MODES, window=None) -> dict:
    """Replay every strategy in every execution-observation mode. Resumable; never overwrites a recorded journal."""
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    record_path = state_dir / 'multi_journal.json'
    existing = json.loads(record_path.read_text()) if record_path.exists() else None
    record = {'strategies': {}, 'modes': list(modes)}
    for sid in sorted(strategies):
        strat = strategies[sid]
        record['strategies'][sid] = {'config_hash': strat.config_hash, 'family': strat.family, 'modes': {}}
        for mode in modes:
            path = state_dir / db_name(sid, mode)
            arms = arms_for(sid, mode)
            engine, counts = genuine.run(markets, table, None, arms=arms, initial_capital=initial_capital, db_path=str(path),
                                         exec_mode=mode, strategy=strat, horizons=list(strat.horizons), window=window,
                                         configuration=f'{sid}:{strat.config_hash[:12]}:R1')
            digest = genuine.journal_digest(engine)
            record['strategies'][sid]['modes'][mode] = {'db': path.name, 'journal_sha256': digest, 'arms': list(arms),
                                                        'counts': counts, 'observation_digest': observation_digest(engine)}
            engine.close()
    record['combined_journal_sha256'] = canonical_hash({s: {m: v['journal_sha256'] for m, v in d['modes'].items()}
                                                       for s, d in record['strategies'].items()})
    if existing is not None:
        if existing.get('combined_journal_sha256') != record['combined_journal_sha256']:
            raise SystemExit('a recorded multi-strategy journal exists and the replay no longer reproduces its digest; '
                             'refusing to overwrite it (move it aside deliberately)')
        return existing
    record_path.write_text(json.dumps(record, indent=1, sort_keys=True) + '\n')
    return record


def observation_digest(engine) -> dict:
    """Per (market, horizon): the observation the strategy was shown (reference and both books). Used to prove that
    every strategy saw identical inputs."""
    out = {}
    for r in engine.db.execute('SELECT market,horizon,payload FROM decisions ORDER BY id'):
        d = json.loads(r['payload'])
        if not d.get('candidates') or d['arm'] != json.loads(engine.db.execute('SELECT payload FROM decisions LIMIT 1').fetchone()[0])['arm']:
            continue
        key = f"{r['market']}:{r['horizon']}"
        ref = (d.get('reference') or {}).get('value')
        out[key] = hashlib.sha256(json.dumps([ref, [[c['side'], c['bid'], c['ask']] for c in d['candidates']]],
                                             sort_keys=True).encode()).hexdigest()[:16]
    return out


def funnel(engine, counts, arm) -> dict:
    """Counts per arm from the persisted journal. Works for EM1 and rule-based strategies."""
    decisions = [json.loads(r[0]) for r in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (arm,))]
    execs = {r[0]: json.loads(r[1]) for r in engine.db.execute(
        'SELECT e.id,e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?', (arm,))}
    reasons = {}
    for d in decisions:
        reasons[d['reason']] = reasons.get(d['reason'], 0) + 1
    invoked = [d for d in decisions if d.get('candidates')]
    accepted = [d for d in decisions if d.get('accepted')]
    attempts = [execs[f"{d['arm']}:{d['market']}:{d['horizon']}"] for d in accepted if f"{d['arm']}:{d['market']}:{d['horizon']}" in execs]
    exec_reasons = {}
    for e in attempts:
        exec_reasons[e.get('reason')] = exec_reasons.get(e.get('reason'), 0) + 1
    return {'arm': arm, 'markets_observed': counts['admitted'], 'markets_without_data': counts['no_data'], 'relevant_horizons': sorted({d['horizon'] for d in decisions}),
            'scheduled_decisions': counts['scheduled'], 'decisions_recorded': len(decisions), 'decision_reasons': reasons,
            'valid_rule_invocations': len(invoked),
            'eligible_signals': len(accepted), 'execution_attempts': len(attempts), 'execution_reasons': exec_reasons,
            'valid_first_quotes': sum(1 for e in attempts if e.get('observation_id')),
            'recorded_executable_size': sum(1 for e in attempts if e.get('observation_id') and (e.get('executed') or e.get('reason') in
                                                                                                  ('event_cap', 'cash_shortage', 'cash_reserved_for_better_ranked'))),
            'simulated_acquisitions': sum(1 for e in attempts if e.get('executed'))}
