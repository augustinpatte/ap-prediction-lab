"""Bounded foreground orchestration; diagnostic simulation only, no orders."""
from __future__ import annotations

import fcntl
import hashlib
import html
import json
import time
from pathlib import Path

from appl.em1_paper.engine import ARMS, Engine, dumps
from appl.em1_paper.public import discover, normalize_market, validate_book
from appl.entry_models.em1 import Bundle
from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.storage import DownloadLedger, check_budget, write_json_atomic


def _snapshot(engine, client, market, *, require_both=True):
    """Collect two separate books; persist attempts including failures."""
    books = {}
    for side, token in zip(('A', 'B'), market['tokens']):
        start = time.time()
        try:
            raw = client.get_json('https://clob.polymarket.com/book', {'token_id': token})
            receipt = time.time()
            book, error = validate_book(raw, token, market['id'], start, receipt)
        except Exception as exc:
            # Record, then propagate provider/network failures. Never route around a refusal.
            receipt, book, error = time.time(), None, f'{type(exc).__name__}: {exc}'
            with engine.db:
                engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)', (market['id'], side, start, receipt, dumps({'error':error})))
            raise
        with engine.db:
            engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)', (market['id'], side, start, receipt, dumps({'book':book, 'error':error, 'raw':raw})))
        if book:
            books[side] = book
    if require_both and (len(books) != 2 or abs(books['A']['received_at'] - books['B']['received_at']) > 2):
        return None
    return books


def _refresh(client, market):
    rows = client.get_json('https://gamma-api.polymarket.com/markets', {'condition_ids': market['id'], 'limit': 2})
    for row in rows:
        if row.get('conditionId') == market['id']:
            events = row.get('events') or []
            event = next((e for e in events if str(e.get('id')) == market['event_id']), {})
            fresh, _ = normalize_market(row, event, market['category'])
            if fresh and fresh['tokens'] == market['tokens'] and fresh['outcomes'] == market['outcomes']:
                return fresh
    return None


def _check_settlements(engine, client, now):
    """Record public resolution evidence; retain cash until redeemability is proven.

    The resolution endpoint documents lifecycle and payouts but does not itself
    establish that conditional tokens are redeemable. No live payout is inferred.
    """
    rows = engine.db.execute('SELECT DISTINCT market FROM positions WHERE settled=0').fetchall()
    for row in rows:
        metadata = json.loads(engine.db.execute('SELECT metadata FROM markets WHERE id=?',(row['market'],)).fetchone()[0])
        if now < metadata['end']:
            continue
        start = time.time()
        raw = client.get_json('https://data-api.polymarket.com/v2/resolutions', {'condition':row['market']})
        receipt = time.time()
        with engine.db:
            engine.db.execute('INSERT INTO resolution_checks VALUES (?,?,?,?)',
                              (row['market'],start,receipt,dumps({'source':'https://data-api.polymarket.com/v2/resolutions','response':raw,'decision':'pending: redeemability not established'})))


def _report(engine, coverage, stats, path):
    portfolios = [engine.report(a, time.time()) for a in ARMS]
    decisions = [json.loads(x[0]) for x in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (ARMS[0],))]
    executions = [json.loads(x[0]) for x in engine.db.execute('SELECT payload FROM executions')]
    result = {'mode':'EM1-MIDPOINT-DIAGNOSTIC', 'coverage':coverage, 'portfolios':portfolios,
              'upcoming_decisions':engine.db.execute("SELECT count(*) FROM schedules WHERE status='pending'").fetchone()[0],
              'evaluated_decisions':len(decisions), 'model_invocations':sum('p_hat' in d for d in decisions),
              'both_side_eligibility': [d.get('candidates') for d in decisions if 'candidates' in d],
              'decision_reasons':{}, 'execution_attempts':len(executions),
              'entries':sum(bool(e.get('executed')) for e in executions), 'data_consumption':stats,
              'pending_execution_attempts':sum(1 for row in engine.db.execute('SELECT id,payload FROM decisions WHERE id NOT IN (SELECT id FROM executions)') if json.loads(row['payload']).get('accepted')),
              'market_risk_drawdown':'unavailable: executable liquidation marks absent',
              'fee_basis':'assumed historical schedule; actual fees unverified',
              'warning':'Diagnostic only. Not independent financial evidence.'}
    for d in decisions:
        reason = d.get('reason'); result['decision_reasons'][reason] = result['decision_reasons'].get(reason, 0)+1
    path.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path/'portfolio_status.json', result)
    (path/'dashboard.html').write_text('<!doctype html><meta charset="utf-8"><title>EM1 diagnostic</title><h1>EM1 midpoint diagnostic</h1><p>Not confirmatory. Market-risk drawdown unavailable without executable marks.</p><pre>'+html.escape(json.dumps(result, indent=2))+'</pre>')
    return result


