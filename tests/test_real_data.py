"""Checks on the real observations. Skipped when the data has not been ingested."""
import json

import polars as pl
import pytest

from appl.data_quality.reconcile import btc_outcomes_vs_binance, raw_vs_processed

from conftest import REPO

RAW = REPO / "data" / "raw" / "marketlens"
PROCESSED = REPO / "data" / "processed" / "marketlens"
pytestmark = pytest.mark.skipif(not (PROCESSED / "splits.parquet").exists(), reason="real data not ingested")


def test_sampled_raw_files_match_processed_totals(cfg):
    out = raw_vs_processed(RAW, PROCESSED, cfg.seed)
    assert out["markets_sampled"] == 60 and out["mismatching_markets"] == []


def test_bitcoin_outcomes_roughly_agree_with_an_external_price_tape():
    out = btc_outcomes_vs_binance(RAW, PROCESSED)
    assert out["checked"] > 300 and out["share_agree"] > 0.95
    assert out["median_abs_move_bp_disagreements"] < out["median_abs_move_bp_all"] / 3


def test_files_match_publisher_manifest():
    rec = json.loads((REPO / "experiments" / "manifests" / "marketlens_reconciliation.json").read_text())
    assert rec["all_match"] and len(rec["chapters"]) == 7


def test_no_final_outcome_in_research_tables():
    splits = pl.read_parquet(PROCESSED / "splits.parquet")
    final = set(splits.filter(pl.col("split") == "final")["market_id"].to_list())
    research = set(pl.read_parquet(PROCESSED / "outcomes_research.parquet")["market_id"].to_list())
    assert final and not final & research
    assert not (PROCESSED / "outcomes_all.parquet").exists()


def test_holdout_was_never_released():
    ledger = REPO / "experiments" / "holdout_ledger.jsonl"
    assert not ledger.exists() or ledger.read_text().strip() == ""
