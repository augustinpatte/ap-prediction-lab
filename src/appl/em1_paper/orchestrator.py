"""Bounded foreground orchestration; diagnostic simulation only, no orders."""
from __future__ import annotations

import fcntl
import hashlib
import html
import json
import time
from pathlib import Path

from appl.em1_paper.engine import ARMS, HORIZONS, RATES, Engine, dumps
from appl.em1_paper.public import CATEGORY_DISCOVERY_TAGS, discover_keyset, normalize_market, validate_book
from appl.entry_models.em1 import Bundle
from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.rpc import RpcClient
from appl.em1_paper.settlement import initialize_shared_ctf_scan, poll_shared_ctf_scan
from appl.em1_paper.clock_quality import measure_server_time, check_observation, compare_clock_samples
from appl.em1_paper.independence import from_market_metadata, from_token_manifests, screen
from appl.em1_paper.observation_service import ObservationService
from appl.em1_paper.quality import summarize_quality
from appl.em1_paper.access import require_diagnostic_access
from appl.em1_paper.readiness import verify_frozen_model
from appl.ingestion.storage import DownloadLedger, check_budget, write_json_atomic

PREFETCH_SECONDS = 50


def _cap_sqlite_growth(engine, root, max_storage_gb, reserve_bytes):
    """Limit database pages using remaining project storage, reserving journal space."""
    root=Path(root).resolve()
    used=check_budget(root,max_storage_gb,extra_bytes=reserve_bytes)
    db_name=engine.db.execute('PRAGMA database_list').fetchone()[2]
    if db_name:
        db_path=Path(db_name).resolve()
        if not db_path.is_relative_to(root):
            used += sum(p.stat().st_size for p in (db_path,Path(str(db_path)+'-journal'),Path(str(db_path)+'-wal'),Path(str(db_path)+'-shm')) if p.exists())
    remaining=int(max_storage_gb*1e9)-used-reserve_bytes
    if remaining < 0:
        raise RuntimeError('storage budget unavailable for database and reserve')
    page_size=engine.db.execute('PRAGMA page_size').fetchone()[0]
    page_count=engine.db.execute('PRAGMA page_count').fetchone()[0]
    limit=page_count+remaining//page_size
    actual=engine.db.execute(f'PRAGMA max_page_count={int(limit)}').fetchone()[0]
    return {'page_size':page_size,'page_count':page_count,'max_page_count':actual,
            'reserved_other_bytes':reserve_bytes,'project_bytes_at_check':used}


def _record_pair_quality(engine, market_id, books):
    """Journal receipt skew without treating two REST requests as atomic."""
    import math
    a=float(books['A']['received_at']);b=float(books['B']['received_at'])
    if not math.isfinite(a) or not math.isfinite(b):
        raise ValueError('invalid pair receipt time')
    wall_skew=abs(a-b)
    a_mono=books['A'].get('received_monotonic');b_mono=books['B'].get('received_monotonic')
    mono_delta=float(b_mono)-float(a_mono) if a_mono is not None and b_mono is not None else None
    mono_skew=abs(mono_delta) if mono_delta is not None else None
    if mono_skew is not None and not math.isfinite(mono_skew):
        raise ValueError('invalid pair monotonic time')
    if mono_delta is not None and abs((b-a)-mono_delta)>.5:
        error='ab_clock_discontinuity'
    elif (mono_skew if mono_skew is not None else wall_skew)>2:
        error='ab_receipt_skew'
    else:
        error=None
    payload={'error':error,'wall_skew_seconds':wall_skew,'monotonic_skew_seconds':mono_skew,
             'atomic':False,'protocol':'REST-SNAPSHOT-DIAGNOSTIC'}
    with engine.db:
        engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)',(market_id,'PAIR',min(a,b),max(a,b),dumps(payload)))
    return error is None


def _snapshot(engine, client, market, *, require_both=True, clock_estimate=None, service=None, sides=None, execution_window=None):
    """Collect two books with at most two requests in flight and journal both."""
    from concurrent.futures import ThreadPoolExecutor
    def fetch(token):
        start=time.time(); mono_start=time.monotonic()
        try:
            raw=client.get_json('https://clob.polymarket.com/book',{'token_id':token})
            return start,mono_start,time.time(),time.monotonic(),raw,None
        except Exception as exc:
            return start,mono_start,time.time(),time.monotonic(),None,exc

    selected=('A','B') if sides is None else tuple(sides)
    if not selected or len(set(selected))!=len(selected) or any(side not in ('A','B') for side in selected) or (require_both and set(selected)!={'A','B'}):
        raise ValueError('invalid requested book sides')
    if execution_window is not None and (require_both or len(selected)!=1):
        raise ValueError('execution window requires one selected side')
    tokens=dict(zip(('A','B'),market['tokens']))
    books = {}
    failures=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        requests=[(side,tokens[side],pool.submit(fetch,tokens[side])) for side in selected]
        responses=[(side,token,future.result()) for side,token,future in requests]
    for side, token, (start,mono_start,receipt,mono_receipt,raw,failure) in responses:
        try:
            if failure is not None:
                raise failure
            book, error = (service.rest_book(raw,token,market['id'],start,receipt) if service else validate_book(raw, token, market['id'], start, receipt))
            mono_normalized = time.monotonic()
            if book:
                book.update(received_monotonic=mono_receipt, normalized_monotonic=mono_normalized, request_monotonic_start=mono_start)
            if book and clock_estimate is not None:
                if abs((receipt-start)-(mono_receipt-mono_start)) > .5:
                    book, error = None, 'wall_clock_jump'
                elif mono_receipt-clock_estimate['request_mono_end'] > 300:
                    book, error = None, 'clock_estimate_stale'
                else:
                    quality = check_observation(float(book['exchange_timestamp'])/1000, receipt, mono_receipt, mono_normalized, receipt, clock_estimate['offset_seconds'], clock_estimate['uncertainty_seconds'])
                    if not quality['valid']:
                        book, error = None, quality['reason']
                    else:
                        book['clock_quality']=quality
        except Exception as exc:
            # Journal each already-started request, then propagate the failure.
            book, error = None, f'{type(exc).__name__}: {exc}'
            with engine.db:
                engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)', (market['id'], side, start, receipt, dumps({'error':error})))
            failures.append(exc)
            continue
        with engine.db:
            engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)', (market['id'], side, start, receipt, dumps({'book':book, 'error':error, 'raw':raw})))
            if execution_window is not None:
                earliest=execution_window['earliest']
                if receipt < earliest or execution_window['metadata_received_at'] > start or start > receipt:
                    raise ValueError('nonmonotonic execution observation')
                payload={'book':book,'metadata_received_at':execution_window['metadata_received_at'],
                         'observation_received_at':receipt,'observation_error':error,
                         'scheduled_end':market['end'],'accepting':True}
                updated=engine.db.execute("UPDATE execution_windows SET status=?,payload=? WHERE market=? AND side=? AND earliest=? AND status='in_flight'",
                    ('observed' if book else 'invalid',dumps(payload),market['id'],side,earliest))
                if updated.rowcount!=1:
                    raise ValueError('execution window checkpoint changed')
        if book:
            books[side] = book
    if failures:
        raise failures[0]
    if require_both:
        if len(books)!=2 or not _record_pair_quality(engine,market['id'],books):
            return None
    return books


