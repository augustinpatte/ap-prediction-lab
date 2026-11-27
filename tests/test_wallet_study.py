"""Wallet abnormal-behaviour instrument on synthetic tapes with known truth, plus point-in-time checks."""
import numpy as np
import polars as pl

from appl.features.build import build_features
from appl.synthetic.generator import generate
from appl.validation.dataset import trades_as_observations
from appl.wallets import abnormal, study
from appl.wallets.history import add_wallet_features


def tape(seed, informed_q, n_clusters=140):
    markets, orders, obs, outcomes = generate(seed, n_clusters=n_clusters, orders_per_market=260)
    rng = np.random.default_rng(seed + 1)
    n = orders.height
    # wallets with very different TYPICAL sizes; an informed trade is 12x the wallet's own typical size
    n_w = 120
    typical = np.exp(rng.normal(3.5, 1.3, n_w))
    wal = rng.integers(0, n_w, n)
    ab = rng.random(n) < 0.04
    size = typical[wal] * np.exp(rng.normal(0, 0.35, n)) * np.where(ab, 12.0, 1.0)
    y = dict(zip(outcomes["market_id"].to_list(), outcomes["y"].to_list()))
    mid = orders["market_id"].to_list()
    right = np.array([1 if y[m] == 1 else -1 for m in mid])
    side = np.where(ab & (rng.random(n) < informed_q), right, rng.choice([-1, 1], n))
    bid, ask = orders["pre_bid"].to_numpy(), orders["pre_ask"].to_numpy()
    px = np.where(side == 1, ask, bid)
    shares = size / np.where(side == 1, px, 1 - px)
    orders = orders.with_columns(pl.Series("side", side.astype(np.int8)), pl.Series("notional", size),
                                 pl.Series("shares", shares), pl.Series("vwap", px), pl.Series("last_px", px),
                                 pl.Series("wallet", [f"0xw{w:04d}" for w in wal]))
    feats = build_features(markets, orders, obs)
    feats = add_wallet_features(feats, outcomes)
    feats = abnormal.add_abnormal_features(feats)
    cl = sorted(markets["cluster_id"].to_list())
    cut = cl[int(len(cl) * 0.6)]
    splits = markets.select("market_id", "cluster_id").with_columns(
        pl.when(pl.col("cluster_id") < cut).then(pl.lit("development")).otherwise(pl.lit("validation")).alias("split"))
    return feats, outcomes, splits


from appl.config import Config
Cfg = Config()


def test_instrument_finds_planted_wallet_relative_information_and_nothing_in_the_null():
    for q, expect in ((0.5, True), (0.0, False)):
        feats, outcomes, splits = tape(11, q)
        st = study.WalletStudy(Cfg, feats, outcomes, splits, B=300)
        res = st.run()
        edge = {r["experiment_id"]: r for r in res["records"]}["W|W1_size|edge"]
        for s in ("development", "validation"):
            r = edge["results"][s]
            assert r.get("diff_n_clusters", 0) >= 20, (q, s, r)
            if expect:
                assert r["diff_lo"] > 0, (q, s, r)
            else:
                assert r["diff_lo"] < 0 < r["diff_hi"], (q, s, r)


def test_wallet_features_are_point_in_time():
    feats, outcomes, splits = tape(5, 0.3, n_clusters=30)
    base = abnormal.add_abnormal_features(feats.drop([c for c in feats.columns if c in
        ("size_z", "pos_before", "action", "conc_event", "conc_cat", "dir_change", "freq_ratio", "w_n_prior",
         "w_n_prior_markets", "w_first_seen_days")]))
    cut = int(np.quantile(base["t_ms"].to_numpy(), 0.6))
    trunc = abnormal.add_abnormal_features(feats.filter(pl.col("t_ms") <= cut).drop([c for c in feats.columns if c in
        ("size_z", "pos_before", "action", "conc_event", "conc_cat", "dir_change", "freq_ratio", "w_n_prior",
         "w_n_prior_markets", "w_first_seen_days")]))
    a = base.filter(pl.col("t_ms") <= cut).sort(["t_ms", "market_id", "seq"])
    b = trunc.sort(["t_ms", "market_id", "seq"])
    for c in ("size_z", "conc_event", "freq_ratio", "w_n_prior", "pos_before"):
        x, y = a[c].to_numpy().astype(float), b[c].to_numpy().astype(float)
        assert np.allclose(x, y, equal_nan=True), c
    assert a["action"].to_list() == b["action"].to_list()


def test_new_exposure_is_distinguished_from_reduction():
    rows = [("m", t, i, s, 1, sh, 0.5, 0.5, sh * 0.5, 0.5, 0.5, 1.0, 1.0, False, "0xa", None)
            for i, (t, s, sh) in enumerate([(1000, 1, 10.0), (2000, 1, 10.0), (3000, -1, 5.0), (4000, -1, 30.0)])]
    from appl.normalization.schema import ORDERS_SCHEMA
    cols = list(zip(*rows))
    o = pl.DataFrame({n: pl.Series(n, list(c), dtype=t) for (n, t), c in zip(ORDERS_SCHEMA.items(), cols)})
    o = o.with_columns(pl.lit("e1").alias("cluster_id"), pl.lit("other").alias("category"))
    r = abnormal.add_abnormal_features(o).sort("t_ms")
    assert r["action"].to_list() == ["open", "add", "reduce", "flip"]      # 5 of 20 shares: reduce; 30 > 15 left: flip
    assert r["dir_change"].to_list() == [False, False, True, False]


def test_causal_weights_are_known_at_signal_time():
    from appl.statistics.core import causal_weights
    w = causal_weights(["a", "b", "a", "a"])
    assert np.allclose(w, [1.0, 1.0, 10 / 11, 10 / 12])