def run(cfg, args):
    if args.minutes <= 0 or args.max_markets <= 0 or args.max_mb <= 0:
        raise ValueError('minutes, max-markets and max-mb must be positive')
    path = Path(args.state)
    if path.exists() and not args.resume:
        raise ValueError('state already exists; use --resume')
    if args.resume and not path.exists():
        raise ValueError('cannot resume missing state')
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(path.suffix+'.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise RuntimeError('another engine instance holds this state') from None
    manifest = json.loads(cfg.path('experiments', 'manifests', 'frozen_v3_candidates.json').read_text())
    state = manifest['body']['entry_model']
    fingerprint = hashlib.sha256(dumps({'model':state, 'mode':args.mode, 'protocol':'rest-midpoint-v1',
        'immediate':args.immediate_diagnostic, 'max_markets':args.max_markets}).encode()).hexdigest()
    engine = Engine(path, Bundle.from_state(state), strict_observations=True)
    ledger = DownloadLedger(cfg.path('data','download_ledger.json'))
    client = None
    coverage = {}
    try:
        engine.db.executescript('CREATE TABLE IF NOT EXISTS run_config (fingerprint TEXT NOT NULL); CREATE TABLE IF NOT EXISTS observations (market TEXT, side TEXT, started REAL, received REAL, payload TEXT); CREATE TABLE IF NOT EXISTS discovery_runs (payload TEXT NOT NULL); CREATE TABLE IF NOT EXISTS resolution_checks (market TEXT, started REAL, received REAL, payload TEXT);')
        old = engine.db.execute('SELECT fingerprint FROM run_config').fetchone()
        if old and old[0] != fingerprint:
            raise ValueError('incompatible database fingerprint')
        if not old:
            engine.db.execute('INSERT INTO run_config VALUES (?)', (fingerprint,)); engine.db.commit()
        allowance = min(int(args.max_mb*1e6), ledger.remaining(cfg.budgets.max_download_gb))
        if allowance <= 0:
            raise RuntimeError('project download budget exhausted')
        check_budget(cfg.path('data'), cfg.budgets.max_storage_gb, extra_bytes=allowance*2)
        client = ReadOnlyClient(2, max_retries=0, max_download_bytes=allowance)
        print('EM1 midpoint diagnostic: experimental, not confirmatory; live settlement is not implemented.', flush=True)
        start = time.time(); deadline = time.monotonic() + args.minutes*60
        markets, coverage = discover(client, start, args.max_markets, args.minutes*60)
        with engine.db:
            engine.db.execute('INSERT INTO discovery_runs VALUES (?)', (dumps(coverage),))
        for market in markets:
            engine.admit(market, time.time())
        _check_settlements(engine, client, time.time())
        next_resolution_check = time.time() + 60
        # An immediate invocation is explicitly engineering-only, never a genuine scheduled horizon.
        if args.immediate_diagnostic and markets:
            market = _refresh(client, markets[0])
            if market:
                books = _snapshot(engine, client, market)
                if books:
                    due = time.time()
                    with engine.db:
                        engine.db.execute("INSERT OR REPLACE INTO schedules VALUES (?,?,?,?,?,'pending')", (market['id'], '1h', due, market['end'], due))
                    a = books['A']; midpoint=(max(p for p,_ in a['bids'])+min(p for p,_ in a['asks']))/2
                    reference={'value':midpoint,'source':'REST side A midpoint','convention':'midpoint_diagnostic','timestamp':a['received_at'],'received_at':a['received_at']}
                    engine.evaluate(market['id'],'1h',due,reference,books,True,diagnostic=True)
        # No admitted markets and no existing work: finish the bounded run immediately.
        while time.monotonic() < deadline:
            now=time.time()
            if now >= next_resolution_check:
                _check_settlements(engine, client, now)
                next_resolution_check = time.time() + 60
            pending=engine.db.execute("SELECT * FROM schedules WHERE status='pending' ORDER BY due").fetchall()
            for s in pending:
                market=json.loads(engine.db.execute('SELECT metadata FROM markets WHERE id=?',(s['market'],)).fetchone()[0])
                if now > s['due']+10:
                    engine.evaluate(s['market'],s['horizon'],now,None,{},False,diagnostic=True)
                elif 0 < s['due']-now <= 5:
                    fresh=_refresh(client,market)
                    if not fresh or fresh['end'] != s['end']:
                        if fresh: engine.admit(fresh,time.time())
                        continue
                    books=_snapshot(engine,client,fresh)
                    if books and max(b['received_at'] for b in books.values()) <= s['due']:
                        a=books['A']; mid=(max(p for p,_ in a['bids'])+min(p for p,_ in a['asks']))/2
                        delay=s['due']-time.time()
                        if delay>0: time.sleep(delay)
                        engine.evaluate(s['market'],s['horizon'],time.time(),{'value':mid,'source':'REST side A midpoint','convention':'midpoint_diagnostic','timestamp':a['received_at'],'received_at':a['received_at']},books,True,diagnostic=True)
            rows=engine.db.execute('SELECT id,payload FROM decisions WHERE id NOT IN (SELECT id FROM executions)').fetchall()
            for row in rows:
                d=json.loads(row['payload'])
                if not d['accepted']: continue
                now=time.time()
                if now < d['earliest_exec_ts']: continue
                if now > d['earliest_exec_ts']+60:
                    engine.attempt(row['id'],'expired',None,now,False)
                    engine.report(d['arm'],now)
                    continue
                market=json.loads(engine.db.execute('SELECT metadata FROM markets WHERE id=?',(d['market'],)).fetchone()[0])
                fresh=_refresh(client,market)
                if not fresh or fresh['end'] != market['end']:
                    engine.attempt(row['id'],'metadata-invalid',None,d['earliest_exec_ts']+61,False)
                    engine.report(d['arm'],now)
                    continue
                books=_snapshot(engine,client,fresh,require_both=False)
                if d['side'] in books:
                    b=books[d['side']]
                    result=engine.attempt(row['id'],b['book_id'],b,b['received_at'],True,min_shares=b['min_order_size'])
                    if result is not None:
                        engine.report(d['arm'],b['received_at'])
            if not markets and not pending and not rows: break
            time.sleep(min(1,max(0,deadline-time.monotonic())))
        result=_report(engine, coverage, client.stats(), cfg.path('reports','em1_operational'))
        print(json.dumps(result,sort_keys=True),flush=True)
        return 0
    finally:
        if client:
            ledger.add('EM1 paper REST diagnostic',client.bytes_downloaded,'decoded HTTP response bodies')
            client.close()
        engine.close()
        fcntl.flock(lock,fcntl.LOCK_UN); lock.close()