def _refresh(client, market):
    rows = client.get_json('https://gamma-api.polymarket.com/markets', {'condition_ids': market['id'], 'limit': 2})
    for row in rows:
        if str(row.get('conditionId','')).lower() == market['id'].lower():
            events = row.get('events') or []
            event = next((e for e in events if str(e.get('id')) == market['event_id']), {})
            if event.get('restricted') is None and market['event_id'].isdecimal():
                detail = client.get_json('https://gamma-api.polymarket.com/events/'+market['event_id'])
                if isinstance(detail,dict) and str(detail.get('id')) == market['event_id']:
                    event = detail
            fresh, _ = normalize_market(row, event, market['category'])
            if fresh and fresh['tokens'] == market['tokens'] and fresh['outcomes'] == market['outcomes']:
                for field in ('independence','current_market_info'):
                    if field in market: fresh[field] = market[field]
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


def _sample_open_valuation(engine, client, clock_estimate, service):
    """Refresh at most one open market, shared across portfolios, per call."""
    engine.db.execute('CREATE TABLE IF NOT EXISTS valuation_schedule (market TEXT PRIMARY KEY, last_attempt REAL NOT NULL)')
    engine.db.commit()
    row=engine.db.execute('''SELECT p.market, max(m.metadata) AS metadata, coalesce(v.last_attempt,0) AS last_attempt
        FROM positions p JOIN markets m ON m.id=p.market LEFT JOIN valuation_schedule v ON v.market=p.market
        WHERE p.settled=0 GROUP BY p.market ORDER BY last_attempt,p.market LIMIT 1''').fetchone()
    if not row:
        return False
    market=json.loads(row['metadata'])
    fresh=_refresh(client,market)
    if fresh and fresh['end']==market['end']:
        _snapshot(engine,client,fresh,require_both=False,clock_estimate=clock_estimate,service=service)
    with engine.db:
        engine.db.execute('INSERT OR REPLACE INTO valuation_schedule VALUES (?,?)',(row['market'],time.time()))
    for arm in [r['arm'] for r in engine.db.execute('SELECT DISTINCT arm FROM positions WHERE market=? AND settled=0',(row['market'],))]:
        engine.report(arm,time.time())
    return True


