import numpy as np

from appl.wallet_accounting import b2_analysis as A


def wallet(i, ret_early, ret_late, n=300):
    ps = [{"t": k, "pnl": (ret_early if k < n else ret_late) * 10.0, "cost": 10.0} for k in range(2 * n)]
    return {"wallet": f"w{i}", "positions": ps}


def test_persistence_detects_stable_wallet_returns_and_is_marked_as_accounting_not_skill():
    rng = np.random.default_rng(0)
    ws = []
    for i in range(30):
        r = rng.normal(0, 0.05)
        ws.append(wallet(i, r, r + rng.normal(0, 0.005)))
    out = A.persistence(ws)
    assert out["spearman_rho_early_vs_late"] > 0.8 and out["status"].startswith("PERSISTENT_IN_SAMPLE_NOT_SKILL")
    assert "forecasting skill" in out["caution"]


def test_persistence_finds_nothing_when_halves_are_unrelated_and_refuses_tiny_samples():
    rng = np.random.default_rng(1)
    ws = [wallet(i, rng.normal(0, 0.05), rng.normal(0, 0.05)) for i in range(40)]
    assert abs(A.persistence(ws)["spearman_rho_early_vs_late"]) < 0.4
    assert A.persistence(ws[:3])["status"] == "UNDERPOWERED"


def test_wallets_with_too_few_positions_are_excluded_from_persistence():
    ws = [wallet(i, 0.1 + i * 0.01, 0.1 + i * 0.01, n=300) for i in range(6)] + [wallet(99, 0.1, 0.1, n=10)]
    assert A.persistence(ws)["n_wallets"] == 6
