"""Restartable EM1 paper-engine building blocks. No network or order placement.

This module is deliberately not a live collector: its caller must establish the
provenance and integrity of every observation and resolution before passing it in.
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

import polars as pl

from appl.em1_paper.allocation import POSITION_FRACTION, target_budget
from appl.entry_models.pricing import ev_at, price_ceiling
from appl.v4_em1.execution import _book, execute
from appl.reporting.financial import summarize, realized_concentration, realized_cost_breakdown

HORIZONS = {'30d': 2592000, '14d': 1209600, '7d': 604800, '72h': 259200,
            '24h': 86400, '6h': 21600, '1h': 3600}
POLICIES = ('P0', 'P1', 'P2')
# P2 tops a position up to the remaining event allowance (the live-engine rule).
# P2R is the ORIGINAL A2 reference: a position whose full cost would exceed the
# event cap is rejected whole. They are different configurations and must never
# be reported under one name. P2R is opt-in and not part of the default arms.
# PC is the cash-aware policy: the P2R event cap plus a reservation of cash for better-ranked acquisitions that are
# already decided and scheduled. It uses decision-time information only, never borrows and never reuses committed cash.
# TARGET50 is the dynamic allocation toward 50 percent utilisation of cost-basis equity (see allocation.target_budget).
# An arm named TARGET50-T600 has no S-prefix: its size is derived from equity at execution time, never a fixed notional.
EXTRA_POLICIES = ('P2R', 'PC', 'TARGET50')
ALL_POLICIES = POLICIES + EXTRA_POLICIES
LATENCIES = (300, 600)
ARMS = tuple(f'{p}-T{t}' for p in POLICIES for t in LATENCIES)
RATES = {'sports': .05, 'crypto': .05, 'politics': .01, 'geopolitics': 0.,
         'economy': .01, 'finance': .05, 'tech': .05, 'weather': .01,
         'pop-culture': .01, 'other': .05}


def arm_policy(arm):
    """Extract the allocation policy from a live or replay arm name."""
    parts = str(arm).split('-')
    for part in parts:
        if part in ALL_POLICIES:
            return part
    raise ValueError('invalid arm policy: ' + str(arm))


def arm_latency(arm):
    """Extract the preregistered latency in seconds from an arm name."""
    parts = str(arm).split('-')
    for part in parts:
        if part.startswith('T') and part[1:].isdigit():
            latency = int(part[1:])
            if latency in LATENCIES:
                return latency
    raise ValueError('invalid arm latency: ' + str(arm))


ALLOCATIONS = {'S1': .01, 'S2': .02, 'S5': .05, 'S10': .10}
EVENT_CAP_FRACTION = .05


def arm_allocation(arm, initial_capital=1000.):
    """Return the per-position notional target in dollars.

    S1, S2, S5 and S10 name a fraction of initial capital. Legacy live arms
    carry no allocation prefix and keep the original one percent.
    """
    parts = str(arm).split('-')
    if parts and parts[0] == 'TARGET50':
        return POSITION_FRACTION * float(initial_capital)      # nominal: the per-position cap at initial equity; sizing is dynamic
    if parts and parts[0] in ALLOCATIONS:
        return ALLOCATIONS[parts[0]] * float(initial_capital)
    if parts and parts[0].startswith('S') and parts[0][1:].isdigit():
        raise ValueError('unsupported allocation configuration: ' + str(arm))
    return .01 * float(initial_capital)


def make_arms(allocations=('S1',), policies=POLICIES, latencies=LATENCIES):
    """Build explicit replay arm names such as S5-P2-T600."""
    allocations = tuple(str(x) for x in allocations)
    policies = tuple(str(x) for x in policies)
    latencies = tuple(int(x) for x in latencies)
    if not allocations or not policies or not latencies:
        raise ValueError('at least one allocation, policy and latency is required')
    if any(x not in ALLOCATIONS for x in allocations):
        raise ValueError('unsupported allocation configuration')
    if any(x not in ALL_POLICIES for x in policies):
        raise ValueError('unsupported portfolio policy')
    if any(x not in LATENCIES for x in latencies):
        raise ValueError('unsupported latency')
    return tuple(f'{a}-{p}-T{t}' for a in allocations for p in policies for t in latencies)


def dumps(x):
    return json.dumps(x, sort_keys=True, allow_nan=False)


def _finite_number(value):
    return not isinstance(value,bool) and isinstance(value,(int,float)) and math.isfinite(value)


def _valid_reference(reference, convention, cutoff):
    """Reject unavailable, non-finite or post-cutoff reference observations."""
    if not isinstance(reference,dict) or reference.get('convention')!=convention:
        return False
    source=reference.get('source')
    if not isinstance(source,str) or not source.strip():
        return False
    try:
        value=reference['value'];timestamp=reference['timestamp'];received=reference['received_at']
        if not all(_finite_number(x) for x in (value,timestamp,received,cutoff)):
            return False
        json.dumps(reference,allow_nan=False)
        return 0<value<1 and timestamp<=received<=cutoff
    except (KeyError,TypeError,ValueError,OverflowError):
        return False


def _diagnostic_reference_matches(reference, book, cutoff):
    parsed=_book(book,cutoff,60)
    if not parsed or book.get('protocol')!='REST-SNAPSHOT-DIAGNOSTIC':
        return False
    midpoint=(parsed[0][0][0]+parsed[1][0][0])/2
    return (reference.get('source')=='REST side A midpoint' and
            reference.get('timestamp')==book.get('received_at') and
            reference.get('received_at')==book.get('received_at') and
            abs(reference['value']-midpoint)<=1e-12)


def time_weighted_utilization(marks, now, initial_capital):
    """Summarize committed capital over observed time, not over report calls.

    Marks are cost-basis snapshots. A missing or nonmonotonic history yields
    unavailable diagnostics rather than a misleading average.
    """
    if not marks or not _finite_number(now) or not _finite_number(initial_capital) or initial_capital <= 0:
        return {'available': False, 'reason': 'no valuation history'}
    ordered = list(marks)
    if any(ordered[index + 1]['timestamp'] <= ordered[index]['timestamp'] for index in range(len(ordered) - 1)):
        return {'available': False, 'reason': 'nonmonotonic valuation history'}
    intervals = []
    for index, mark in enumerate(ordered):
        start = float(mark['timestamp'])
        end = float(ordered[index + 1]['timestamp']) if index + 1 < len(ordered) else float(now)
        if end < start:
            return {'available': False, 'reason': 'nonmonotonic valuation history'}
        if end == start:
            continue
        committed = float(mark['committed'])
        if not _finite_number(committed) or committed < 0:
            return {'available': False, 'reason': 'invalid committed capital'}
        intervals.append((start, end, committed / initial_capital))
    total = sum(end - start for start, end, _ in intervals)
    if total <= 0:
        return {'available': False, 'reason': 'zero observation duration'}
    weighted = sum((end - start) * value for start, end, value in intervals) / total
    ordered_values = sorted(intervals, key=lambda item: item[2])
    median, cumulative = None, 0.
    for start, end, value in ordered_values:
        cumulative += end - start
        if cumulative >= total / 2:
            median = value
            break
    thresholds = {}
    for level in (.5, .75, .9):
        thresholds[f'fraction_of_time_above_{int(level * 100)}pct'] = (
            sum(end - start for start, end, value in intervals if value >= level) / total)
    return {
        'available': True,
        'mean_utilization': weighted,
        'median_utilization': median,
        'peak_utilization': max(value for _, _, value in intervals),
        'fraction_of_time_above_50pct': thresholds['fraction_of_time_above_50pct'],
        'fraction_of_time_above_75pct': thresholds['fraction_of_time_above_75pct'],
        'fraction_of_time_above_90pct': thresholds['fraction_of_time_above_90pct'],
        'capital_days_deployed': sum((end - start) * value for start, end, value in intervals) / 86400,
        'observed_days': total / 86400,
    }


class Engine:
    def __init__(self, path, bundle, *, strict_observations=False, arms=None, initial_capital=1000., decision_book_max_age=60, research_mode=False, execution_book_max_age=60, strategy=None, context_provider=None):
        self.db = sqlite3.connect(str(path))
        # A multi-strategy run supplies a frozen appl.multi_strategy Strategy; without one the legacy EM1 model path below is unchanged.
        self.strategy = strategy
        self.context_provider = context_provider        # (market_id, decision_ts) -> dict, only for strategies that need history
        self.db.row_factory = sqlite3.Row
        try:
            check = [row[0] for row in self.db.execute('PRAGMA quick_check')]
            if check != ['ok']:
                raise sqlite3.DatabaseError('SQLite integrity check failed: ' + '; '.join(map(str,check[:3])))
        except BaseException:
            self.db.close()
            raise
        self.bundle = bundle
        self.strict_observations = strict_observations
        # Live observers poll, so a decision book must be at most 60 s old. A change-only recorded archive
        # holds a state until the next change, so a replay may declare a longer age explicitly.
        if not _finite_number(decision_book_max_age) or decision_book_max_age <= 0:
            raise ValueError('invalid decision book age')
        self.decision_book_max_age = decision_book_max_age
        # In research mode every decision must come from evaluate(), i.e. from the frozen model. Externally supplied
        # acceptance, probabilities, sides or ceilings (record_decision) are refused.
        self.research_mode = bool(research_mode)
        # 60 s is the live rule. A larger value is only for a labelled state-in-force sensitivity on a change-only archive.
        if not _finite_number(execution_book_max_age) or execution_book_max_age <= 0:
            raise ValueError('invalid execution book age')
        self.execution_book_max_age = execution_book_max_age
        self.arms = tuple(ARMS if arms is None else arms)
        if not self.arms or len(set(self.arms)) != len(self.arms):
            raise ValueError('invalid arm configuration')
        if not _finite_number(initial_capital) or initial_capital <= 0:
            raise ValueError('invalid initial capital')
        self.initial_capital = float(initial_capital)
        for arm in self.arms:
            arm_policy(arm); arm_latency(arm); arm_allocation(arm, self.initial_capital)
        self.db.executescript('''
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS markets (id TEXT PRIMARY KEY, event_id TEXT NOT NULL, metadata TEXT NOT NULL, observed REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS identity_history (market TEXT NOT NULL, observed REAL NOT NULL, metadata TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS market_tokens (token TEXT PRIMARY KEY, market TEXT NOT NULL REFERENCES markets(id));
        CREATE TABLE IF NOT EXISTS schedules (market TEXT NOT NULL, horizon TEXT NOT NULL, due REAL NOT NULL, end REAL NOT NULL, observed REAL NOT NULL, status TEXT NOT NULL, PRIMARY KEY(market,horizon));
        CREATE TABLE IF NOT EXISTS decisions (id TEXT PRIMARY KEY, market TEXT NOT NULL, horizon TEXT NOT NULL, arm TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS decisions_by_market ON decisions(market, arm);
        CREATE INDEX IF NOT EXISTS markets_by_event ON markets(event_id);
        CREATE TABLE IF NOT EXISTS executions (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS positions (id TEXT PRIMARY KEY, arm TEXT NOT NULL, market TEXT NOT NULL, event_id TEXT NOT NULL, payload TEXT NOT NULL, settled INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS settlements (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS cash (arm TEXT PRIMARY KEY, amount REAL NOT NULL);
        CREATE TRIGGER IF NOT EXISTS cash_nonnegative_insert BEFORE INSERT ON cash WHEN NEW.amount < 0 BEGIN SELECT RAISE(ABORT, 'negative cash'); END;
        CREATE TRIGGER IF NOT EXISTS cash_nonnegative_update BEFORE UPDATE OF amount ON cash WHEN NEW.amount < 0 BEGIN SELECT RAISE(ABORT, 'negative cash'); END;
        CREATE TRIGGER IF NOT EXISTS cash_finite_insert BEFORE INSERT ON cash WHEN NEW.amount > 1.7976931348623157e308 BEGIN SELECT RAISE(ABORT, 'non-finite cash'); END;
        CREATE TRIGGER IF NOT EXISTS cash_finite_update BEFORE UPDATE OF amount ON cash WHEN NEW.amount > 1.7976931348623157e308 BEGIN SELECT RAISE(ABORT, 'non-finite cash'); END;
        CREATE TABLE IF NOT EXISTS marks (arm TEXT NOT NULL, ts REAL NOT NULL, cash REAL NOT NULL, committed REAL NOT NULL, realized REAL NOT NULL, PRIMARY KEY(arm,ts));
        CREATE TABLE IF NOT EXISTS valuation_marks (arm TEXT NOT NULL, ts REAL NOT NULL, equity REAL, open_positions INTEGER NOT NULL, midpoint_coverage REAL, gross_bid_proceeds REAL, bid_coverage REAL, PRIMARY KEY(arm,ts));
        CREATE TABLE IF NOT EXISTS liquidity (arm TEXT NOT NULL, book_id TEXT NOT NULL, price REAL NOT NULL, qty REAL NOT NULL, PRIMARY KEY(arm,book_id,price));
        ''')
        # Backfill old diagnostic databases conservatively; conflicting mappings
        # fail rather than being silently overwritten.
        with self.db:
            records=self.db.execute('SELECT id,metadata FROM markets').fetchall()
            for record in records:
                tokens=json.loads(record['metadata'])['tokens']
                if len(tokens)!=2 or len(set(map(str,tokens)))!=2:
                    raise ValueError('invalid existing token registry')
                for token in tokens:
                    token = str(token)
                    old = self.db.execute('SELECT market FROM market_tokens WHERE token=?',(token,)).fetchone()
                    if old and old[0] != record['id']:
                        raise ValueError('conflicting existing token registry')
                    self.db.execute('INSERT OR IGNORE INTO market_tokens VALUES (?,?)',(token,record['id']))
            if self.db.execute('SELECT count(*) FROM market_tokens').fetchone()[0] != 2*len(records):
                raise ValueError('unexpected existing token registry entries')
        self.db.executemany('INSERT OR IGNORE INTO cash VALUES (?,?)', [(a,self.initial_capital) for a in self.arms])
        self.db.commit()
        try:
            invalid_cash = any(not math.isfinite(float(row['amount'])) or float(row['amount']) < 0
                               for row in self.db.execute('SELECT amount FROM cash'))
        except (TypeError,ValueError,OverflowError):
            invalid_cash = True
        if invalid_cash:
            self.db.close()
            raise ValueError('invalid existing cash balance')

    def close(self):
        self.db.close()

    def _recorded_book(self, market, side, token, book):
        if not self.strict_observations:
            return True
        if not book or book.get('condition_id') != market or book.get('token_id') != token or book.get('protocol') != 'REST-SNAPSHOT-DIAGNOSTIC':
            return False
        rows = self.db.execute('SELECT payload FROM observations WHERE market=? AND side=? AND received=?',
                               (market,side,book.get('received_at'))).fetchall()
        return any(json.loads(r[0]).get('book') == book and not json.loads(r[0]).get('error') for r in rows)

    def admit(self, market, observed):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return self._admit_locked(market, observed)

    def _admit_locked(self, market, observed):
        """Schedule only future horizons. A changed end cancels old pending schedules;
        new future horizons are scheduled only if no decision already exists for it.
        """
        required = ('id', 'event_id', 'end', 'category', 'tokens', 'outcomes')
        if any(k not in market for k in required) or len(market['tokens']) != 2 or len(market['outcomes']) != 2 or len(set(market['tokens'])) != 2:
            raise ValueError('incomplete binary market metadata')
        if not _finite_number(observed) or not _finite_number(market['end']) or market['category'] not in RATES:
            raise ValueError('invalid market timing or category')
        # A condition and its economic token mapping are immutable. End-date and
        # acceptance changes are retained as versions rather than silently lost.
        old = self.db.execute('SELECT metadata FROM markets WHERE id=?', (market['id'],)).fetchone()
        if old:
            previous = json.loads(old['metadata'])
            if any(previous.get(k) != market.get(k) for k in ('event_id', 'tokens', 'outcomes', 'category')):
                raise ValueError('conflicting market identity')
        for token in market['tokens']:
            match=self.db.execute('SELECT market FROM market_tokens WHERE token=?',(str(token),)).fetchone()
            if match and match['market'] != market['id']:
                raise ValueError('token already belongs to another condition')
        if not old or json.loads(old['metadata']) != market:
            self.db.execute('INSERT INTO identity_history VALUES (?,?,?)', (market['id'], observed, dumps(market)))
        self.db.execute('INSERT INTO markets VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET event_id=excluded.event_id,metadata=excluded.metadata,observed=excluded.observed', (market['id'], market['event_id'], dumps(market), observed))
        for token in market['tokens']:
            self.db.execute('INSERT OR IGNORE INTO market_tokens VALUES (?,?)',(str(token),market['id']))
        for h, seconds in HORIZONS.items():
            existing = self.db.execute('SELECT status FROM schedules WHERE market=? AND horizon=?', (market['id'], h)).fetchone()
            if existing and existing['status'] == 'evaluated':
                continue
            if existing and old and json.loads(old['metadata']).get('end') == market['end']:
                continue
            due = float(market['end']) - seconds
            status = 'pending' if due > observed else 'missed'
            self.db.execute('INSERT INTO schedules VALUES (?,?,?,?,?,?) ON CONFLICT(market,horizon) DO UPDATE SET due=excluded.due,end=excluded.end,observed=excluded.observed,status=excluded.status', (market['id'], h, due, market['end'], observed, status))

    def evaluate(self, market_id, horizon, now, reference, books, accepting, *, diagnostic=False, missed=False, configuration=None):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return self._evaluate_locked(market_id,horizon,now,reference,books,accepting,diagnostic=diagnostic,missed=missed,configuration=configuration)

    def _evaluate_locked(self, market_id, horizon, now, reference, books, accepting, *, diagnostic=False, missed=False, configuration=None):
        """Evaluate at due time using a reference received by then; missed decisions are rejected.

        The original arm requires the original convention. The separately labelled
        diagnostic arm accepts midpoint inputs. Decisions are immutable and idempotent.
        """
        if not _finite_number(now):
            raise ValueError('invalid model invocation time')
        s = self.db.execute('SELECT * FROM schedules WHERE market=? AND horizon=?', (market_id, horizon)).fetchone()
        if not s or s['status'] != 'pending':
            return []
        market = json.loads(self.db.execute('SELECT metadata FROM markets WHERE id=?', (market_id,)).fetchone()[0])
        due = s['due']
        if now < due:
            return []
        reference_valid=_valid_reference(reference,'midpoint_diagnostic' if diagnostic else 'original',due)
        reason = None
        if missed or now > due + (10 if diagnostic else 1): reason = 'missed_decision'
        elif not accepting: reason = 'market_not_accepting_orders'
        elif self.strict_observations and not diagnostic: reason = 'original_reference_adapter_unverified'
        elif not reference_valid:
            reason = 'missing_valid_midpoint_reference' if diagnostic else 'missing_valid_original_reference'
        elif not all(_book(books.get(side), due, self.decision_book_max_age) for side in ('A', 'B')):
            reason = 'missing_or_invalid_decision_book'
        elif not all(self._recorded_book(market_id, side, market['tokens'][i], books.get(side)) for i, side in enumerate(('A','B'))):
            reason = 'unsupported_book_provenance'
        elif self.strict_observations and abs(books['A']['received_at'] - books['B']['received_at']) > 2:
            reason = 'decision_book_skew'
        elif self.strict_observations and diagnostic and not _diagnostic_reference_matches(reference,books['A'],due):
            reason = 'diagnostic_reference_book_mismatch'
        base = {'current_market_info':market.get('current_market_info', {'verified':False}), 'independence':market.get('independence', {'status':'UNKNOWN_INDEPENDENCE'}), 'decision_ts': due, 'invoked_at': now, 'configuration': configuration or ('EM1-MIDPOINT-DIAGNOSTIC' if diagnostic else 'EM1-R0'), 'scheduled_end': s['end'], 'end_observed_at': s['observed'], 'reference': reference if reference_valid else None, 'reference_status':'valid' if reference_valid else 'invalid_or_missing', 'accepted': False, 'reason': reason}
        if reason is None:
            base.update(reference_probability_A=reference['value'],reference_probability_B=1-reference['value'],
                        reference_age_at_cutoff=due-reference['timestamp'],reference_receipt_lead=due-reference['received_at'])
            model = None if self.strategy is not None else self.bundle.models.get('1h' if horizon == 'diagnostic:1h' and diagnostic else horizon)
            d = pl.DataFrame({'p': [reference['value']], 'category': [market['category']]})
            if self.strategy is not None:
                self._apply_strategy(base, market, market_id, horizon, due, reference, books)
            elif model is None or not model.in_range(d)[0]:
                base['reason'] = 'no_model_or_input_outside_valid_range'
            else:
                ph, se = (float(x[0]) for x in model.predict(d))
                candidates = []
                for side, probability in (('A', ph), ('B', 1-ph)):
                    bids, asks = _book(books[side], due, self.decision_book_max_age)
                    bid, ask = bids[0][0], asks[0][0]
                    ceiling = price_ceiling(probability, se, 1., RATES[market['category']])
                    eligible = ceiling is not None and ask <= ceiling + 1e-12
                    index=0 if side=='A' else 1
                    candidates.append({'side': side, 'outcome_label':market['outcomes'][index], 'token_id':market['tokens'][index], 'probability': probability, 'ceiling': ceiling, 'bid': bid, 'ask': ask, 'eligible': eligible, 'spread_eligible': (ask-bid)/2 <= .010000000001, 'ev': ev_at(probability, ask, RATES[market['category']])})
                best = max(candidates, key=lambda x: (x['eligible'], x['ev']))
                accepted = best['eligible'] and best['spread_eligible']
                reason = 'awaiting_post_latency_book' if accepted else ('half_spread_exceeds_one_cent' if best['eligible'] else 'no_eligible_side')
                base.update(p_hat=ph, se=se, predicted_probability_A=ph, predicted_probability_B=1-ph,
                            uncertainty=se, candidates=candidates, side=best['side'], token_id=market['tokens'][0 if best['side']=='A' else 1], ceiling=best['ceiling'], rate=RATES[market['category']], fee_basis='assumed historical schedule', accepted=accepted, reason=reason)
        # Weight is determined at signal time, never from later outcomes. An
        # out-of-order earlier decision is left unweighted rather than rewriting
        # weights after future signals have been observed.
        rows = self._persist_decision(base, market_id, market, horizon, due)
        self.db.execute("UPDATE schedules SET status='evaluated' WHERE market=? AND horizon=?", (market_id,horizon))
        return rows

    def _apply_strategy(self, base, market, market_id, horizon, due, reference, books):
        """Shared-engine decision for a registered multi-strategy strategy. Same candidate fields as the EM1 path."""
        from appl.multi_strategy.interface import PointInTimeInput, QuoteView
        quotes, parsed = {}, {}
        for side in ('A', 'B'):
            bids, asks = _book(books[side], due, self.decision_book_max_age)
            parsed[side] = (bids[0][0], asks[0][0])
            quotes[side] = QuoteView(bids[0][0], asks[0][0], float(bids[0][1]), float(asks[0][1]), books[side].get('received_at'))
        inp = PointInTimeInput(market_id, market['event_id'], market['category'], horizon, due, float(reference['value']),
                               quotes, tuple(market['tokens']), self.context_provider(market_id, due) if self.context_provider else {})
        dec = self.strategy.decide(inp)
        base.update(strategy_id=dec.strategy_id, strategy_config_hash=dec.config_hash, strategy_invoked=dec.invoked,
                    strategy_decision=dec.to_record(),
                    decision_book_age_seconds={s: due - books[s]['received_at'] for s in ('A', 'B') if isinstance(books[s].get('received_at'), (int, float))})
        if not dec.invoked:
            base['reason'] = dec.rejection_reason
            return
        rate = RATES[market['category']]
        candidates = []
        for a in sorted(dec.assessments, key=lambda x: x.side):
            bid, ask = parsed[a.side]
            index = 0 if a.side == 'A' else 1
            ceiling = a.ceiling if a.rule_eligible else None
            eligible = ceiling is not None and ask <= ceiling + 1e-12
            candidates.append({'side': a.side, 'outcome_label': market['outcomes'][index], 'token_id': market['tokens'][index],
                               'probability': a.probability, 'ceiling': ceiling, 'bid': bid, 'ask': ask, 'eligible': eligible,
                               'spread_eligible': (ask - bid) / 2 <= .010000000001, 'ev': ev_at(a.probability, ask, rate)})
        best = max(candidates, key=lambda x: (x['eligible'], x['ev']))
        accepted = best['eligible'] and best['spread_eligible']
        reason = 'awaiting_post_latency_book' if accepted else (
            'half_spread_exceeds_one_cent' if best['eligible'] else (dec.rejection_reason or 'no_eligible_side'))
        base.update(p_hat=dec.predicted_probability_A, se=dec.se, predicted_probability_A=dec.predicted_probability_A,
                    predicted_probability_B=None if dec.predicted_probability_A is None else 1 - dec.predicted_probability_A,
                    uncertainty=dec.se, candidates=candidates, side=best['side'],
                    token_id=market['tokens'][0 if best['side'] == 'A' else 1], ceiling=best['ceiling'], rate=rate,
                    fee_basis='assumed historical schedule', accepted=accepted, reason=reason)

    def _persist_decision(self, base, market_id, market, horizon, due):
        earlier = []
        immediate = horizon.startswith('diagnostic:')
        for previous in self.db.execute('SELECT d.horizon,d.payload FROM markets m CROSS JOIN decisions d ON d.market=m.id WHERE m.event_id=? AND d.arm=?',
                                        (market['event_id'], self.arms[0])):
            item=json.loads(previous['payload'])
            if item.get('event_id') != market['event_id'] or not item.get('accepted') or previous['horizon'].startswith('diagnostic:') != immediate:
                continue
            earlier.append(item['decision_ts'])
        if any(ts > due for ts in earlier):
            base.update(decision_weight=None,weight_status='out_of_order_unknown')
        else:
            base.update(decision_weight=10/(10+len(earlier)),earlier_event_signals=len(earlier),weight_status='known_at_decision')
        rows = []
        for arm in self.arms:
            row = dict(base, arm=arm, market=market_id, event_id=market['event_id'], horizon=horizon, earliest_exec_ts=due+arm_latency(arm))
            ident = f'{arm}:{market_id}:{horizon}'
            self.db.execute('INSERT OR IGNORE INTO decisions VALUES (?,?,?,?,?)', (ident, market_id, horizon, arm, dumps(row)))
            rows.append(row)
        return rows

    def record_decision(self, market_id, horizon, due, decision):
        """Persist an externally reconstructed decision without re-running the model.

        This is for labelled offline replay of recorded signals. It refuses to
        invent a model decision: p_hat, side and acceptance must be supplied by
        the source record, and all per-arm execution rules still apply.
        """
        if self.research_mode:
            raise ValueError('research mode refuses externally supplied decisions; decisions must come from the frozen model')
        required = ('p_hat', 'se', 'accepted', 'reason', 'decision_ts')
        if any(key not in decision for key in required):
            raise ValueError('incomplete replay decision')
        if not _finite_number(due) or not _finite_number(decision['decision_ts']) or decision['decision_ts'] > due:
            raise ValueError('invalid replay decision timing')
        if decision['accepted'] and not (decision.get('side') in ('A', 'B') and decision.get('token_id')):
            raise ValueError('accepted replay decision needs a side and token')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            row = self.db.execute('SELECT metadata FROM markets WHERE id=?', (market_id,)).fetchone()
            if not row:
                raise KeyError(market_id)
            market = json.loads(row[0])
            base = dict(decision)
            base.setdefault('invoked_at', due)
            base.setdefault('configuration', 'EM1-REPLAY-RECORDED')
            base.setdefault('scheduled_end', market.get('end'))
            base.setdefault('rate', RATES[market['category']])
            base.setdefault('fee_basis', 'assumed historical schedule')
            rows = self._persist_decision(base, market_id, market, horizon, due)
            self.db.execute("UPDATE schedules SET status='evaluated' WHERE market=? AND horizon=?", (market_id,horizon))
            return rows

    def reject_execution(self, decision_id, reason, processed_at):
        """Journal a conservative execution rejection without inventing a book."""
        if reason not in ('execution_observation_gap_after_restart','scheduled_end_changed_before_execution'):
            raise ValueError('unsupported execution rejection')
        if not _finite_number(processed_at):
            raise ValueError('invalid execution processing time')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            prior=self.db.execute('SELECT payload FROM executions WHERE id=?',(decision_id,)).fetchone()
            if prior: return json.loads(prior[0])
            record=self.db.execute('SELECT payload FROM decisions WHERE id=?',(decision_id,)).fetchone()
            if not record: raise KeyError(decision_id)
            decision=json.loads(record[0])
            if not decision.get('accepted') or processed_at < decision['earliest_exec_ts']:
                raise ValueError('execution rejection is not yet eligible')
            result={'executed':False,'reason':reason,'execution_observed_ts':None,
                    'execution_processed_at':processed_at,'earliest_exec_ts':decision['earliest_exec_ts'],
                    'observation_id':None,'market_accepting':None}
            self.db.execute('INSERT INTO executions VALUES (?,?)',(decision_id,dumps(result)))
            return result

    def attempt(self, decision_id, book_id, book, observed, accepting, min_shares=5, *, processed_at=None):
        # Lock before reading cash, exposure or settlement state. All writes and
        # decisions in this operation commit or roll back as one transaction.
        if self.strict_observations and processed_at is None:
            raise ValueError('strict observations require execution processing time')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return self._attempt_locked(decision_id, book_id, book, observed, accepting, min_shares, processed_at)

    def _attempt_locked(self, decision_id, book_id, book, observed, accepting, min_shares=5, processed_at=None):
        prior = self.db.execute('SELECT payload FROM executions WHERE id=?', (decision_id,)).fetchone()
        if prior: return json.loads(prior[0])
        record = self.db.execute('SELECT payload FROM decisions WHERE id=?', (decision_id,)).fetchone()
        if not record: raise KeyError(decision_id)
        d = json.loads(record[0]); arm = d['arm']
        processed_at=observed if processed_at is None else processed_at
        if not _finite_number(observed) or not _finite_number(processed_at) or processed_at < observed:
            raise ValueError('invalid execution processing time')
        if observed < d['earliest_exec_ts']: return None
        # Invalid states are ignored within the window, allowing the first valid state.
        if observed <= d['earliest_exec_ts']+60 and not _book(book, observed, self.execution_book_max_age): return None
        if observed <= d['earliest_exec_ts']+60 and (not self._recorded_book(d['market'],d['side'],d.get('token_id'),book) or (self.strict_observations and book_id != book.get('book_id'))): return None
        cash = self.db.execute('SELECT amount FROM cash WHERE arm=?', (arm,)).fetchone()[0]
        open_positions = [json.loads(r[0]) for r in self.db.execute('SELECT payload FROM positions WHERE arm=? AND settled=0', (arm,))]
        event_used = sum(p['total_acquisition_cost'] for p in open_positions if p['event_id']==d['event_id'])
        policy = arm_policy(arm)
        allocation = arm_allocation(arm, self.initial_capital)
        event_cap = EVENT_CAP_FRACTION * self.initial_capital
        reason = None
        if not d['accepted']: reason='decision_rejected'
        elif observed > d['earliest_exec_ts']+60: reason='no_valid_post_latency_book'
        elif processed_at > d['earliest_exec_ts']+60: reason='execution_processing_timeout'
        elif policy=='P1' and any(p['market']==d['market'] for p in open_positions): reason='single_open_market'
        elif policy in ('P2','P2R','PC') and event_used >= event_cap-1e-9: reason='event_cap'
        elif cash <= 0: reason='cash_shortage'
        available = None
        reserved = 0.
        alloc = None
        if policy == 'TARGET50' and not reason:
            # Dynamic sizing from state that exists now: cash, open committed cost, equity = cash + committed. Nothing future.
            committed_now = sum(p['total_acquisition_cost'] for p in open_positions)
            related = self._related_group(d['market'])
            group_used = sum(p['total_acquisition_cost'] for p in open_positions if self._related_group(p['market']) == related) if related else 0.
            equity = cash + committed_now
            per_cap = POSITION_FRACTION * equity
            reserved = self._reserved_for_better(d, arm, observed, per_cap)
            alloc = target_budget(equity=equity, cash=cash, committed=committed_now, event_used=event_used, group_used=group_used,
                                  group_known=bool(related), reserved=reserved)
            if alloc['blocked_reason']:
                reason = alloc['blocked_reason']
        if policy == 'PC' and not reason:
            reserved = self._reserved_for_better(d, arm, observed, allocation)
            if cash - reserved <= 0:
                reason = 'cash_reserved_for_better_ranked'
        if reason:
            result = {'executed':False,'reason':reason}
        else:
            budget = min(cash - reserved, max(0., event_cap-event_used) if policy=='P2' else cash - reserved)  # P2R sizes in full, then rejects below
            if alloc is not None:
                budget = alloc['budget']
            available = dict(book)
            used = {r['price']:r['qty'] for r in self.db.execute('SELECT price,qty FROM liquidity WHERE arm=? AND book_id=?', (arm,book_id))}
            available['asks'] = [[p, max(0., q-used.get(float(p),0.))] for p,q in book['asks']]
            result = execute(d, available, observed, accepting, budget, min_shares,
                             notional_target=None if alloc is not None else allocation, max_age=self.execution_book_max_age)
            result['allocation_basis'] = (f"TARGET50: up to ${budget:.2f} acquisition cost incl. fees, set by {alloc['binding']}; partial if depth constrained"
                                          if alloc is not None else f'up to ${allocation:g} pre-fee notional; partial if depth or cash constrained')
            current_info=d.get('current_market_info') or {}
            if result['executed'] and current_info.get('verified'):
                rate=current_info['fee_rate']
                result['current_fee_estimate_unrounded'] = sum(q*rate*p*(1-p) for p,q in result['levels'])
                result['current_fee_estimate_note'] = 'cross-checked curve; rounding and timing not verified'
            else:
                result['current_fee_estimate_unrounded'] = None
            if result['executed'] and policy in ('P2R','PC') and event_used+result['total_acquisition_cost'] > event_cap+1e-9:
                result.update(executed=False, reason='event_cap')
            if result['executed'] and result['total_acquisition_cost'] > budget:
                result.update(executed=False, reason='rounding_exceeds_available_budget')
            if not result['executed'] and cash < allocation and result['reason']=='insufficient_depth_or_budget' and alloc is None: result['reason']='cash_shortage_or_insufficient_depth'
            if alloc is not None and not result['executed'] and result['reason']=='insufficient_depth_or_budget':
                # depth under the ceiling suffices but the allowed budget buys fewer than the minimum quantity: a sizing limit, not a depth one
                depth_shares = sum(float(q) for p,q in available['asks'] if d.get('ceiling') is not None and float(p)<=d['ceiling']+1e-12)
                if depth_shares >= min_shares: result['reason']='budget_below_minimum_size'
        parsed = _book(book,observed,self.execution_book_max_age) if book else None
        if alloc is not None or (policy == 'TARGET50' and reason):
            record = dict(alloc) if alloc is not None else {'blocked_reason': reason}
            if alloc is not None and result.get('executed'):
                record['cost'] = result['total_acquisition_cost']
                record['depth_limited'] = result['total_acquisition_cost'] < alloc['budget'] - 1e-9
                record['committed_after'] = alloc['committed_before'] + result['total_acquisition_cost']
            result['allocation'] = record
        result['observation_mode'] = (book or {}).get('observation_mode', 'first_row_in_window')
        result.setdefault('execution_observed_ts',observed)
        result['execution_processed_at'] = processed_at
        result.setdefault('earliest_exec_ts',d['earliest_exec_ts'])
        result['observation_id'] = book_id if parsed else None
        result['price_ceiling'] = d.get('ceiling')
        result['observed_ask'] = parsed[1][0][0] if parsed else None
        result['observed_depth_under_ceiling'] = (sum(q for p,q in parsed[1] if d.get('ceiling') is not None and p<=d['ceiling']+1e-12) if parsed else None)
        result['remaining_depth_under_ceiling'] = (sum(float(q) for p,q in available['asks'] if d.get('ceiling') is not None and float(p)<=d['ceiling']+1e-12) if available else None)
        result['observation_protocol'] = book.get('protocol','unspecified') if parsed else None
        result['market_accepting'] = bool(accepting)
        selected = next((c for c in d.get('candidates',[]) if c.get('side')==d.get('side')),None)
        result['decision_to_execution_ask_change'] = (result['observed_ask']-selected['ask'] if parsed and selected else None)
        result['average_execution_price'] = (result['acquisition_notional']/result['shares'] if result.get('executed') and result.get('shares') else None)
        result['depth_slippage_per_share'] = (result['average_execution_price']-result['observed_ask'] if result['average_execution_price'] is not None and parsed else None)
        result['quantity_precision'] = 'unverified; fractional paper quantity'
        self.db.execute('INSERT INTO executions VALUES (?,?)', (decision_id,dumps(result)))
        if result['executed']:
            position = dict(result, market=d['market'], event_id=d['event_id'], arm=arm, token_id=d.get('token_id'), opened_at=processed_at)
            self.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)', (decision_id,arm,d['market'],d['event_id'],dumps(position)))
            updated = self.db.execute('UPDATE cash SET amount=amount-? WHERE arm=? AND amount>=?', (result['total_acquisition_cost'],arm,result['total_acquisition_cost']))
            if updated.rowcount != 1:
                raise RuntimeError('cash invariant violation')
            for p,q in result['levels']:
                self.db.execute('INSERT INTO liquidity VALUES (?,?,?,?) ON CONFLICT(arm,book_id,price) DO UPDATE SET qty=qty+excluded.qty', (arm,book_id,p,q))
        return result

    def _related_group(self, market_id):
        """Verified related-event group of a market, or None. The archive carries no such identity, so this is None there
        and the related-group limit is inactive (reported as such); a slug family is NOT treated as a verified group."""
        row = self.db.execute('SELECT metadata FROM markets WHERE id=?', (market_id,)).fetchone()
        value = json.loads(row[0]).get('related_event') if row else None
        return str(value) if value else None

    @staticmethod
    def uncertainty_adjusted_edge(decision):
        """Edge of the chosen side using the lower-confidence probability: ev_at(p - k*se, ask, rate). Known at decision time."""
        chosen = next((c for c in decision.get('candidates', []) if c.get('side') == decision.get('side')), None)
        if not chosen or decision.get('se') is None:
            return float('-inf')
        return ev_at(max(0., chosen['probability'] - decision['se']), chosen['ask'], decision.get('rate', 0.))

    def _reserved_for_better(self, d, arm, observed, allocation):
        """Cash to hold back for decided, scheduled, better-ranked acquisitions of this arm.

        Only decisions already made (earliest_exec_ts <= observed) and not yet executed count, so no future
        information is used. Ties break on the decision id for determinism.
        """
        mine = (self.uncertainty_adjusted_edge(d), d['market'] + ':' + d['horizon'])
        reserved = 0.
        for row in self.db.execute('SELECT id,payload FROM decisions WHERE arm=?', (arm,)):
            other = json.loads(row['payload'])
            if (not other.get('accepted') or row['id'] == f"{arm}:{d['market']}:{d['horizon']}"
                    or other['earliest_exec_ts'] > observed or other['earliest_exec_ts'] + 60 < observed):
                continue
            if self.db.execute('SELECT 1 FROM executions WHERE id=?', (row['id'],)).fetchone():
                continue
            theirs = (self.uncertainty_adjusted_edge(other), other['market'] + ':' + other['horizon'])
            if theirs[0] > mine[0] or (theirs[0] == mine[0] and theirs[1] < mine[1]):
                reserved += allocation
        return reserved

    def settle(self, position_id, evidence):
        # Lock before reading cash, exposure or settlement state. All writes and
        # decisions in this operation commit or roll back as one transaction.
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return self._settle_locked(position_id, evidence)

    def _settle_locked(self, position_id, evidence):
        """Apply synthetic test settlement only. Live redemption evidence is not yet implemented."""
        row = self.db.execute('SELECT * FROM positions WHERE id=?', (position_id,)).fetchone()
        if not row: raise KeyError(position_id)
        if row['settled']: return False
        market = json.loads(self.db.execute('SELECT metadata FROM markets WHERE id=?',(row['market'],)).fetchone()[0])
        if not (evidence.get('source') == 'synthetic' and evidence.get('final') is True and evidence.get('settlement_available') is True and evidence.get('received_at') and evidence.get('winning_token') in market['tokens']):
            return False
        p = json.loads(row['payload']); token = p.get('token_id')
        if token not in market['tokens']:
            return False
        payout = p['shares'] if token == evidence['winning_token'] else 0.
        settlement = dict(evidence, payout=payout, realized_pnl=payout-p['total_acquisition_cost'])
        self.db.execute('INSERT INTO settlements VALUES (?,?)',(position_id,dumps(settlement)))
        self.db.execute('UPDATE positions SET settled=1 WHERE id=?',(position_id,))
        self.db.execute('UPDATE cash SET amount=amount+? WHERE arm=?',(payout,row['arm']))
        return True

    def settle_ctf(self, position_id, proof):
        # Lock before reading cash, exposure or settlement state. All writes and
        # decisions in this operation commit or roll back as one transaction.
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return self._settle_ctf_locked(position_id, proof)

    def _settle_ctf_locked(self, position_id, proof):
        """Settle a controlled CTF position after complete recorded proof validation.

        In strict mode proof must be present in resolution_checks, written by the
        observation service. Confirmation is not inferred from Gamma alone.
        """
        import hashlib
        from appl.em1_paper.settlement import verify_binary_evidence, CTF
        row = self.db.execute('SELECT * FROM positions WHERE id=?', (position_id,)).fetchone()
        if not row:
            raise KeyError(position_id)
        if row['settled']:
            return False
        log, receipt = proof.get('log', {}), proof.get('receipt', {})
        matches = [x for x in receipt.get('logs', []) if x.get('logIndex') == log.get('logIndex') and str(x.get('address','')).lower() == CTF]
        if receipt.get('status') != '0x1' or len(matches) != 1 or any(matches[0].get(k) != log.get(k) for k in ('data','topics','transactionHash','blockNumber')):
            return False
        if self.strict_observations:
            checks = self.db.execute('SELECT payload FROM resolution_checks WHERE market=?', (row['market'],)).fetchall()
            if not any(json.loads(x[0]).get('ctf_proof') == proof for x in checks):
                return False
        try:
            verified = verify_binary_evidence(log, proof['latest_block'], proof['market'], proof['received_at'])
        except (KeyError, TypeError, ValueError):
            return False
        p = json.loads(row['payload'])
        if verified['condition_id'] != row['market'].lower() or p.get('token_id') not in verified['token_payouts'] or verified['received_at'] < p['opened_at']:
            return False
        payout = p['shares'] * verified['token_payouts'][p['token_id']]
        settlement = {'source':'ctf_finalized_log', 'received_at':verified['received_at'],
                      'proof_sha256':hashlib.sha256(dumps(proof).encode()).hexdigest(),
                      'payout':payout, 'payout_fraction':verified['token_payouts'][p['token_id']],
                      'realized_pnl':payout-p['total_acquisition_cost']}
        self.db.execute('INSERT INTO settlements VALUES (?,?)', (position_id,dumps(settlement)))
        self.db.execute('UPDATE positions SET settled=1 WHERE id=? AND settled=0', (position_id,))
        self.db.execute('UPDATE cash SET amount=amount+? WHERE arm=?', (payout,row['arm']))
        return True

    def settle_onchain(self, position_id, proof):
        """Settle from a finalized on-chain resolution log whose receipt matches (no API metadata needed)."""
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return self._settle_onchain_locked(position_id, proof)

    def _settle_onchain_locked(self, position_id, proof):
        import hashlib
        from appl.em1_paper.settlement import CTF
        from appl.multi_strategy.negrisk import verifier_for
        row = self.db.execute('SELECT * FROM positions WHERE id=?', (position_id,)).fetchone()
        if not row:
            raise KeyError(position_id)
        if row['settled']:
            return False
        log, receipt = proof.get('log', {}), proof.get('receipt', {})
        matches = [x for x in receipt.get('logs', []) if x.get('logIndex') == log.get('logIndex') and str(x.get('address', '')).lower() == CTF]
        if receipt.get('status') != '0x1' or len(matches) != 1 or any(matches[0].get(k) != log.get(k) for k in ('data', 'topics', 'transactionHash', 'blockNumber')):
            return False
        try:
            verified = verifier_for(proof.get('structure'))(log, proof['latest_block'], proof['condition_id'], proof['tokens'], proof['received_at'])
        except (KeyError, TypeError, ValueError):
            return False
        p = json.loads(row['payload'])
        if verified['condition_id'] != row['market'].lower() or p.get('token_id') not in verified['token_payouts'] or verified['received_at'] < p['opened_at']:
            return False
        payout = p['shares'] * verified['token_payouts'][p['token_id']]
        settlement = {'source': 'ctf_finalized_log_onchain', 'received_at': verified['received_at'],
                      'proof_sha256': hashlib.sha256(dumps(proof).encode()).hexdigest(),
                      'block_number': verified['block_number'], 'payout': payout,
                      'payout_fraction': verified['token_payouts'][p['token_id']],
                      'realized_pnl': payout - p['total_acquisition_cost'],
                      # verification time is `received_at` (today); capital becomes available at the historical instant below
                      'verified_at': verified['received_at'], 'historical_available_at': proof.get('historical_available_at')}
        self.db.execute('INSERT INTO settlements VALUES (?,?)', (position_id, dumps(settlement)))
        self.db.execute('UPDATE positions SET settled=1 WHERE id=? AND settled=0', (position_id,))
        self.db.execute('UPDATE cash SET amount=amount+? WHERE arm=?', (payout, row['arm']))
        return True

    def report(self, arm, now):
        cash = self.db.execute('SELECT amount FROM cash WHERE arm=?', (arm,)).fetchone()[0]
        position_rows = self.db.execute('SELECT id,payload,settled FROM positions WHERE arm=?', (arm,)).fetchall()
        all_positions = [(r['id'], json.loads(r['payload']), bool(r['settled'])) for r in position_rows]
        positions = [p for _, p, done in all_positions if not done]
        settled = [(json.loads(r['payload']), json.loads(r['position'])) for r in self.db.execute(
            'SELECT s.payload, p.payload AS position FROM settlements s JOIN positions p ON p.id=s.id WHERE p.arm=?', (arm,))]
        executions = [json.loads(r[0]) for r in self.db.execute(
            'SELECT e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?', (arm,))]
        fills = [x for x in executions if x.get('executed')]
        committed = sum(p['total_acquisition_cost'] for p in positions)
        realized = sum(s['realized_pnl'] for s, _ in settled)
        proceeds = sum(s['payout'] for s, _ in settled)
        cost_breakdown = realized_cost_breakdown(settled)
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO marks VALUES (?,?,?,?,?)', (arm, now, cash, committed, realized))
        marks = self.db.execute('SELECT * FROM marks WHERE arm=? ORDER BY ts', (arm,)).fetchall()
        financial = None
        holdings = [s['received_at'] - p['opened_at'] for s, p in settled
                    if s.get('received_at') is not None and p.get('opened_at') is not None and s['received_at'] >= p['opened_at']]
        concentration = realized_concentration([
            {'event_id':p.get('event_id'), 'received_at':s['received_at'], 'realized_pnl':s['realized_pnl']}
            for s,p in settled])
        # The event-weighting rule must be fixed before signals and persisted with
        # them. Do not reconstruct weights from later outcomes or settlement order.
        if len(marks) >= 2:
            points = [{'timestamp':r['ts'], 'cash':r['cash'], 'marked_value':r['committed'],
                       'deployed_capital':r['committed'], 'realized_pnl':r['realized'], 'unrealized_pnl':0} for r in marks]
            transactions = [{'notional':x['acquisition_notional'], 'costs':x['fees']} for x in fills]
            weighted=[]
            if settled and all(p.get('decision_weight') is not None and p.get('total_acquisition_cost',0)>0 for _,p in settled):
                weighted=[{'return_per_dollar':s['realized_pnl']/p['total_acquisition_cost'],
                           'weight':p['decision_weight']*p['total_acquisition_cost']} for s,p in settled]
            # Activity is based on actual ledger event times, not whether P&L is zero.
            activity = [x.get('execution_processed_at',x.get('execution_observed_ts')) for x in fills] + [s.get('received_at') for s,_ in settled]
            financial = summarize(points, transactions, weighted, rejected=sum(not x.get('executed') for x in executions),
                                  activity_timestamps=activity if all(t is not None for t in activity) else None)
            financial['max_drawdown_cost_basis'] = financial['max_drawdown_marked']
            financial['drawdown_recovery_cost_basis'] = financial.pop('drawdown_recovery')
            financial['max_drawdown_marked'] = None
            financial['valuation_basis'] = 'cost basis; market-risk drawdown unavailable'
            financial['event_weighted_scope'] = 'settled positions only; unresolved positions excluded' if weighted else None
            financial['event_weighted_return_unavailable_reason'] = None if weighted else 'no settled positions or decision-time weights missing'
        from statistics import mean, median
        from appl.em1_paper.valuation import liquidation_estimate, latest_books, summarize_midpoint_history
        valuation_positions = [dict(p, id=ident) for ident,p,done in all_positions if not done and p.get('token_id') and p.get('shares')]
        books = latest_books(self.db,valuation_positions)
        liquidation = liquidation_estimate(valuation_positions,books,now)
        groups = {}
        unknown_group_exposure = 0.
        for position in positions:
            record = self.db.execute('SELECT metadata FROM markets WHERE id=?',(position['market'],)).fetchone()
            related = json.loads(record['metadata']).get('related_event') if record else None
            if related:
                groups[str(related)] = groups.get(str(related),0.) + position['total_acquisition_cost']
            else:
                unknown_group_exposure += position['total_acquisition_cost']
        # Missing or unverified current fees make net liquidation proceeds unknown.
        gross_values = [x['gross_proceeds'] for x in liquidation['positions'] if x['gross_proceeds'] is not None]
        gross = sum(gross_values) if gross_values else None
        midpoint_values = [x['theoretical_midpoint_value'] for x in liquidation['positions'] if x['theoretical_midpoint_value'] is not None]
        midpoint_complete = bool(positions) and len(midpoint_values)==len(positions)
        midpoint_equity = cash+sum(midpoint_values) if midpoint_complete else None
        midpoint_coverage = len(midpoint_values)/len(positions) if positions else None
        bid_coverage = liquidation['fully_observed']/len(positions) if positions else None
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO valuation_marks VALUES (?,?,?,?,?,?,?)',
                (arm,now,midpoint_equity if positions else cash,len(positions),midpoint_coverage,gross,bid_coverage))
        midpoint_history=[{'timestamp':r['ts'],'equity':r['equity'],'open_positions':r['open_positions'],
                           'midpoint_coverage':r['midpoint_coverage'],'gross_bid_proceeds':r['gross_bid_proceeds'],
                           'bid_coverage':r['bid_coverage']} for r in self.db.execute(
                               'SELECT * FROM valuation_marks WHERE arm=? ORDER BY ts',(arm,))]
        utilisation = time_weighted_utilization(
            [{'timestamp':r['ts'],'committed':r['committed']} for r in marks], now, self.initial_capital)
        return {'arm':arm, 'initial_equity':self.initial_capital, 'cost_basis_equity':cash+committed,
                'cash':cash, 'committed':committed, 'pending_positions':len(positions),
                'settled_positions':len(settled), 'realized_pnl':realized, 'settled_proceeds':proceeds,
                'realized_gross_pnl':cost_breakdown['gross_pnl'], 'realized_fees_assumed':cost_breakdown['assumed_fees'],
                'realized_cost_breakdown_unavailable_reason':cost_breakdown['reason'],
                'acquisition_notional':sum(x['acquisition_notional'] for x in fills),
                'acquisition_cost':sum(x['total_acquisition_cost'] for x in fills),
                'fees_assumed':sum(x['fees'] for x in fills),
                'realized_profit_concentration':concentration,
                'open_exposure_by_event':{event:sum(p['total_acquisition_cost'] for p in positions if p['event_id']==event) for event in sorted({p['event_id'] for p in positions})},
                'open_exposure_by_market':{market_id:sum(p['total_acquisition_cost'] for p in positions if p['market']==market_id) for market_id in sorted({p['market'] for p in positions})},
                'open_exposure_by_related_group':dict(sorted(groups.items())),
                'open_exposure_unknown_related_group':unknown_group_exposure,
                'average_holding_seconds':mean(holdings) if holdings else None,
                'median_holding_seconds':median(holdings) if holdings else None,
                'current_capital_utilization':committed/self.initial_capital, 'market_risk_drawdown':None,
                'capital_utilization':utilisation,
                'history':[{'timestamp':r['ts'],'cash':r['cash'],'committed':r['committed'],
                            'equity':r['cash']+r['committed'],'realized_pnl':r['realized']} for r in marks],
                'liquidation_value':None, 'observed_gross_liquidation_proceeds':gross,
                'theoretical_midpoint_equity':midpoint_equity,
                'theoretical_midpoint_coverage':midpoint_coverage,
                'theoretical_midpoint_note':'before liquidation fees; not an executable value',
                'theoretical_midpoint_history':midpoint_history,
                'sampled_theoretical_drawdown':summarize_midpoint_history(midpoint_history),
                'liquidation_valuation_coverage':bid_coverage,
                'liquidation_valuation':liquidation,
                'financial':financial}
