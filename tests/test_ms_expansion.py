"""Experiment 2 machinery on SYNTHETIC data: reduced quote table equivalence, universe rules, bulk paging, registration."""
import json
import random
import shutil
from pathlib import Path

import polars as pl
import pytest

from appl.em1_paper.engine import Engine
from appl.em1_paper.settlement import USDC_E, binary_position_id
from appl.ingestion.http import ForbiddenRequest, assert_allowed
from appl.multi_strategy import expansion as X
from appl.multi_strategy import negrisk, runner
from appl.multi_strategy import settlement as S
from appl.multi_strategy.strategies import FavouriteBenchmark
from test_ms_pipeline import cell24, cid, table, toks

DAY = X.ts(X.COHORT_START)
SCHEMA = {'token_id': pl.Utf8, 'condition_id': pl.Utf8, 'ts': pl.Int64, 'local_ts': pl.Int64, 'bid': pl.Float64, 'ask': pl.Float64,
          'bid_size': pl.Float64, 'ask_size': pl.Float64}


def noisy_world(seed=7):
    rng = random.Random(seed)
    markets, rows = [], []
    for i in range(1, 9):
        end = DAY + 86400 + rng.randrange(0, 86400)
        horizons = ['72h', '24h', '6h', '1h']
        for k, token in enumerate(toks(i)):
            t = DAY + rng.randrange(0, 600)
            mid = rng.choice((.29, .31, .09, .91)) if k == 0 else None
            while t < DAY + 2 * 86400:
                a = (.30 + rng.choice((-.01, 0, .01))) if k == 0 else (.70 + rng.choice((-.01, 0, .01)))
                rows.append({'token_id': token, 'condition_id': cid(i), 'ts': int(t * 1000) - 5, 'local_ts': int(t * 1000), 'bid': round(a - .005, 4),
                             'ask': round(a + .005, 4), 'bid_size': 500., 'ask_size': float(rng.randrange(1, 900))})
                t += rng.choice((3, 20, 45, 200, 4000, 30000))
        markets.append({'id': cid(i), 'event_id': f'fam:{i % 5}', 'end': float(end), 'category': 'politics', 'tokens': toks(i), 'outcomes': ['o0', 'o1'],
                        'coverage': [DAY, DAY + 2 * 86400],
                        'covered_horizons': [h for h in horizons if DAY + 700 <= end - X.HORIZONS[h] < DAY + 2 * 86400]})
    return [m for m in markets if m['covered_horizons']], rows


def journals(tmp, markets, tbl):
    strategies = {'CAL70-24H': cell24(), 'B1-FAV-BENCH': FavouriteBenchmark()}
    rec = runner.run_all(markets, tbl, strategies, tmp, window=(DAY, DAY + 2 * 86400))
    out = {}
    for sid in strategies:
        for mode in runner.MODES:
            e = Engine(tmp / runner.db_name(sid, mode), None, arms=runner.arms_for(sid, mode), research_mode=True)
            out[sid, mode] = ([json.loads(r[0]) for r in e.db.execute('SELECT payload FROM decisions ORDER BY id')],
                              [json.loads(r[0]) for r in e.db.execute('SELECT payload FROM executions ORDER BY id')])
            e.close()
    return rec['combined_journal_sha256'], out


def test_replay_on_the_reduced_table_is_identical_to_replay_on_the_full_archive(tmp_path):
    markets, rows = noisy_world()
    full = pl.DataFrame(rows, schema=SCHEMA)
    paths = []
    for n, (lo, hi) in enumerate(((DAY, DAY + 86400), (DAY + 86400, DAY + 2 * 86400))):
        p = tmp_path / f'day{n}.parquet'
        full.filter((pl.col('local_ts') >= lo * 1000) & (pl.col('local_ts') < hi * 1000)).sample(fraction=1., shuffle=True, seed=n).write_parquet(p)
        paths.append(p)
    small = X.reduce_quotes(paths, markets)
    assert small.height < full.height / 3
    a = journals(tmp_path / 'full', markets, X.quote_table(full, markets, 'a' * 64))
    b = journals(tmp_path / 'small', markets, X.quote_table(small, markets, 'a' * 64))
    assert any(e.get('executed') for d in a[1].values() for e in d[1])
    assert a == b


def used(**kw):
    return {'prior_conditions': set(), 'prior_tokens': set(), 'exp1': set(), 'exp1_families': set(), 'chain': set()} | kw


def test_universe_admits_by_token_structure_and_ignores_the_provider_flag():
    cover = {'politics': (DAY, DAY + 86400), 'weather': (DAY, DAY + 86400)}
    end_ms = int((DAY + 90_000) * 1000)
    wcol = [binary_position_id(cid(2), i, negrisk.WRAPPED_COLLATERAL) for i in (1, 2)]
    conditions, known = {}, {}
    for c, tokens, flag, slug in ((cid(1), toks(1), 1, 'a-b-c-d-e'), (cid(2), wcol, 1, 'w-x-y-z'), (cid(3), ['5', '6'], 0, 'q-r'),
                                  (cid(4), toks(4), 0, 'old-fam-of-one'), (cid(5), toks(5), 0, 'm-n')):
        conditions[c] = {'tokens': {t: int(DAY * 1000) for t in tokens}, 'categories': {'politics'}}
        known[c] = {'condition_id': c, 'token_ids': tokens, 'neg_risk': flag, 'slug': slug, 'end_date': end_ms}
    del known[cid(5)]
    markets, excluded = X.build_universe(conditions, known, cover, used(exp1_families={'fam:old-fam-of-one'}))
    assert {m['id']: m['structure'] for m in markets} == {cid(1): negrisk.ORDINARY, cid(2): negrisk.NEGRISK}
    assert excluded == {'unsupported_token_structure': [cid(3)], 'slug_family_of_experiment_1': [cid(4)], 'no_metadata_within_request_budget': [cid(5)]}
    assert markets[0]['covered_horizons'] == ['24h', '6h']                    # 1h is due exactly at the end of the data: outside
    assert X.build_universe(conditions, known, cover, used(prior_conditions={cid(1)}))[1]['previously_studied'] == [cid(1)]


