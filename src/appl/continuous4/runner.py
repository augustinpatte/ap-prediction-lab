"""The daily run. Deterministic, no model service, no interaction. One run:

  1. checks the binding, then waits for the campaign's command to end and requires that it ran today;
  2. settles open paper positions on independent Polygon evidence (the campaign's proofs first, read-only);
  3. decides every campaign instant that is registered, journaled by the campaign and not yet journaled here, in time order;
  4. computes the registered evaluation if, and only if, it is due;
  5. writes the local status report.

Journals are write-once and accounts are recomputed from them, so an interrupted run leaves nothing half done and the next one
carries on. An instant the campaign missed is journaled as missed here too and never rebuilt.
"""
from __future__ import annotations


import json

import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import Config
from ..ingestion.storage import dir_size_bytes
from ..multi_strategy import settlement as legacy
from ..multi_strategy import settlement_v2
from ..vike_research import chain, quotes, replay, storage, store
from ..vike_research.client import Stop, Vike
from . import ROOT, STATE, accounts, artifacts, decide, gates, history
from .campaign import Campaign, Unreadable, quote_frame, verify_against_journal

DEFER_LIMIT_S = 36 * 3600           # after this long without the trade history, an instant is decided without CT-D and CT-E
WAIT_MAX_S, WAIT_STEP_S = 3 * 3600, 60
OWN_STORAGE_CEILING = 2_000_000_000


class Deferred(RuntimeError):
    """Nothing is wrong: the run waits for a later day."""


def day_of(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).date().isoformat()


class SharedGuard(storage.Guard):
    """The 10 GB active-storage ceiling over both projects' data folders together; nothing is ever deleted."""

    def __init__(self, own: Path, other: Path, ceiling: int):
        super().__init__(own, ceiling)
        self.other = Path(other)

    def used(self) -> int:
        if self.base is None or self.checks % storage.RESCAN_EVERY == 0 or self.added > storage.RESCAN_BYTES:
            self.base, self.added = dir_size_bytes(self.data_dir) + dir_size_bytes(self.other), 0
        return self.base + self.added


def guard_for(campaign: Campaign) -> SharedGuard:
    other = campaign.root / 'data'
    cfg = Config(campaign.root) if (campaign.root / 'config/research.yaml').exists() else Config(ROOT)
    return SharedGuard(ROOT / 'data', other, storage.ceiling_bytes(cfg))


def check_storage(state: Path, guard: storage.Guard | None) -> None:
    if dir_size_bytes(state) > OWN_STORAGE_CEILING:
        raise Stop('CONTINUOUS-4 storage ceiling: its own folder passed 2 GB; nothing is deleted')
    if guard is not None:
        guard.permit()


def journals(state: Path) -> list[dict]:
    return store.journals(state)


def merged_proofs(campaign: Campaign, state: Path) -> dict:
    own = legacy.ProofCache(state / 'proofs.jsonl').records.values()
    return campaign.proofs() | {r['condition_id']: r for r in own if r.get('status') == 'verified'}


def verify(wanted: dict, campaign: Campaign, state: Path, session=None, progress=print) -> dict:
    """wanted: condition id -> (token_a, token_b). Protocol V2 module result and payout on chain; never a provider answer."""
    have = merged_proofs(campaign, state)
    todo = {c.lower(): v for c, v in wanted.items() if c.lower() not in have}
    out = {'due': len(todo), 'verified': 0, 'pending': 0, 'unsupported': 0, 'complete': True}
    if not todo:
        return out
    if 'rpc' in campaign.latches():
        return out | {'complete': False, 'stopped': 'the campaign holds an RPC refusal on record: the endpoint is not asked'}
    cache = legacy.ProofCache(state / 'proofs.jsonl')
    own = session is None
    rpc = chain.Session(state / 'rpc') if own else session
    try:
        verifier = None
        for n, cid in enumerate(sorted(todo)):
            if verifier is None or n % 100 == 0:
                verifier = settlement_v2.Verifier(rpc)
            record = verifier.verify(cid, todo[cid])
            if record['status'] == 'verified':
                cache.store(record)
            out[record['status']] += 1
    except Exception as exc:                        # a refusal, a cap or a transport failure: stop once, never loop
        progress(f'settlement stopped, the rest stays pending: {type(exc).__name__}: {exc}')
        out |= {'complete': False, 'stopped': f'{type(exc).__name__}: {exc}'}
    finally:
        rpc.close() if own else rpc.flush()
    return out


