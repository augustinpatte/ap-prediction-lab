import numpy as np
import polars as pl
import pytest

from appl.audit.auditor import check_no_outcome_columns, truncation_invariance
from appl.features.build import build_features, rolling_prior_stats, trailing_percentile
from appl.strategies.registry import Columns, apply_variant, build_variants
from appl.validation.splits import (Holdout, HoldoutLocked, assign_splits, freeze, purge_for_training)
from appl.wallets.history import WalletUnavailable, add_wallet_features


def test_rolling_stats_use_only_prior_values():
    med, pct = rolling_prior_stats(np.array([1.0, 2, 3, 100]), window=10, min_prior=3)
    assert np.isnan(med[:3]).all() and med[3] == 2 and pct[3] == 1.0


def test_trailing_percentile_excludes_same_timestamp():
    times = np.array([1, 2, 3, 3])
    out = trailing_percentile(times, np.array([1.0, 2.0, 10.0, 0.0]), window=10, min_ref=2)
    assert out[2] == 1.0 and out[3] == 0.0      # both are compared with [1, 2] only


def test_features_refuse_outcome_columns(syn):
    with pytest.raises(ValueError, match="outcome"):
        build_features(syn["markets"].with_columns(pl.lit(1).alias("y")), syn["orders"], syn["obs"])
    assert check_no_outcome_columns(syn["features"])["passed"]


def test_truncation_invariance_on_synthetic(syn):
    cfg = {"percentile_window": 500, "min_prior_orders": 50, "vol_reference_window": 2000}
    probe = [v for v in build_variants() if v.family in ("S03", "S11", "S16")]
    res = truncation_invariance(syn["markets"], syn["orders"], syn["obs"], syn["features"], cfg, probe)
    assert res["passed"], res["detail"]


def test_truncation_audit_catches_a_planted_leak(syn):
    """The auditor must FAIL when a feature really does look ahead."""
    leaked = syn["features"].with_columns(
        pl.col("mid_pre").shift(-1).over("market_id").alias("mom_300"))
    cfg = {"percentile_window": 500, "min_prior_orders": 50, "vol_reference_window": 2000}
    res = truncation_invariance(syn["markets"], syn["orders"], syn["obs"], leaked, cfg, [])
    assert not res["passed"]


def test_strategy_rules_never_receive_outcomes(syn):
    assert not {"y", "resolved_ms", "status"} & set(syn["features"].columns)


def test_cooldown_and_mid_range(syn):
    v = next(v for v in build_variants() if v.experiment_id == "S01-abs250")
    F = Columns(syn["features"])
    rows, d = apply_variant(v, F, (0.05, 0.95), 300)
    assert ((F["mid_pre"][rows] >= 0.05) & (F["mid_pre"][rows] <= 0.95)).all()
    last = {}
    for r, side in zip(rows, d):
        key = (F["market_id"][r], int(side))
        assert F["t_ms"][r] - last.get(key, -1e18) >= 300_000
        last[key] = F["t_ms"][r]


def wallet_frame():
    rows = [(1000, "m1", "c1", "x", "w", 1, 0.40, 100.0), (2000, "m2", "c2", "x", "w", 1, 0.50, 100.0),
            (6000, "m3", "c3", "x", "w", -1, 0.50, 500.0), (9000, "m3", "c3", "x", None, 1, 0.5, 1.0)]
    cols = ("t_ms", "market_id", "cluster_id", "category", "wallet", "side", "vwap", "notional")
    return pl.DataFrame([dict(zip(cols, r)) for r in rows])


def test_wallet_skill_only_counts_markets_resolved_before_the_decision():
    outcomes = pl.DataFrame({"market_id": ["m1", "m2", "m3"], "y": [1, 1, 0], "resolved_ms": [5000, 6000, 7000]})
    f = add_wallet_features(wallet_frame(), outcomes, min_prior_trades=2)
    assert f["w_events"].to_list()[:3] == [0, 0, 1]             # m2 resolves AT t=6000: not yet known
    assert f["w_skill"][2] == pytest.approx((1 - 0.40) / (1 + 10))
    assert f["w_rel_size"][2] == pytest.approx(5.0)
    assert f["w_skill"][3] is None                               # no wallet, no attribution


def test_wallet_features_require_identifiers():
    with pytest.raises(WalletUnavailable):
        add_wallet_features(wallet_frame().with_columns(pl.lit(None, pl.Utf8).alias("wallet")),
                            pl.DataFrame({"market_id": [], "y": [], "resolved_ms": []}))


def test_wallet_features_unchanged_by_later_outcomes(syn):
    F = syn["features"]
    full = add_wallet_features(F, syn["outcomes"])
    T = int(F["t_ms"].quantile(0.5))
    early = add_wallet_features(F.filter(pl.col("t_ms") <= T), syn["outcomes"].filter(pl.col("resolved_ms") < T))
    a = full.filter(pl.col("t_ms") <= T)
    for c in ("w_skill", "w_events", "w_rel_size"):
        np.testing.assert_allclose(a[c].cast(pl.Float64).to_numpy(), early[c].cast(pl.Float64).to_numpy())


def toy_markets():
    ids = [f"m{i}" for i in range(20)]
    markets = pl.DataFrame({"market_id": ids, "cluster_id": [f"c{i // 2}" for i in range(20)],
                            "open_ms": list(range(20)), "category": ["x"] * 20})
    outcomes = pl.DataFrame({"market_id": ids, "resolved_ms": [100 + i for i in range(20)], "y": [1] * 20})
    return markets, outcomes


def test_split_is_chronological_and_never_divides_an_event():
    markets, outcomes = toy_markets()
    s = assign_splits(markets, outcomes, {"development": 0.6, "validation": 0.2, "final": 0.2})
    assert s["split"].to_list() == ["development"] * 6 + ["validation"] * 2 + ["final"] * 2
    j = markets.join(s, on="cluster_id")
    assert j.group_by("cluster_id").agg(pl.col("split").n_unique())["split"].max() == 1
    assert purge_for_training(outcomes, 105).height == 5


def test_holdout_opens_once_and_only_for_untampered_non_empty_candidates(tmp_path):
    (tmp_path / "p").mkdir()
    pl.DataFrame({"market_id": ["a"], "y": [1]}).write_parquet(tmp_path / "p" / "outcomes_final.parquet")
    from appl.ingestion.storage import sha256_file
    digest = sha256_file(tmp_path / "p" / "outcomes_final.parquet")
    h = Holdout(tmp_path / "p", tmp_path / "ledger.jsonl")
    frozen = tmp_path / "frozen.json"
    freeze([], frozen, {})
    with pytest.raises(HoldoutLocked, match="sealed"):
        h.release(frozen, digest)
    freeze([{"experiment_id": "x"}], frozen, {})
    frozen.write_text(frozen.read_text().replace('"x"', '"y"'))
    with pytest.raises(HoldoutLocked, match="modified"):
        h.release(frozen, digest)
    freeze([{"experiment_id": "x"}], frozen, {})
    assert h.release(frozen, digest).height == 1
    with pytest.raises(HoldoutLocked, match="already used"):
        h.release(frozen, digest)