def test_coverage_stops_at_the_first_missing_day():
    parts = [('politics', d, None, None) for d in ('2026-11-16', '2026-11-17', '2026-11-19')]
    assert X.coverage_by_category(parts)['politics'] == (DAY - 86400, DAY + 86400)


def test_metadata_projection_drops_resolution_derived_flags():
    assert set(X.project({'condition_id': 'c', 'closed': True, 'active': False, 'winning_outcome': 'Yes'}, 'lookup')) == set(X.vike.MARKET_FIELDS) | {'via'}


def test_bulk_paging_keeps_only_wanted_rows_and_resumes(tmp_path):
    pages = [{'settlements': [{'condition_id': cid(1)}, {'condition_id': cid(9)}], 'has_more': True, 'next_cursor': 'c1'},
             {'settlements': [{'condition_id': cid(2)}], 'has_more': False, 'next_cursor': None}]
    seen = []

    def get(path, params):
        seen.append(params.get('cursor'))
        if len(seen) == 2:
            raise S.Stop('quota')
        return pages[0 if params.get('cursor') is None else 1]
    rows, complete, stopped, _, _ = X.bulk_pages(get, 0, 10, {cid(1), cid(2)}, tmp_path / 'b.json')
    assert set(rows) == {cid(1)} and not complete and stopped == 'quota'
    rows, complete, stopped, n, _ = X.bulk_pages(get, 0, 10, {cid(1), cid(2)}, tmp_path / 'b.json')
    assert set(rows) == {cid(1), cid(2)} and complete and stopped is None and seen == [None, 'c1', 'c1'] and n == 2


def test_a_condition_added_after_the_scan_is_never_declared_unresolved_by_it(tmp_path):
    page = {'settlements': [{'condition_id': cid(1)}, {'condition_id': cid(3)}], 'has_more': False, 'next_cursor': None}
    asked = []
    X.bulk_pages(lambda p, q: (asked.append(1) or page), 0, 10, {cid(1)}, tmp_path / 'b.json')
    rows, complete, _, _, scanned = X.bulk_pages(lambda p, q: (asked.append(1) or page), 0, 10, {cid(1), cid(3)}, tmp_path / 'b.json')
    assert complete and cid(3) not in rows and cid(3) not in scanned and len(asked) == 1      # no re-paging, no false 'no resolution'
    old = {'rows': {cid(1): {}}, 'cursor': 'x', 'complete': False, 'pages': 1, 'from_ms': 0}
    (tmp_path / 'old.json').write_text(json.dumps(old))
    assert X.bulk_pages(lambda p, q: pytest.fail('request'), 0, 10, {cid(1), cid(2)}, tmp_path / 'old.json')[4] == {cid(1)}


def test_a_condition_needing_a_request_does_not_block_those_already_answered(tmp_path):
    cache = S.ProofCache(tmp_path / 'p.jsonl')
    tokens = {cid(i): toks(i) for i in (1, 2, 3)}
    assert X.answered_first([cid(1), cid(2), cid(3)], {cid(3): {}}, False, set(), cache, tokens) == [cid(3), cid(1), cid(2)]
    assert X.answered_first([cid(1), cid(2)], {}, True, {cid(2)}, cache, tokens) == [cid(2), cid(1)]


def test_bulk_route_is_allowed_and_only_that_route():
    assert_allowed('https://data.vike.io/v1/polymarket/settlements/bulk')
    with pytest.raises(ForbiddenRequest):
        assert_allowed('https://data.vike.io/v1/polymarket/settlements/other')


def test_registration_is_written_once_and_hash_checked(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    for rel in ('config/preregistration_multi_strategy.yaml', 'config/preregistration_em1_economic.yaml', 'config/amendment_multi_strategy_A1_target50.yaml',
                'experiments/manifests/frozen_multi_strategy.json'):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(repo / rel, tmp_path / rel)
    (tmp_path / 'experiments/results').mkdir(parents=True)
    old = X.ROOT
    X.ROOT = tmp_path
    try:
        first = X.register(tmp_path)
        assert X.verify(tmp_path)['registration_hash'] == first['registration_hash']
        with pytest.raises(SystemExit, match='already registered'):
            X.register(tmp_path)
        p = tmp_path / X.PREREG_FILE
        p.write_text(p.read_text().replace('byte_cap: 1850000000', 'byte_cap: 9000000000'))
        with pytest.raises(SystemExit, match='hash'):
            X.verify(tmp_path)
    finally:
        X.ROOT = old