def _execute_group(engine, client, market_id, side, earliest, group, clock_estimate, service):
    """Use the first journaled execution quote, or reject an uncertain gap."""
    now=time.time()
    window=engine.db.execute('SELECT status,payload FROM execution_windows WHERE market=? AND side=? AND earliest=?',
                             (market_id,side,earliest)).fetchone()
    if window and window['status'] in ('in_flight','gap'):
        for row,decision in group:
            engine.reject_execution(row['id'],'execution_observation_gap_after_restart',time.time())
            engine.report(decision['arm'],time.time())
        with engine.db:
            engine.db.execute("UPDATE execution_windows SET status='gap' WHERE market=? AND side=? AND earliest=?",(market_id,side,earliest))
        return
    if window and window['status']=='observed':
        saved=json.loads(window['payload'])
        book=saved.get('book')
        if not book or saved.get('accepting') is not True:
            raise ValueError('invalid recorded execution window')
        # After a restart, recheck current acceptance without replacing the
        # first recorded quote. A timeout cannot be backdated into a fill.
        if now<=earliest+60:
            market=json.loads(engine.db.execute('SELECT metadata FROM markets WHERE id=?',(market_id,)).fetchone()[0])
            fresh=_refresh(client,market)
            if not fresh or fresh.get('accepting') is not True:
                return
            if fresh['end']!=market['end']:
                engine.admit(fresh,time.time())
            current_end=fresh['end']
        else:
            current_end=saved['scheduled_end']
        for row,decision in group:
            if decision['scheduled_end']!=saved['scheduled_end'] or decision['scheduled_end']!=current_end:
                engine.reject_execution(row['id'],'scheduled_end_changed_before_execution',time.time())
                engine.report(decision['arm'],time.time())
                continue
            result=engine.attempt(row['id'],book['book_id'],book,book['received_at'],True,
                                  min_shares=book['min_order_size'],processed_at=time.time())
            if result is not None: engine.report(decision['arm'],result['execution_processed_at'])
        return
    if window and window['status']!='invalid':
        raise ValueError('invalid execution window status')
    if now>earliest+60:
        for row,decision in group:
            engine.attempt(row['id'],'expired',None,now,False,processed_at=time.time())
            engine.report(decision['arm'],now)
        return
    market=json.loads(engine.db.execute('SELECT metadata FROM markets WHERE id=?',(market_id,)).fetchone()[0])
    fresh=_refresh(client,market)
    metadata_received=time.time()
    if not fresh or fresh.get('accepting') is not True:
        with engine.db:
            engine.db.execute('INSERT INTO observations VALUES (?,?,?,?,?)',
                (market_id,'META',now,metadata_received,dumps({'error':'execution_metadata_unavailable'})))
        return
    if fresh['end']!=market['end']:
        engine.admit(fresh,metadata_received)
    remaining=[]
    for row,decision in group:
        if decision['scheduled_end']!=fresh['end']:
            engine.reject_execution(row['id'],'scheduled_end_changed_before_execution',time.time())
            engine.report(decision['arm'],time.time())
        else:
            remaining.append((row,decision))
    if not remaining:
        return
    # Persist intent before the request. A crash before the result is journaled
    # leaves an explicit gap, which must never be replaced by a later quote.
    with engine.db:
        updated=engine.db.execute('''INSERT INTO execution_windows VALUES (?,?,?,'in_flight',?)
            ON CONFLICT(market,side,earliest) DO UPDATE SET status='in_flight',payload=excluded.payload
            WHERE execution_windows.status='invalid' ''',
            (market_id,side,earliest,dumps({'metadata_received_at':metadata_received})))
        if updated.rowcount!=1: raise ValueError('execution window checkpoint changed')
    books=_snapshot(engine,client,fresh,require_both=False,clock_estimate=clock_estimate,service=service,
                    sides=(side,),execution_window={'earliest':earliest,'metadata_received_at':metadata_received})
    if side in books:
        book=books[side]
        for row,decision in remaining:
            result=engine.attempt(row['id'],book['book_id'],book,book['received_at'],True,
                                  min_shares=book['min_order_size'],processed_at=time.time())
            if result is not None: engine.report(decision['arm'],result['execution_processed_at'])


def _report(engine, coverage, stats, path, service=None):
    portfolios = [engine.report(a, time.time()) for a in ARMS]
    decisions = [json.loads(x[0]) for x in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (ARMS[0],))]
    executions = [json.loads(x[0]) for x in engine.db.execute('SELECT payload FROM executions')]
    next_schedule=engine.db.execute("SELECT horizon,due FROM schedules WHERE status='pending' ORDER BY due LIMIT 1").fetchone()
    fingerprint=engine.db.execute('SELECT fingerprint FROM run_config LIMIT 1').fetchone()
    result = {'mode':'EM1-MIDPOINT-DIAGNOSTIC', 'coverage':coverage, 'portfolios':portfolios,
              'upcoming_decisions':engine.db.execute("SELECT count(*) FROM schedules WHERE status='pending'").fetchone()[0],
              'evaluated_decisions':len(decisions), 'model_invocations':sum('p_hat' in d for d in decisions),
              'both_side_eligibility': [d.get('candidates') for d in decisions if 'candidates' in d],
              'decision_reasons':{}, 'execution_attempts':len(executions),
              'entries':sum(bool(e.get('executed')) for e in executions), 'data_consumption':stats,
              'pending_execution_attempts':sum(1 for row in engine.db.execute('SELECT id,payload FROM decisions WHERE id NOT IN (SELECT id FROM executions)') if json.loads(row['payload']).get('accepted')),
              'configuration_fingerprint':fingerprint[0] if fingerprint else None,
              'sqlite_page_size':engine.db.execute('PRAGMA page_size').fetchone()[0],
              'sqlite_max_page_count':engine.db.execute('PRAGMA max_page_count').fetchone()[0],
              'research_start_timestamp':engine.db.execute('SELECT min(ts) FROM marks').fetchone()[0],
              'next_scheduled_horizon':dict(next_schedule) if next_schedule else None,
              'market_risk_drawdown':'unavailable: executable liquidation marks absent',
              'fee_basis':'assumed historical schedule; actual fees unverified',
              'observation_service':service.checkpoint() if service else None,
              'quality':summarize_quality(engine.db,decisions,executions),
              'warning':'Diagnostic only. Not independent financial evidence.'}
    for d in decisions:
        reason = d.get('reason'); result['decision_reasons'][reason] = result['decision_reasons'].get(reason, 0)+1
    path.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path/'portfolio_status.json', result)
    (path/'dashboard.html').write_text(render_dashboard(result))
    return result


