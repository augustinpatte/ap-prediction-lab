"""Freeze the outcome-free journal, fetch the sample's outcomes, score everything exactly as VIKE-EXP-1 states.

Order enforced by files: journal -> settlements -> evaluation. Committed outputs hold aggregates only.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
from datetime import date, datetime, timezone

import numpy as np
import polars as pl

from ..calibration.stats import ratio_summary
from ..config import Config
from ..em2 import model as EM
from ..em2.evaluate import holm
from ..validation import vike_outcomes
from . import REPORTS, ROOT, STATE, books, culture, dataset, economics, models, sample, weather
from .client import Stop, Vike, day_ms

JOURNAL = ROOT / vike_outcomes.JOURNAL
TABLE = STATE / 'decisions.parquet'
SEED, B = 20261208, 2000
FROZEN_MODELS = ('W1', 'C1', 'EM1', 'EM2-MF-0')


def registry(entry: dict) -> None:
    """Every run is appended; nothing is ever removed."""
    with (ROOT / 'experiments/results/registry.jsonl').open('a') as f:
        f.write(json.dumps({'run': 'vike_exp_1', 'utc': datetime.now(timezone.utc).isoformat(), **clean(entry)}, sort_keys=True) + '\n')


def clean(x):
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return None if not np.isfinite(x) else float(x)
    if isinstance(x, (np.integer,)):
        return int(x)
    return x


def dump(name: str, value) -> None:
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / name).write_text(json.dumps(clean(value), indent=1, sort_keys=True) + '\n')


def digest(value) -> str:
    return hashlib.sha256(json.dumps(clean(value), sort_keys=True).encode()).hexdigest()


def decisions() -> tuple[pl.DataFrame, dict]:
    """The outcome-free decision table with every fixed prediction."""
    parts, info = [], {}
    wx, info['weather_sample'] = sample.weather()
    frame, info['weather_quotes'] = dataset.build(wx)
    info['weather_coverage'] = dataset.coverage(frame)
    parts.append(frame)
    cu, info['culture_sample'] = culture.sample()
    if cu.height:
        frame, info['culture_quotes'] = dataset.build(cu)
        if frame.height:
            info['culture_coverage'] = dataset.coverage(frame)
            parts.append(frame)
    table = pl.concat(parts, how='diagonal_relaxed').sort(['t', 'study', 'cid'])
    table, info['weather_model'] = models.add_weather(table)
    return models.add_fixed(table), info


def journal_record(table: pl.DataFrame) -> dict:
    keys = ['cid', 't', 'p', 'bid', 'ask', 'x_ts', 'x_bid', 'x_ask'] + [f'p:{m}' for m in FROZEN_MODELS]
    scored = table.filter(models.scored(table))
    return {'rows': table.height, 'scored_rows': scored.height, 'table_sha256': digest(table.select(keys).rows()),
            'signals': {m: {'n': len(s), 'sha256': digest(s)} for m in FROZEN_MODELS for s in [economics.signals(scored, m)]}}


def freeze() -> dict:
    table, info = decisions()
    record = journal_record(table)
    if JOURNAL.exists():
        old = json.loads(JOURNAL.read_text())
        if old['table_sha256'] != record['table_sha256']:
            raise SystemExit('a frozen journal exists and the decision table differs; refusing to overwrite')
        return {'status': 'journal reproduced'} | record
    record |= {'written_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
               'registration_sha256': hashlib.sha256((REPORTS / 'sampling_registration.yaml').read_bytes()).hexdigest()}
    JOURNAL.write_text(json.dumps(record, indent=1, sort_keys=True) + '\n')
    table.write_parquet(TABLE)
    dump('historical_coverage.json', info)
    return {'status': 'journal frozen before any outcome'} | record


def prefix_groups(slugs: list, min_len: int = 14) -> list:
    """[(slug prefix, number of sample slugs)] so that sibling markets cost one request. Never shorter than min_len characters."""
    groups: list = []
    for slug in sorted(slugs):
        if groups:
            shared = os.path.commonprefix([groups[-1][0], slug])
            if len(shared) >= min_len:
                groups[-1] = (shared, groups[-1][1] + 1)
                continue
        groups.append((slug[:100], 1))
    return groups


def sealed_ids(vike: Vike) -> set:
    return {json.loads(x)['condition_id'] for x in vike.sealed.read_text().splitlines()} if vike.sealed.exists() else set()


def settle(progress=print) -> dict:
    """Outcomes of the journaled conditions only. Weather: the temperature prefix; culture: sibling prefixes of scored markets,
    then one request for any that the prefix window did not return."""
    if not JOURNAL.exists():
        raise SystemExit('freeze first')
    table = pl.read_parquet(TABLE)
    vike = Vike('campaign')
    done = {'weather_requests': 0, 'culture_requests': 0, 'stopped': None}
    wx = set(table.filter(pl.col('study') == 'weather')['cid'].str.to_lowercase().to_list())
    cu = table.filter((pl.col('study') == 'culture') & models.scored(table)).unique('cid')
    cu_ids = set(cu['cid'].str.to_lowercase().to_list())

    def bulk(label, prefix, first, last, cids, counter):
        cursor = None
        while True:
            params = {'slug_prefix': prefix, 'from_ms': day_ms(first), 'to_ms': day_ms(last), 'limit': 5000} | ({'cursor': cursor} if cursor else {})
            page = vike.get(label, '/v1/polymarket/settlements/bulk', params, outcome_cids=cids)
            done[counter] += 1
            if not page.get('has_more'):
                return
            cursor = page['next_cursor']
    try:
        bulk('settlements weather', 'highest-temperature-in-', date(2026, 11, 19), date(2026, 12, 8), wx, 'weather_requests')
        recent = cu.filter(pl.col('end_ts') >= day_ms(date(2026, 11, 18)) // 1000)
        for prefix, _ in prefix_groups(recent['slug'].to_list()):
            bulk('settlements culture', prefix, date(2026, 11, 16), date(2026, 12, 8), cu_ids, 'culture_requests')
        for cid in sorted(cu_ids - sealed_ids(vike)):
            vike.get('settlement culture', f'/v1/polymarket/settlements/{cid}', outcome_cids={cid})
            done['culture_requests'] += 1
    except Stop as exc:
        done['stopped'] = str(exc)
    have = sealed_ids(vike)
    done |= {'weather_outcomes': len(wx & have), 'weather_conditions': len(wx), 'culture_outcomes': len(cu_ids & have), 'culture_conditions': len(cu_ids)}
    progress(done)
    return done


def verify_onchain(extra: int = 150, progress=print) -> dict:
    """Finalized ConditionResolution log and receipt for every held condition plus a hash-ordered sample of the others."""
    from ..ingestion.rpc import RpcClient
    from ..multi_strategy import settlement as S
    table = pl.read_parquet(TABLE)
    sealed = {}
    for line in (STATE / 'sealed_outcomes.jsonl').read_text().splitlines():
        r = json.loads(line)
        sealed[r['condition_id']] = r
    tokens = {r['cid'].lower(): [r['token_a'], r['token_b']] for r in table.iter_rows(named=True)}
    held = set()
    scored = table.filter(models.scored(table))
    for m in FROZEN_MODELS:
        held |= {s['cid'].lower() for s in economics.signals(scored, m) if s['status'] == 'fillable'}
    others = sorted((c for c in sealed if c in tokens and c not in held), key=lambda c: hashlib.sha256(f'verify:{c}'.encode()).hexdigest())
    order = sorted(held & set(sealed)) + others[:extra]
    cache = S.ProofCache(STATE / 'proofs.jsonl')
    rpc = RpcClient(max_download_bytes=150_000_000)
    counts = collections.Counter()
    try:
        latest = int(rpc.call('eth_blockNumber'), 16)
        for n, cid in enumerate(order):
            rec = cache.get(cid, tokens[cid])
            if rec is None:
                hint = [sealed[cid] | {'condition_id': cid}]
                try:
                    rec = S.fetch_record(cid, tokens[cid], vike_get=None, rpc=rpc, latest_block=latest, stored_hint=hint)
                except RuntimeError as exc:
                    counts['stopped'] += 1
                    progress(f'chain read stopped: {exc}')
                    break
                cache.store(rec)
            counts[rec['status']] += 1
            if (n + 1) % 100 == 0:
                progress(f'{n + 1}/{len(order)} conditions: {dict(counts)}')
    finally:
        rpc.close()
    out = {'requested': len(order), 'held_conditions': len(held), 'result': dict(counts), 'rpc_requests': rpc.requests_made}
    dump('settlement_verification.json', out)
    return out


# --- scoring -----------------------------------------------------------------------------------------------------------------
def losses(p, y):
    p = np.clip(p, 0.001, 0.999)
    return {'log_loss': -(y * np.log(p) + (1 - y) * np.log(1 - p)), 'brier': (p - y) ** 2}


def paired(d: pl.DataFrame, model: str, base: str = 'p', equal_event: bool = False) -> dict:
    """Loss of `model` minus loss of `base` on rows where both exist (negative favours the model)."""
    pm, pb = models.column(d, f'p:{model}'), models.column(d, base)
    ok = np.isfinite(pm) & np.isfinite(pb) & np.isfinite(models.column(d, 'y'))
    if not ok.any():
        return {'rows': 0, 'events': 0}
    s = d.filter(pl.Series(ok))
    y = models.column(s, 'y')
    w = models.weights(s)
    if equal_event:
        w = s.select((1.0 / pl.len().over('event_id')).alias('w'))['w'].to_numpy()
    events, t = s['event_id'].to_numpy(), s['t'].to_numpy()
    days = np.unique(t)
    first_half = np.isin(t, days[:len(days) // 2])
    out = {'rows': int(ok.sum()), 'events': int(len(np.unique(events))), 'decision_dates': int(len(days))}
    lm, lb = losses(pm[ok], y), losses(pb[ok], y)
    for metric in ('log_loss', 'brier'):
        diff = lm[metric] - lb[metric]
        r = ratio_summary(diff, w, events, B, SEED)
        block = ratio_summary(diff, w, t, B, SEED)
        out[metric] = {'model': float(np.sum(w * lm[metric]) / w.sum()), 'base': float(np.sum(w * lb[metric]) / w.sum()),
                       'difference': r['est'], 'lo': r['lo'], 'hi': r['hi'], 'p': r['p'],
                       'date_blocks': {'n': block['n_clusters'], 'lo': block['lo'], 'hi': block['hi'], 'p': block['p']},
                       'halves': [float(np.sum(w[h] * diff[h]) / w[h].sum()) if h.any() else None for h in (first_half, ~first_half)]}
    return out


def calibration(d: pl.DataFrame, col: str) -> dict:
    p, y = models.column(d, col), models.column(d, 'y')
    ok = np.isfinite(p) & np.isfinite(y)
    if ok.sum() < 50:
        return {'rows': int(ok.sum())}
    s = d.filter(pl.Series(ok))
    x = models.lg(p[ok])
    Z = np.column_stack([np.ones_like(x), x])
    w, lam, zero = models.weights(s), np.array([1e-9, 1e-9]), np.zeros(len(x))
    beta = EM.newton(Z, zero, y[ok], w, lam)
    cov = EM.sandwich(Z, zero, y[ok], w, lam, beta, s['event_id'].to_numpy())
    regions = []
    for lo, hi in ((0, .05), (.05, .15), (.15, .35), (.35, .65), (.65, .85), (.85, .95), (.95, 1.001)):
        m = (p[ok] >= lo) & (p[ok] < hi)
        if m.any():
            regions.append({'from': lo, 'to': min(hi, 1.0), 'rows': int(m.sum()), 'predicted': float(np.average(p[ok][m], weights=w[m])),
                            'observed': float(np.average(y[ok][m], weights=w[m]))})
    return {'rows': int(ok.sum()), 'intercept': beta[0], 'intercept_se': float(np.sqrt(cov[0, 0])), 'slope': beta[1],
            'slope_se': float(np.sqrt(cov[1, 1])), 'regions': regions}


def with_outcomes() -> tuple[pl.DataFrame, dict]:
    table = pl.read_parquet(TABLE)
    out = vike_outcomes.load(Config(ROOT))
    joined = table.with_columns(pl.col('cid').str.to_lowercase().alias('cid_lower')).join(out, on='cid_lower', how='left')
    wrong = joined.filter(pl.col('y').is_not_null() & (pl.col('first_token') != pl.col('token_a'))).height
    if wrong:
        raise SystemExit(f'{wrong} rows: the settlement token order differs from the listing token order')
    return joined, {'rows': joined.height, 'rows_with_outcome': int(joined['y'].is_not_null().sum())}


def corrected_observations(table: pl.DataFrame, outcomes: dict) -> dict:
    """POST-HOC (amendment A3): the same W1, W2 and diagnostics with the scheduled half-hourly reports included."""
    fixed, _ = models.add_weather(table.filter(pl.col('study') == 'weather').drop('p:W1', 'se:W1'), corrected=True)
    scored = fixed.filter(models.scored(fixed) & pl.col('y').is_not_null())
    blended, _ = models.blend(scored)
    return {'label': 'post-hoc: observation reader corrected after the outcomes were seen',
            'W1': paired(blended, 'W1'), 'W2': paired(blended, 'W2'),
            'economics_W1': economics.evaluate_model(fixed.filter(models.scored(fixed)), 'W1', outcomes),
            'diagnostics': weather_diagnostics(fixed, corrected=True)}


def weather_diagnostics(d: pl.DataFrame, corrected: bool = False) -> dict:
    """Forecast error on the sample days, and whether the station reports reproduce the settled bracket."""
    days, errors, raw, agree, total = {}, [], [], 0, 0
    data = {}
    for r in d.filter(pl.col('study') == 'weather').iter_rows(named=True):
        station = r['station']
        if station not in data:
            data[station] = weather.station_data(station, r['unit'], corrected)
        observed, forecast = data[station]
        day = date.fromisoformat(r['obs_date'])
        if r['y'] is not None and day in observed:
            inside = (r['lo'] is None or observed[day] >= r['lo']) and (r['hi'] is None or observed[day] <= r['hi'])
            agree += inside == (r['y'] == 1.0)
            total += 1
        if (station, day) not in days:
            days[(station, day)] = True
            dist = weather.predictive(observed, forecast, day, r['unit'])
            if dist and day in observed:
                k = 5 / 9 if r['unit'] == 'f' else 1.0
                errors.append((observed[day] - dist['mu']) * k)
                raw.append((observed[day] - dist['forecast']) * k)
    e, f = np.array(errors), np.array(raw)
    return {'station_days': len(e), 'bias_corrected_mae_c': float(np.mean(np.abs(e))), 'raw_forecast_mae_c': float(np.mean(np.abs(f))),
            'mean_error_after_correction_c': float(e.mean()), 'sd_error_c': float(e.std(ddof=1)),
            'station_reports_agree_with_settlement': {'rows': total, 'share': agree / total if total else None}}


def disagreeing_events(table: pl.DataFrame, corrected: bool) -> dict:
    data, total, wrong = {}, 0, 0
    for r in table.filter((pl.col('study') == 'weather') & (pl.col('y') == 1.0)).iter_rows(named=True):
        if r['station'] not in data:
            data[r['station']] = weather.station_data(r['station'], r['unit'], corrected)[0]
        got = data[r['station']].get(date.fromisoformat(r['obs_date']))
        total += 1
        wrong += got is None or (r['lo'] is not None and got < r['lo']) or (r['hi'] is not None and got > r['hi'])
    return {'events_checked': total, 'not_reproduced': int(wrong)}


def run(progress=print) -> dict:
    table, join_info = with_outcomes()
    record = journal_record(pl.read_parquet(TABLE))
    frozen = json.loads(JOURNAL.read_text())
    if record['table_sha256'] != frozen['table_sha256']:
        raise SystemExit('the decision table differs from the frozen journal')
    scored = table.filter(models.scored(table) & pl.col('y').is_not_null())
    wx = scored.filter(pl.col('study') == 'weather')
    cu = scored.filter(pl.col('study') == 'culture')
    wx, w2_info = models.blend(wx)
    book_rows, book_info = models.book_walk_forward(scored)
    results = {'join': join_info,
               'periods': {s: {'first_decision': _iso(f['t'].min()), 'last_decision': _iso(f['t'].max()), 'rows': f.height,
                               'events': f['event_id'].n_unique(), 'markets': f['cid'].n_unique()}
                           for s, f in (('weather', wx), ('culture', cu)) if f.height},
               'w2_walk_forward': w2_info, 'book_walk_forward': book_info}
    pred = {'weather': {}, 'culture': {}, 'book': {}}
    for name in ('W1', 'W2', 'EM1', 'EM2-MF-0', 'B0n'):
        pred['weather'][name] = paired(wx, name)
    pred['weather']['W1_vs_EM1'] = paired(wx, 'W1', 'p:EM1')
    pred['weather']['W1_vs_EM2'] = paired(wx, 'W1', 'p:EM2-MF-0')
    pred['weather']['W2_vs_EM2'] = paired(wx, 'W2', 'p:EM2-MF-0')
    pred['weather']['W1_equal_event_weight'] = paired(wx, 'W1', equal_event=True)
    pred['weather']['calibration'] = {n: calibration(wx, c) for n, c in (('market', 'p'), ('W1', 'p:W1'), ('W2', 'p:W2'))}
    if cu.height:
        for name in ('C1', 'EM1', 'EM2-MF-0'):
            pred['culture'][name] = paired(cu, name)
        pred['culture']['C1_vs_EM2'] = paired(cu, 'C1', 'p:EM2-MF-0')
        pred['culture']['C1_vs_EM1'] = paired(cu, 'C1', 'p:EM1')
        pred['culture']['C1_equal_event_weight'] = paired(cu, 'C1', equal_event=True)
        pred['culture']['calibration'] = {n: calibration(cu, c) for n, c in (('market', 'p'), ('C1', 'p:C1'))}
        pred['culture']['by_horizon'] = {h: paired(cu.filter(pl.col('horizon') == h), 'C1') for h in sorted(cu['horizon'].unique().to_list())}
        pred['culture']['by_subcategory'] = {s: paired(cu.filter(pl.col('subcategory') == s), 'C1') for s in sorted(cu['subcategory'].unique().to_list())}
    for name in models.book_variants():
        pred['book'][name] = paired(book_rows, name)
    pred['book']['M1_vs_M0'] = paired(book_rows, 'M1', 'p:M0')
    # sensitivity: quotes up to 600 s old
    loose = table.filter(pl.col('p_600').is_not_null() & (pl.col('spread_600') <= models.MAX_SPREAD + 1e-9) & pl.col('y').is_not_null())
    loose = loose.with_columns(pl.col('p_600').alias('p'))
    pred['sensitivity_quote_age_600s'] = {'W1': paired(loose.filter(pl.col('study') == 'weather'), 'W1'),
                                          'C1': paired(loose.filter(pl.col('study') == 'culture'), 'C1'),
                                          'note': 'culture: only markets whose outcome was requested (scoreable at 60 s)'}
    results['predictive'] = pred
    tests = {'H_W1': pred['weather']['W1'], 'H_W2': pred['weather']['W2'], 'H_C': pred['culture'].get('C1', {'events': 0}), 'H_M': pred['book']['M1']}
    minimum = {'H_W1': 50, 'H_W2': 50, 'H_C': 50, 'H_M': 200}
    eligible = {k: v['log_loss']['p'] for k, v in tests.items() if v.get('events', 0) >= minimum[k]}
    adjusted = holm(eligible) if eligible else {}
    primary = {}
    for k, v in tests.items():
        if k not in eligible:
            primary[k] = {'verdict': 'UNDERPOWERED', 'events': v.get('events', 0), 'required': minimum[k]}
            continue
        m = v['log_loss']
        passes = (adjusted[k] < 0.05 and m['difference'] < 0 and m['date_blocks']['hi'] < 0 and all(h is not None and h < 0 for h in m['halves']))
        primary[k] = {'verdict': 'IMPROVES_ON_MARKET' if passes else 'NOT_DEMONSTRATED', 'events': v['events'], 'holm_p': adjusted[k],
                      'difference': m['difference'], 'lo': m['lo'], 'hi': m['hi'], 'date_blocks': m['date_blocks'], 'halves': m['halves']}
    results['primary'] = primary
    outcomes = {r['cid']: {'y': r['y'], 'resolved_ts': r['resolved_ts']} for r in table.iter_rows(named=True) if r['y'] is not None}
    all_scored = table.filter(models.scored(table))
    econ = {'weather': {m: economics.evaluate_model(all_scored.filter(pl.col('study') == 'weather'), m, outcomes) for m in ('W1', 'EM1', 'EM2-MF-0')},
            'culture': {m: economics.evaluate_model(all_scored.filter(pl.col('study') == 'culture'), m, outcomes) for m in ('C1', 'EM1', 'EM2-MF-0')}
            if cu.height else {}}
    econ['weather']['W2'] = economics.evaluate_model(wx, 'W2', outcomes)
    econ['book'] = {'M1': economics.evaluate_model(book_rows, 'M1', outcomes)}
    results['economics'] = econ
    results['weather_diagnostics'] = weather_diagnostics(table)
    results['weather_diagnostics']['events_whose_winning_range_is_not_reproduced'] = disagreeing_events(table, False)
    results['post_hoc_corrected_observations'] = corrected_observations(table, outcomes)
    results['post_hoc_corrected_observations']['diagnostics']['events_whose_winning_range_is_not_reproduced'] = disagreeing_events(table, True)
    dump('results.json', results)
    registry({'stage': 'evaluate', 'journal_table_sha256': frozen['table_sha256'], 'primary': {
        k: {n: v.get(n) for n in ('verdict', 'events', 'difference', 'holm_p')} for k, v in primary.items()}})
    return results


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