def settle(campaign: Campaign, state: Path, session=None, progress=print) -> dict:
    records = journals(state)
    tokens = {r['cid']: (r['token_a'], r['token_b']) for rec in records for r in rec.get('rows', [])}
    held = {p['cid'] for v in accounts.positions_of(records).values() for p in v}
    return verify({c: tokens[c] for c in held}, campaign, state, session, progress)


def vike_client(campaign: Campaign, state: Path, guard) -> Vike:
    vike = Vike('replay', cfg=Config(ROOT), state=state / 'vike', storage=guard)
    vike.max_requests, vike.max_bytes = history.OWN_DAILY_CAP, 400_000_000
    return vike


def trade_history(vike, campaign: Campaign, instant: int, rows: list, now: float) -> tuple[dict | None, str | None]:
    """(token -> trades, None) or (None, why not)."""
    try:
        if 'vike' in campaign.latches():
            raise Stop('the campaign holds a Vike refusal on record: nothing is requested')
        budget = history.budget_left(now, campaign, vike.used_today())
        return history.fetch(vike, instant, [(r['token_a'], r['token_b']) for r in rows], budget), None
    except Stop as exc:
        return None, str(exc)


def decide_instant(campaign: Campaign, theirs: dict, state: Path, models, vike, now: float,
                   progress=print) -> dict:
    """The journal body of one instant the campaign replayed."""
    t = theirs['instant']
    snapshot, universe_sha = campaign.universe(t)
    if universe_sha != theirs['universe_sha256']:
        raise Unreadable('the universe snapshot differs from the one the campaign replayed')
    if not snapshot['received'] < t:
        raise Unreadable('the universe snapshot was received after the decision instant')
    rows = snapshot['rows']
    body = {'campaign_universe_sha256': universe_sha, 'campaign_journal_sha256': campaign.journal_sha(t),
            'campaign_binding': theirs.get('binding'), 'universe_received': snapshot['received'],
            'campaign_partial': theirs.get('partial', False)}
    if not rows:
        return body | {'rows': [], 'signals': {}, 'positions': {}, 'funnel': {}, 'history': 'not needed', 'pages': {}}
    tokens = {r[k] for r in rows for k in ('token_a', 'token_b')}
    events, complete, pages = campaign.events(t, tokens)
    frame = quote_frame(rows, t, events, complete)
    verify_against_journal(frame, theirs['rows'])
    if not frame.height:
        raise Unreadable('no complete recorded window for this instant')
    trades, why = trade_history(vike, campaign, t, rows, now)
    if trades is None:
        if now - (t + quotes.AFTER_S) < DEFER_LIMIT_S:
            raise Deferred(f'trade history not available yet ({why}); instant {day_of(t)} is retried at the next run')
        progress(f'{day_of(t)}: decided without CT-D and CT-E ({why})')
    groups = history.complete_groups(snapshot)
    features = None if trades is None else history.features(rows, trades, t, groups)
    frame = decide.frame_for(frame, theirs['rows'], features, campaign.listed_before(t - decide.AGE_S), campaign.titles())
    decide.check_campaign_predictions(frame)
    has_history = trades is not None
    frame = decide.add_baseline(decide.add_models(frame, models, has_history))
    frame = decide.add_trade_inputs(frame, models, has_history)
    found = decide.signals(frame)
    in_matched = decide.matched(frame)
    positions = accounts.allocate(found, accounts.positions_of(journals(state)), merged_proofs(campaign, state), t, in_matched)
    return body | {'rows': decide.decision_rows(frame, in_matched), 'signals': found, 'positions': positions,
                   'funnel': decide.funnel(frame, found), 'history': 'complete' if has_history else f'unavailable: {why}',
                   'complete_groups': sorted(groups), 'pages': pages,
                   'history_pages': {p.name: store.sha(p) for p in sorted((vike.cache).glob('*.json.gz'))
                                     if p.name in _pages_of(vike, t, rows)} if has_history else {}}


def _pages_of(vike, t: int, rows: list) -> set:
    return {vike.cache_path('/v1/polymarket/events', history._params(c, a, b)).name
            for c in history.plan([(r['token_a'], r['token_b']) for r in rows]) for a, b in history.windows(t)}


def registry(state: Path, entry: dict) -> None:
    path = ROOT / 'experiments/results/registry.jsonl' if state == STATE else state / 'registry.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as f:
        f.write(json.dumps({'run': 'continuous_4', 'utc': datetime.now(timezone.utc).isoformat(), **entry}, sort_keys=True) + '\n')


