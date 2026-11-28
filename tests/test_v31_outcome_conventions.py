"""Outcome mapping and sign conventions (audit finding 16 and the 'incorrect outcome mapping' requirement)."""
import json
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from appl.calibration import tables as T
from appl.priceset.build import parse_outcome

ROOT = Path(__file__).resolve().parents[1]


def test_complementary_contract_has_the_opposite_signed_gap_in_every_row():
    d = pl.DataFrame({"p": [0.30, 0.70, 0.55], "y": [1.0, 0.0, 1.0]})
    a, b = T.contract_view(d, "A"), T.contract_view(d, "B")
    gap_a, gap_b = (a["z"] - a["q"]).to_numpy(), (b["z"] - b["q"]).to_numpy()
    assert np.allclose(gap_a, -gap_b)                                  # hand check: A: 1-0.30=+0.70 ; B: 0-0.70=-0.70
    assert gap_a[0] == pytest.approx(0.70) and gap_b[0] == pytest.approx(-0.70)


def test_outcome_mapping_first_listed_outcome_wins_when_its_price_settles_at_one():
    assert parse_outcome('["1", "0"]', True)[0] == 1 and parse_outcome('["0", "1"]', True)[0] == 0
    assert parse_outcome('["1", "0"]', False)[0] is None               # not closed: no outcome
    assert parse_outcome('["0.5", "0.5"]', True)[0] is None            # unresolved or tied: never forced into 0 or 1


@pytest.mark.skipif(not (ROOT / "data/derived/leads.json").exists(), reason="derived lead file not present (data/ is git-ignored)")
def test_every_stored_lead_has_a_mirror_with_the_opposite_sign_and_the_v3_narrative_matches_the_data():
    """LIVE-DATA test (reads data/derived/leads.json). L1-L3: side B above its price => mirror A below its price. L4-L5: favourites
    ABOVE their price. The V3 report said the opposite for both groups."""
    L = json.loads((ROOT / "data/derived/leads.json").read_text())["leads"]
    for name, v in L.items():
        est, mir = v["pooled_dev_val"]["diff_est"], v["mirror"]["result"]["diff_est"]
        assert np.sign(est) == -np.sign(mir), name
    assert all(L[k]["pooled_dev_val"]["diff_est"] > 0 for k in L)                  # every named cell: outcome frequency above price
    for k in ("L1_sideB_60_30d", "L2_sideB_70_24h", "L3_sideB_70_6h"):
        assert L[k]["mirror"]["side"] == "A" and L[k]["mirror"]["result"]["diff_est"] < 0   # first-listed A at 25-45 percent wins LESS often than priced
    for k in ("L4_sideA_90_72h", "L5_sideA_98_72h"):
        assert L[k]["pooled_dev_val"]["diff_est"] > 0                              # heavy favourites won slightly MORE often than priced


def test_the_corrected_note_in_the_generator_no_longer_contains_the_reversed_statements():
    src = (ROOT / "src/appl/v3/leads.py").read_text()
    assert "wins more often than priced'; L4" not in src and "favourites win slightly too rarely" not in src