def render_dashboard(result):
    """Standalone, escaped view of persisted state; never fill absent marks."""
    def esc(value):
        return html.escape(str(value))
    def money(value):
        return 'Unavailable' if value is None else f'${value:,.2f}'
    def percentage(value):
        return 'Unavailable' if value is None else f'{100*value:.1f}%'
    def utc_time(value):
        if value is None: return 'Unavailable'
        from datetime import datetime,timezone
        return datetime.fromtimestamp(float(value),timezone.utc).isoformat()
    rows = []
    for p in result['portfolios']:
        rows.append('<tr>' + ''.join(f'<td>{esc(v)}</td>' for v in (
            p['arm'], money(p['initial_equity']), money(p['cash']), money(p['committed']),
            p['pending_positions'], p['settled_positions'], money(p.get('realized_gross_pnl')),
            money(p.get('realized_fees_assumed')), money(p['realized_pnl']),
            money(p['cost_basis_equity']), money(p.get('theoretical_midpoint_equity')),
            money(p.get('observed_gross_liquidation_proceeds')), percentage(p.get('liquidation_valuation_coverage')), money(p['fees_assumed']),
            f"{100*p['current_capital_utilization']:.1f}%")) + '</tr>')
    coverage = result.get('coverage', {})
    reasons = result.get('decision_reasons', {})
    reason_rows = ''.join(f'<li>{esc(k)}: {esc(v)}</li>' for k, v in sorted(reasons.items())) or '<li>No decisions recorded.</li>'
    headings = ('Portfolio', 'Initial', 'Cash', 'Committed', 'Open', 'Settled', 'Realized gross P&L', 'Settled assumed fees', 'Realized net P&L', 'Cost-basis equity', 'Theoretical midpoint equity', 'Observed gross bid proceeds', 'Full bid-depth coverage', 'Total assumed fees', 'Utilization')
    quality=result.get('quality') or {}
    concentration_rows=[]
    for portfolio in result['portfolios']:
        concentration=portfolio.get('realized_profit_concentration') or {}
        event_share=(concentration.get('event') or {}).get('largest_positive_share')
        month_share=(concentration.get('month') or {}).get('largest_positive_share')
        def share(value): return 'Unavailable' if value is None else f'{100*value:.1f}%'
        concentration_rows.append('<tr>'+''.join(f'<td>{esc(value)}</td>' for value in
            (portfolio['arm'],share(event_share),share(month_share),len(portfolio.get('open_exposure_by_event',{}))))+'</tr>')
    def bars(counts):
        if not counts or not sum(counts.values()): return '<p>No observations available.</p>'
        peak=max(counts.values())
        return '<ul>'+''.join(f'<li>{esc(k)}: {esc(v)} <span style="display:inline-block;background:#285f9e;height:.7em;width:{100*v/peak:.1f}px"></span></li>' for k,v in counts.items())+'</ul>'
    side_counts=quality.get('side_eligibility',{})
    pair_skews=quality.get('pair_wall_skews_seconds',[])
    pair_summary=(f'{len(pair_skews)} pairs; maximum wall-clock receipt skew {max(pair_skews):.3f} s'
                  if pair_skews else 'No paired receipt measurements')
    spreads=quality.get('spreads',[])
    spread_bins={'under 2 cents':sum(0<=x<.02 for x in spreads), '2 to 5 cents':sum(.02<=x<.05 for x in spreads),
                 '5 to 10 cents':sum(.05<=x<.1 for x in spreads), '10 cents or more':sum(x>=.1 for x in spreads)} if spreads else {}
    def delay_bins(delays):
        return {'under 5 seconds':sum(0<=x<5 for x in delays),'5 to 15 seconds':sum(5<=x<15 for x in delays),
                '15 to 30 seconds':sum(15<=x<30 for x in delays),'30 seconds or more':sum(x>=30 for x in delays),
                'invalid negative delay':sum(x<0 for x in delays)} if delays else {}
    colors=('#285f9e','#d66a24','#329164','#994f98','#997221','#487b81')
    def chart(field, label):
        series=[(p.get('arm',''),p.get('history',[])) for p in result['portfolios'] if len(p.get('history',[]))>=2]
        if field=='cost_basis_drawdown':
            transformed=[]
            for arm,history in series:
                peak=0.;items=[]
                for point in history:
                    peak=max(peak,float(point['equity']))
                    items.append({**point,'cost_basis_drawdown':1-float(point['equity'])/peak if peak>0 else 0})
                transformed.append((arm,items))
            series=transformed
        points=[point for _,history in series for point in history]
        if not points: return '<p>No time series available yet.</p>'
        lo=min(float(x[field]) for x in points); hi=max(float(x[field]) for x in points)
        t0=min(float(x['timestamp']) for x in points); t1=max(float(x['timestamp']) for x in points)
        if t1<=t0: return '<p>More distinct timestamps are needed.</p>'
        span=hi-lo or 1.
        lines=[]; legend=[]
        for i,(arm,history) in enumerate(series):
            coords=' '.join(f"{10+740*(float(x['timestamp'])-t0)/(t1-t0):.2f},{180-160*(float(x[field])-lo)/span:.2f}" for x in history)
            lines.append(f'<polyline fill="none" stroke="{colors[i%len(colors)]}" stroke-width="2" points="{coords}"/>')
            legend.append(f'<span style="color:{colors[i%len(colors)]}">{esc(arm)}</span>')
        return '<svg viewBox="0 0 760 190" role="img" aria-label="'+esc(label)+'">'+''.join(lines)+'</svg><p>'+ ' · '.join(legend) + f' · range {lo:.2f} to {hi:.2f}</p>'
    def period_chart(kind,limit):
        from appl.reporting.financial import calendar_returns
        data=[]
        for p in result['portfolios']:
            history=p.get('history',[])
            if len(history)<2: continue
            _,periods=calendar_returns([float(x['timestamp']) for x in history],[float(x['equity']) for x in history])
            data.append((p['arm'],periods[kind]))
        keys=sorted({k for _,periods in data for k in periods})[-limit:]
        if not keys: return '<p>No accounting periods available yet.</p>'
        vals=[abs(periods[k]['net_pnl']) for _,periods in data for k in keys if k in periods]
        scale=max(vals,default=0) or 1.
        width=740/max(1,len(keys)); bar_width=max(1,width/max(1,len(data)))
        rects=[]
        for i,(_,periods) in enumerate(data):
            for j,key in enumerate(keys):
                if key not in periods: continue
                val=periods[key]['net_pnl'];h=70*abs(val)/scale;y=90-h if val>=0 else 90
                rects.append(f'<rect x="{10+j*width+i*bar_width:.2f}" y="{y:.2f}" width="{bar_width:.2f}" height="{h:.2f}" fill="{colors[i%len(colors)]}"><title>{esc(key)}: {val:.2f}</title></rect>')
        return '<svg viewBox="0 0 760 180" role="img" aria-label="'+esc(kind)+' cost-basis P&amp;L">' + ''.join(rects) + '</svg><p>Cost-basis changes; first and last periods may be partial.</p>'
    upcoming=result.get('next_scheduled_horizon')
    next_horizon=(f"{upcoming['horizon']} at {utc_time(upcoming['due'])}" if upcoming else 'None scheduled')
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>EM1 research dashboard</title><style>body{font:16px system-ui;margin:2rem auto;max-width:1200px;padding:0 1rem;color:#18212b}'
        'svg{width:100%;max-width:760px;background:#f3f6fa}table{border-collapse:collapse;width:100%;font-size:.9rem}th,td{padding:.6rem;border-bottom:1px solid #ddd;text-align:right}'
        'th:first-child,td:first-child{text-align:left}.notice{padding:1rem;background:#fff3cf}.scroll{overflow-x:auto}h2{margin-top:2rem}</style>'
        '<h1>EM1 research dashboard</h1><p class="notice">Diagnostic only. Assumed fees. Cost-basis equity is not market value; theoretical midpoint equity is not executable. Observed gross bid proceeds may cover only part of a position and exclude liquidation fees. Net liquidation value and market-risk drawdown are unavailable.</p>'
        f"<p>Mode: {esc(result['mode'])} · Model invocations: {esc(result['model_invocations'])} · "
        f"Execution attempts: {esc(result['execution_attempts'])} · Pending horizons: {esc(result['upcoming_decisions'])}</p>"
        f"<p>Configuration fingerprint: {esc(result.get('configuration_fingerprint') or 'Unavailable')} · Research start: {esc(utc_time(result.get('research_start_timestamp')))} · Next horizon: {esc(next_horizon)}</p>"
        '<h2>Portfolio comparison</h2><div class="scroll"><table><thead><tr>' + ''.join(f'<th>{esc(x)}</th>' for x in headings) +
        '</tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>'
        '<h2>Cost-basis equity</h2>' + chart('equity','Cost-basis equity by portfolio') +
        '<h2>Realized profit</h2>' + chart('realized_pnl','Realized profit by portfolio') +
        '<h2>Daily cost-basis P&amp;L</h2>' + period_chart('daily',30) +
        '<h2>Monthly cost-basis P&amp;L</h2>' + period_chart('monthly',12) +
        '<h2>Cost-basis drawdown (not market-risk drawdown)</h2>' + chart('cost_basis_drawdown','Cost-basis drawdown by portfolio') +
        '<h2>Cash and committed capital</h2>' + chart('cash','Available cash by portfolio') + chart('committed','Committed capital by portfolio') +
        '<h2>Concentration and exposure</h2><p>Largest share of positive net group P&amp;L among settled positions; losses and pending positions are not counted as profit.</p>' +
        '<div class="table"><table><thead><tr><th>Portfolio</th><th>Largest event share</th><th>Largest month share</th><th>Open events</th></tr></thead><tbody>' + ''.join(concentration_rows) + '</tbody></table></div>' +
        f"<h2>Data quality</h2><p>Pages requested: {esc(coverage.get('pages_requested', 'Unavailable'))} · "
        f"Market rows returned: {esc(coverage.get('markets_returned', 'Unavailable'))} · "
        f"Admitted markets: {esc(coverage.get('admitted', 'Unavailable'))}</p>"
        '<h2>Decision reasons</h2><ul>' + reason_rows + '</ul>' +
        '<h2>A/B eligibility</h2>' + bars(side_counts) +
        '<h2>Observed spreads</h2>' + bars(spread_bins) +
        '<h2>Quote receipt delays after configured latency</h2>' + bars(delay_bins(quality.get('execution_delays_seconds',[]))) +
        '<h2>Execution processing delays after configured latency</h2>' + bars(delay_bins(quality.get('execution_processing_delays_seconds',[]))) +
        f"<h2>Observation quality</h2><p>Recorded observations: {esc(quality.get('observations','Unavailable'))} · Valid books: {esc(quality.get('valid_books','Unavailable'))} · Latest receipt (Unix seconds): {esc(quality.get('latest_observation','Unavailable'))}</p>" +
        '<p>'+esc(pair_summary)+'; REST pairs are not atomic.</p>' +
        '<h3>Observation errors</h3>' + bars(quality.get('errors',{})) +
        '<h2>Evidence gaps</h2><p>Independent sampling, original reference equivalence, current fees, public settlement and executable liquidation marks remain unverified. No graph is shown when the necessary observations are absent.</p></html>')