def due(campaign: Campaign, state: Path, first_instant: int) -> list[dict]:
    done = {r['instant'] for r in journals(state)}
    return [r for r in campaign.journals() if r['instant'] >= first_instant and r['instant'] not in done
            and r['instant'] <= replay.last_instant()]


def decide_due(campaign: Campaign, state: Path, models, vike, now: float, first_instant: int, fingerprint: str, guard,
               progress=print) -> dict:
    out: dict = {}
    for theirs in due(campaign, state, first_instant):
        t = theirs['instant']
        check_storage(state, guard)
        if theirs['verdict'] != 'replay':
            body = {'verdict': 'campaign_missed', 'campaign_verdict': theirs['verdict']}
        else:
            try:
                body = {'verdict': 'decided'} | decide_instant(campaign, theirs, state, models, vike, now, progress)
            except Deferred as exc:
                out[day_of(t)] = {'verdict': 'deferred', 'why': str(exc)}
                break                                   # later instants must wait: accounts move in time order
        record = {'instant': t, 'date': day_of(t), 'computed': now, 'binding': fingerprint} | body
        digest = store.append_journal(state, record)
        opened = sum(len(v) for k, v in record.get('positions', {}).items() if k.endswith('|full'))
        registry(state, {'stage': 'instant', 'date': record['date'], 'verdict': record['verdict'], 'journal_sha256': digest,
                         'history': record.get('history')})
        out[record['date']] = {'verdict': record['verdict'], 'markets': len(record.get('rows', [])), 'positions_opened_full': opened,
                               'history': record.get('history')}
    return out


def run(now: float | None = None, progress=print, *, campaign: Campaign | None = None, state: Path = STATE, vike=None,
        session=None, wait: bool = True, sleep=time.sleep) -> dict:
    """The one entry point of the daily command. Raises gates.Blocked before anything is decided."""
    from . import evaluate, status
    fingerprint = gates.check_binding()
    registration = gates.registration()
    first_instant = int(registration['first_instant_ts'])
    campaign = campaign or Campaign()
    gates.load_secrets(campaign.root)
    now = now or time.time()
    out: dict = {'started_utc': datetime.fromtimestamp(now, timezone.utc).isoformat(timespec='seconds')}
    with store.lock(state):
        waited = 0
        while wait and campaign.running() and waited < WAIT_MAX_S:
            sleep(WAIT_STEP_S)
            waited += WAIT_STEP_S
            now += WAIT_STEP_S
        if waited:
            out['waited_for_campaign_s'] = waited
        models = artifacts.Models()
        records = journals(state)                        # our own chain is checked before anything is added
        accepted = {fingerprint} | {s['fingerprint'] for s in json.loads(gates.BINDING.read_text()).get('superseded', [])}
        if any(r['binding'] not in accepted for r in records):
            raise gates.Blocked('journals were made under a binding that is not declared superseded')
        campaign_over = now > replay.last_instant() + 2 * replay.DAY
        if campaign.running():
            out['deferred'] = 'the campaign is still running: nothing is read for decision today'
        elif not campaign_over and not campaign.ran_today(now):
            out['deferred'] = 'the campaign has not finished a run today: nothing is requested or decided'
        else:
            guard = guard_for(campaign) if state == STATE else None
            steps = (('settlement', lambda: settle(campaign, state, session, progress)),
                     ('instants', lambda: decide_due(campaign, state, models, vike or vike_client(campaign, state, guard), now,
                                                     first_instant, fingerprint, guard, progress)),
                     ('evaluation', lambda: evaluate.run_if_due(campaign, state, now, session, progress)))
            for name, step in steps:
                try:
                    out[name] = step()
                except Stop as exc:
                    out.setdefault('stopped', {})[name] = str(exc)
                except Exception as exc:                 # reported, never swallowed: the other steps still run
                    out.setdefault('errors', {})[name] = f'{type(exc).__name__}: {exc}'
        out['next_instant_expected'] = first_instant if now < first_instant else None
        out['report'] = str(status.write(campaign, state, now, out))
    return out


def exit_code(out: dict) -> tuple[int, str]:
    """0 done or waiting normally; 1 an error; 4 stopped by a limit or a refusal; 7 waiting on the campaign."""
    if out.get('errors'):
        return 1, 'ERROR'
    if out.get('stopped') or (out.get('settlement') or {}).get('stopped'):
        return 4, 'STOPPED'
    if out.get('deferred'):
        return 7, 'DEFERRED'
    if any(v.get('verdict') == 'deferred' for v in (out.get('instants') or {}).values()):
        return 7, 'DEFERRED'
    return (0, 'DECIDED') if out.get('instants') else (0, 'NOTHING_NEW')




