"""Synthetic integration of input freezing, chronology, training and execution."""
import polars as pl
import pytest
from appl.v3 import fingerprint as F, pipeline as P, walkforward as W


def setup_data(cfg):
    d = cfg.path('data', 'processed', 'priceset')
    d.mkdir(parents=True)
    t = 1_700_000_000
    rows = []
    for i in range(3):
        rows.append({'cid': str(i), 'calib': True, 'split': 'development' if i < 2 else 'validation',
                     'horizon': '1h', 't': t + i * 700_000, 'E': t + i * 700_000 + 3600,
                     'event_id': str(i), 'category': 'other', 'p': .4, 'age_s': 5,
                     'market_age_days': 1., 'vol_72h': .1, 'actfrac_72h': .5})
    pl.DataFrame(rows).write_parquet(d / 'observations.parquet')
    pl.DataFrame({'cid': ['0','1','2'], 'closed_ts': [t+4000,t+704000,t+1404000]}).write_parquet(d / 'markets.parquet')
    pl.DataFrame({'cid': ['0','1','2'], 'y_first': [1,0,1], 'status': ['ok']*3}).write_parquet(d / 'outcomes_research.parquet')
    pl.DataFrame({'cid': ['0','1','2'], 'outcome_known_ts': [t+5000, t+2_000_000, None],
                  'source': ['resolution','resolution',None]}).write_parquet(d / 'outcome_availability.parquet')
    s = pl.DataFrame({'cid': ['0','1','2'], 't': [t+120,t+700120,t+1400120], 'p': [.4,.4,.4]})
    for name in ['daily','hourly','five']:
        s.write_parquet(d / f'series_{name}.parquet')
    return d, t


def test_complete_strict_pipeline_fails_closed_and_checks_material_inputs(tmp_cfg):
    d, t = setup_data(tmp_cfg)
    pool = P.load_pool(tmp_cfg)
    assert W.known_before(pool, t + 1_400_000, 0)['cid'].to_list() == ['0']
    costs = {'base_half_spread': .01, 'fee_rate_by_category': {'other': 0.0}}
    bands = [(0.,1.,.01)]
    rules = {'costs': costs, 'bands': bands, 'latency_s': 60, 'k': 1., 'fee_mult': 1., 'spread_mult': 1.,
             'embargo_days': 0, 'regime': False, 'min_train': 1, 'max_wait_s': tmp_cfg.execution.base.max_wait_seconds}
    fp = P.evaluation_fingerprint(tmp_cfg, rules)
    result = P.walk_forward(tmp_cfg, costs, bands, 60, embargo_days=0, min_train=1, frozen_fingerprint=fp)
    assert result.height == 3
    assert result.filter(pl.col('market_id') == '2')['reason'][0] != 'no_model_for_horizon'
    pl.DataFrame({'cid':['0'], 't':[t], 'p':[.9]}).write_parquet(d / 'series_five.parquet')
    with pytest.raises(F.FingerprintMismatch, match='series_five'):
        P.walk_forward(tmp_cfg, costs, bands, 60, embargo_days=0, min_train=1, frozen_fingerprint=fp)


def test_ambiguous_and_missing_outcome_times_fail_closed(tmp_cfg):
    d, t = setup_data(tmp_cfg)
    pl.DataFrame({'cid':['0','0'], 'outcome_known_ts':[t+10,t+20], 'source':['a','b']}).write_parquet(d / 'outcome_availability.parquet')
    with pytest.raises(ValueError, match='duplicate'):
        P.load_pool(tmp_cfg)
    (d / 'outcome_availability.parquet').unlink()
    with pytest.raises(ValueError, match='outcome_known_ts'):
        P.load_pool(tmp_cfg)