def run(cfg, args):
    if args.minutes <= 0 or args.max_markets <= 0 or args.max_mb <= 0:
        raise ValueError('minutes, max-markets and max-mb must be positive')
    access_scope_hash=require_diagnostic_access(cfg)
    model_check=verify_frozen_model(cfg.path('experiments').parent)
    if not model_check['passed']:
        raise ValueError('frozen model verification failed: '+', '.join(model_check['errors']))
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
    try:
        manifest = json.loads(cfg.path('experiments', 'manifests', 'frozen_v3_candidates.json').read_text())
        state = manifest['body']['entry_model']
        # Bind persisted state to behavior, including uncommitted edits. Existing
        # databases made with the older, narrower fingerprint must not resume silently.
        source_root = Path(__file__).resolve().parents[1]
        code_paths = ('em1_paper/engine.py', 'em1_paper/orchestrator.py', 'em1_paper/public.py',
                      'v4_em1/execution.py', 'entry_models/em1.py', 'entry_models/pricing.py', 'statistics/core.py',
                      'ingestion/http.py', 'ingestion/rpc.py', 'ingestion/storage.py', 'em1_paper/settlement.py', 'em1_paper/valuation.py', 'em1_paper/clock_quality.py', 'em1_paper/independence.py', 'em1_paper/market_metadata.py', 'em1_paper/observation_service.py', 'em1_paper/quality.py', 'em1_paper/accounting_audit.py', 'em1_paper/access.py', 'em1_paper/readiness.py', 'ingestion/ws.py', 'v31/stream.py', 'reporting/financial.py')
        code_hashes = {name: hashlib.sha256((source_root/name).read_bytes()).hexdigest() for name in code_paths}
        import sys, platform
        from importlib.metadata import version, PackageNotFoundError
        runtime_versions = {'python':sys.version.split()[0], 'platform':platform.system(), 'machine':platform.machine()}
        for package in ('polars','numpy','scipy','httpx','PyYAML','websockets'):
            try: runtime_versions[package]=version(package)
            except PackageNotFoundError: runtime_versions[package]='unavailable'
        prior_paths = [cfg.path('data','processed',name,'markets.parquet') for name in ('priceset','priceset_a2')]
        existing_prior_paths = [p for p in prior_paths if p.is_file()]
        token_paths = [cfg.path('data','prospective','tokens_run1.json')]
        existing_token_paths = [p for p in token_paths if p.is_file()]
        prior_manifests=[]
        if existing_prior_paths:
            prior_manifests.append(from_market_metadata(existing_prior_paths,decision_cutoff=1790812800))
        if existing_token_paths:
            prior_manifests.append(from_token_manifests(existing_token_paths))
        prior_sources = [(Path(name).parent.name,digest) for manifest in prior_manifests for name,digest in manifest.sources]
        fingerprint = hashlib.sha256(dumps({'version': 2, 'model':state, 'mode':args.mode,
            'protocol':'rest-midpoint-v1', 'immediate':args.immediate_diagnostic,
            'max_markets':args.max_markets, 'horizons':HORIZONS, 'rates':RATES,
            'arms':ARMS, 'allocation':'10 pre-fee; cash and recorded depth limited',
            'event_cap':50, 'execution_wait_seconds':60, 'predecision_window_seconds':PREFETCH_SECONDS, 'ctf_settlement':getattr(args,'ctf_settlement',False), 'clock_check':getattr(args,'clock_check',False), 'verify_market_info':getattr(args,'verify_market_info',False), 'prior_identity_sources':prior_sources, 'diagnostic_access_scope_hash':access_scope_hash, 'runtime_versions':runtime_versions, 'code_sha256':code_hashes}).encode()).hexdigest()
        if args.resume:
            import sqlite3
            from urllib.parse import quote
            uri='file:'+quote(str(path.resolve()))+'?mode=ro'
            readonly=sqlite3.connect(uri,uri=True)
            try:
                saved=readonly.execute('SELECT fingerprint FROM run_config').fetchone()
            except sqlite3.DatabaseError as exc:
                raise ValueError('missing or invalid database fingerprint') from exc
            finally:
                readonly.close()
            if not saved or saved[0] != fingerprint:
                raise ValueError('incompatible database fingerprint')
            from appl.em1_paper.accounting_audit import inspect_accounting
            audit=inspect_accounting(path)
            if not audit['passed']:
                raise ValueError('persisted accounting audit failed: '+', '.join(sorted(audit['errors'])))
        engine = Engine(path, Bundle.from_state(state), strict_observations=True)
    except BaseException:
        fcntl.flock(lock,fcntl.LOCK_UN); lock.close()
        raise
    ledger = None
    client = None
    rpc = None
    reservation = None
    coverage = {}
    service = ObservationService()
    try:
        ledger = DownloadLedger(cfg.path('data','download_ledger.json'))
        engine.db.executescript('CREATE TABLE IF NOT EXISTS run_config (fingerprint TEXT NOT NULL); CREATE TABLE IF NOT EXISTS observations (market TEXT, side TEXT, started REAL, received REAL, payload TEXT); CREATE TABLE IF NOT EXISTS discovery_runs (payload TEXT NOT NULL); CREATE TABLE IF NOT EXISTS resolution_checks (market TEXT, started REAL, received REAL, payload TEXT); CREATE TABLE IF NOT EXISTS decision_inputs (market TEXT NOT NULL, horizon TEXT NOT NULL, due REAL NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(market,horizon,due)); CREATE TABLE IF NOT EXISTS execution_windows (market TEXT NOT NULL, side TEXT NOT NULL, earliest REAL NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(market,side,earliest)); CREATE TABLE IF NOT EXISTS run_faults (observed REAL NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL);')
        engine.db.execute('CREATE INDEX IF NOT EXISTS observations_identity_time ON observations(market,side,received)')
        engine.db.execute('CREATE INDEX IF NOT EXISTS observations_market_time ON observations(market,received)')
        engine.db.execute('CREATE TABLE IF NOT EXISTS discovery_rotation (id INTEGER PRIMARY KEY CHECK(id=1), next_index INTEGER NOT NULL)')
        engine.db.execute('INSERT OR IGNORE INTO discovery_rotation VALUES (1,1)')
        engine.db.commit()
        old = engine.db.execute('SELECT fingerprint FROM run_config').fetchone()
        if old and old[0] != fingerprint:
            raise ValueError('incompatible database fingerprint')
        if not old:
            engine.db.execute('INSERT INTO run_config VALUES (?)', (fingerprint,)); engine.db.commit()
        # Preserve an initial capital mark before discovery or any acquisition.
        for arm in ARMS:
            if not engine.db.execute('SELECT 1 FROM marks WHERE arm=? LIMIT 1', (arm,)).fetchone():
                engine.report(arm, time.time())
        allowance = min(int(args.max_mb*1e6), ledger.remaining(cfg.budgets.max_download_gb))
        if allowance <= 0:
            raise RuntimeError('project download budget exhausted')
        _cap_sqlite_growth(engine,cfg.path('data').parent,cfg.budgets.max_storage_gb,reserve_bytes=allowance*2)
        reservation = ledger.reserve('EM1 paper diagnostic reservation',allowance,cfg.budgets.max_download_gb)
        rpc_allowance = min(1_000_000, allowance//4) if getattr(args,'ctf_settlement',False) else 0
        if getattr(args,'ctf_settlement',False) and rpc_allowance <= 16384:
            raise ValueError('run budget too small for CTF observation')
        # Keep room inside the run reservation for two decoded chunks that may
        # already be in flight when parallel HTTP requests reach their cap.
        http_allowance=allowance-rpc_allowance-2*16384
        if http_allowance <= 0:
            raise ValueError('run budget too small for bounded concurrent HTTP')
        client = ReadOnlyClient(2, max_retries=0, max_download_bytes=http_allowance,max_concurrent_bodies=2)
        if rpc_allowance:
            rpc = RpcClient(requests_per_second=2, max_download_bytes=rpc_allowance-16384)
            initialize_shared_ctf_scan(engine, rpc)
        print('EM1 midpoint diagnostic: experimental, not confirmatory; CTF settlement '+('enabled for supported binary markets.' if rpc else 'disabled.'), flush=True)
        start = time.time(); deadline = time.monotonic() + args.minutes*60
        clock_estimate = None
        if getattr(args,'clock_check',False):
            clock_estimate = measure_server_time(client,time)
            engine.db.execute('CREATE TABLE IF NOT EXISTS clock_checks (payload TEXT NOT NULL)')
            with engine.db: engine.db.execute('INSERT INTO clock_checks VALUES (?)',(dumps(clock_estimate),))
        next_clock_check = time.monotonic()+240
        independence = lambda market, ts: screen(market, ts, prior_manifests)
        markets, coverage = discover_keyset(client, engine, start, max_pages=1, page_size=min(args.max_markets, 100), independence=independence, verify_market_info=getattr(args,'verify_market_info',False),clock=time.time)
        with engine.db:
            engine.db.execute('INSERT INTO discovery_runs VALUES (?)', (dumps(coverage),))
        _check_settlements(engine, client, time.time())
        next_resolution_check = time.time() + 60
        next_storage_check = time.monotonic() + 60
        next_ctf_check = time.monotonic() + 60
        next_valuation = time.monotonic() + 15
        next_discovery = time.monotonic() + 300
        # An immediate invocation is explicitly engineering-only, never a genuine scheduled horizon.
        if args.immediate_diagnostic and markets:
            market = _refresh(client, markets[0])
            if market:
                books = _snapshot(engine, client, market, clock_estimate=clock_estimate, service=service)
                if books:
                    due = time.time()
                    with engine.db:
                        engine.db.execute("INSERT OR IGNORE INTO schedules VALUES (?,?,?,?,?,'pending')", (market['id'], 'diagnostic:1h', due, market['end'], due))
                    a = books['A']; midpoint=(max(p for p,_ in a['bids'])+min(p for p,_ in a['asks']))/2
                    reference={'value':midpoint,'source':'REST side A midpoint','convention':'midpoint_diagnostic','timestamp':a['received_at'],'received_at':a['received_at']}
                    engine.evaluate(market['id'],'diagnostic:1h',due,reference,books,True,diagnostic=True)
        while time.monotonic() < deadline:
            now=time.time()
            if time.monotonic() >= next_storage_check:
                _cap_sqlite_growth(engine,cfg.path('data').parent,cfg.budgets.max_storage_gb,reserve_bytes=allowance*2)
                next_storage_check = time.monotonic()+60
            if clock_estimate is not None and time.monotonic() >= next_clock_check:
                next_estimate = measure_server_time(client,time)
                next_estimate['continuity'] = compare_clock_samples(clock_estimate,next_estimate)
                clock_estimate = next_estimate
                with engine.db: engine.db.execute('INSERT INTO clock_checks VALUES (?)',(dumps(clock_estimate),))
                next_clock_check = time.monotonic()+240
            if time.monotonic() >= next_discovery:
                rotation=(None,)+CATEGORY_DISCOVERY_TAGS
                index=engine.db.execute('SELECT next_index FROM discovery_rotation WHERE id=1').fetchone()[0]
                if not isinstance(index,int) or not 0 <= index < len(rotation):
                    raise ValueError('invalid discovery rotation checkpoint')
                fresh_markets, coverage = discover_keyset(client, engine, now, max_pages=1, page_size=min(args.max_markets, 100), independence=independence, verify_market_info=getattr(args,'verify_market_info',False),tag_slug=rotation[index],clock=time.time)
                with engine.db:
                    engine.db.execute('INSERT INTO discovery_runs VALUES (?)', (dumps(coverage),))
                    engine.db.execute('UPDATE discovery_rotation SET next_index=? WHERE id=1',((index+1)%len(rotation),))
                known = {m['id'] for m in markets}
                for candidate in fresh_markets:
                    prior = engine.db.execute('SELECT metadata FROM markets WHERE id=?', (candidate['id'],)).fetchone()
                    if not prior or json.loads(prior['metadata']) != candidate:
                        engine.admit(candidate, time.time())
                    if candidate['id'] not in known:
                        markets.append(candidate)
                        known.add(candidate['id'])
                next_discovery = time.monotonic() + 300
            if rpc and time.monotonic() >= next_ctf_check:
                ctf_result = poll_shared_ctf_scan(engine, rpc, client, time.time, max_windows=4)
                if ctf_result['positions_settled']:
                    for arm in ARMS: engine.report(arm, time.time())
                next_ctf_check = time.monotonic() + 60
            if now >= next_resolution_check:
                _check_settlements(engine, client, now)
                next_resolution_check = time.time() + 60
            pending=engine.db.execute("SELECT * FROM schedules WHERE status='pending' ORDER BY due,market,horizon").fetchall()
            acquisitions_this_cycle = 0
            for schedule in pending:
                now = time.time()
                stored = engine.db.execute('SELECT payload FROM decision_inputs WHERE market=? AND horizon=? AND due=?',
                    (schedule['market'],schedule['horizon'],schedule['due'])).fetchone()
                if now >= schedule['due']:
                    if stored:
                        data=json.loads(stored['payload'])
                        engine.evaluate(schedule['market'],schedule['horizon'],now,data['reference'],data['books'],True,diagnostic=True)
                    else:
                        engine.evaluate(schedule['market'],schedule['horizon'],now,None,{},False,diagnostic=True,missed=True)
                    continue
                if stored or schedule['due']-now > PREFETCH_SECONDS or acquisitions_this_cycle >= 3:
                    continue
                acquisitions_this_cycle += 1
                market=json.loads(engine.db.execute('SELECT metadata FROM markets WHERE id=?',(schedule['market'],)).fetchone()[0])
                fresh=_refresh(client,market)
                if not fresh or fresh['end'] != schedule['end']:
                    if fresh: engine.admit(fresh,time.time())
                    continue
                books=_snapshot(engine,client,fresh,clock_estimate=clock_estimate,service=service)
                if books and max(b['received_at'] for b in books.values()) <= schedule['due']:
                    a=books['A']; mid=(max(p for p,_ in a['bids'])+min(p for p,_ in a['asks']))/2
                    reference={'value':mid,'source':'REST side A midpoint','convention':'midpoint_diagnostic',
                               'timestamp':a['received_at'],'received_at':a['received_at']}
                    with engine.db:
                        engine.db.execute('INSERT OR IGNORE INTO decision_inputs VALUES (?,?,?,?)',
                            (schedule['market'],schedule['horizon'],schedule['due'],dumps({'reference':reference,'books':books})))
            rows=engine.db.execute('SELECT id,payload FROM decisions WHERE id NOT IN (SELECT id FROM executions)').fetchall()
            # A single observation is shared among the counterfactual portfolios
            # in the same market, side and latency window. Liquidity remains per arm.
            groups = {}
            for row in rows:
                d = json.loads(row['payload'])
                if d['accepted'] and time.time() >= d['earliest_exec_ts']:
                    groups.setdefault((d['market'], d['side'], d['earliest_exec_ts']), []).append((row, d))
            for (market_id, side, earliest), group in groups.items():
                _execute_group(engine,client,market_id,side,earliest,group,clock_estimate,service)
            if time.monotonic() >= next_valuation:
                now=time.time()
                urgent_horizon=engine.db.execute("SELECT 1 FROM schedules WHERE status='pending' AND due<=? LIMIT 1",(now+PREFETCH_SECONDS,)).fetchone()
                pending_executions=(json.loads(row['payload']) for row in engine.db.execute(
                    'SELECT d.payload FROM decisions d LEFT JOIN executions e ON e.id=d.id WHERE e.id IS NULL'))
                urgent_execution=any(d.get('accepted') and d.get('earliest_exec_ts',float('inf'))<=now+30 for d in pending_executions)
                if not urgent_horizon and not urgent_execution:
                    _sample_open_valuation(engine,client,clock_estimate,service)
                    next_valuation=time.monotonic()+15
                else:
                    next_valuation=time.monotonic()+5
            if acquisitions_this_cycle < 3:
                time.sleep(min(1,max(0,deadline-time.monotonic())))
        result=_report(engine, coverage, client.stats(), cfg.path('reports','em1_operational'),service)
        print(json.dumps(result,sort_keys=True),flush=True)
        return 0
    except BaseException as exc:
        # Record the interruption/failure without pretending the operation succeeded.
        try:
            with engine.db:
                engine.db.execute('INSERT INTO run_faults VALUES (?,?,?)',
                    (time.time(),type(exc).__name__,str(exc)[:500]))
        except Exception:
            pass
        raise
    finally:
        actual_bytes = (rpc.bytes_downloaded if rpc else 0) + (client.bytes_downloaded if client else 0)
        try:
            if reservation:
                ledger.finalize_reservation(reservation,actual_bytes)
        finally:
            if rpc: rpc.close()
            if client: client.close()
            engine.close()
            fcntl.flock(lock,fcntl.LOCK_UN); lock.close()
