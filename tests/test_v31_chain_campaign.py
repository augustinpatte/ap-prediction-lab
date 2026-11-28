"""V3.1 blockchain reconciliation logic with SYNTHETIC receipts. These tests prove the classification logic only; they are not
evidence that any live receipt matches any API row."""
import pytest

from appl.ingestion import rpc
from appl.v31 import chain_campaign as C

EX = rpc.EXCHANGE_ADDRESS
W = lambda *xs: "0x" + "".join(f"{x:064x}" for x in xs)
A = lambda a: "0x" + "0" * 24 + a[2:].lower()
TAKER, MAKER, TOKEN = "0x" + "11" * 20, "0x" + "22" * 20, 777


def matched(side, token, maker_amt, taker_amt, idx=1, taker=TAKER, addr=EX):
    return {"address": addr, "topics": [rpc.topic0(rpc.ORDERS_MATCHED_V2_SIG), "0x" + "aa" * 32, A(taker)], "data": W(side, token, maker_amt, taker_amt),
            "blockNumber": "0x10", "logIndex": hex(idx), "transactionHash": "0xtx"}


def filled(maker, side, token, maker_amt, taker_amt, idx=2, taker=TAKER):
    return {"address": EX, "topics": [rpc.topic0(rpc.ORDER_FILLED_V2_SIG), "0x" + "bb" * 32, A(maker), A(taker)],
            "data": W(side, token, maker_amt, taker_amt, 0, 0, 0), "blockNumber": "0x10", "logIndex": hex(idx), "transactionHash": "0xtx"}


def api_rows(shares=100.0, price=0.40, ts=1000, taker_wallet=TAKER):
    base = {"transaction_hash": "0xtx", "token_id": str(TOKEN), "condition_id": "c", "timestamp": ts}
    return [dict(base, proxy_wallet=taker_wallet, side="BUY", size=shares, price=price, role="taker"),
            dict(base, proxy_wallet=MAKER, side="SELL", size=shares, price=price, role="maker")]


def receipt(logs, status="0x1"):
    return {"status": status, "logs": logs, "transactionHash": "0xtx", "blockNumber": "0x10"}


GOOD = receipt([matched(0, TOKEN, 40_000_000, 100_000_000), filled(MAKER, 1, TOKEN, 100_000_000, 40_000_000)])


def test_exact_match():
    r = C.classify_tx(api_rows(), GOOD, 1000)
    assert r["class"] == "EXACT" and r["timestamp_equal"] and r["maker_logs_equal_api_maker_rows"]
    assert r["taker_class"] == "EXACT" and r["participant_reconciliation"] == "NOT_VERIFIED"


def test_maker_count_does_not_claim_participant_verification():
    rows = api_rows()
    rows[1]["proxy_wallet"] = "0x" + "99" * 20
    result = C.classify_tx(rows, GOOD, 1000)
    assert result["maker_logs_equal_api_maker_rows"]
    assert result["participant_reconciliation"] == "NOT_VERIFIED"
    assert result["maker_class"] == "DISCREPANCY"


def test_maker_amount_is_checked_and_duplicate_rows_not_given_fabricated_log_ids():
    rows = api_rows()
    rows[1]["size"] = 99
    assert C.classify_tx(rows, GOOD, 1000)["maker_class"] == "DISCREPANCY"
    f = C.decode_logs(GOOD)["filled"][0]
    rows = api_rows()[1:] * 2
    assert C.reconcile_makers(rows, [f, dict(f, log_index=3)], "0xtx")["execution_mapping"] == "AMBIGUOUS_DUPLICATES"


def test_within_documented_precision_is_a_separate_class_from_exact():
    r = C.classify_tx(api_rows(shares=100.000001, price=0.40), GOOD, 1000)         # API rounded the size at the 6th decimal: 1e-8 relative
    assert r["class"] == "EXACT" or r["class"] == "WITHIN_PRECISION"
    r2 = C.classify_tx(api_rows(shares=100.005, price=0.40), GOOD, 1000)           # 5e-5 relative: within the 1e-4 precision allowance
    assert r2["class"] == "WITHIN_PRECISION"


def test_a_different_taker_wallet_is_unexplained_and_never_forced_to_agree():
    r = C.classify_tx(api_rows(taker_wallet="0x" + "99" * 20), GOOD, 1000)
    assert r["class"] == "UNEXPLAINED" and r["taker_wallet_equal"] is False


def test_a_size_difference_beyond_precision_is_unexplained():
    assert C.classify_tx(api_rows(shares=120.0), GOOD, 1000)["class"] == "UNEXPLAINED"


def test_missing_receipt_failed_status_and_no_exchange_log_are_distinct_classes():
    assert C.classify_tx(api_rows(), None, None)["class"] == "MISSING_ON_CHAIN"
    assert C.classify_tx(api_rows(), receipt(GOOD["logs"], status="0x0"), 1000)["class"] == "RECEIPT_FAILED"
    assert C.classify_tx(api_rows(), receipt([]), 1000)["class"] == "NO_EXCHANGE_LOG"
    assert C.classify_tx([], GOOD, 1000)["class"] == "MISSING_IN_API"


def test_unrecognized_exchange_layout_and_wrong_receipt_are_not_missing_receipts():
    unknown = dict(matched(0, TOKEN, 1, 1), topics=["0x" + "ee" * 32])
    assert C.classify_tx(api_rows(), receipt([unknown]), 1000)["class"] == "UNSUPPORTED_LAYOUT"
    assert C.classify_tx(api_rows(), dict(GOOD, transactionHash="0xwrong"), 1000)["class"] == "RECEIPT_MISMATCH"


def test_two_orders_matched_in_one_transaction_is_ambiguous_not_guessed():
    two = receipt([matched(0, TOKEN, 40_000_000, 100_000_000, idx=1), matched(0, TOKEN, 10_000_000, 25_000_000, idx=3), filled(MAKER, 1, TOKEN, 1, 1)])
    r = C.classify_tx(api_rows(), two, 1000)
    assert r["class"] == "AMBIGUOUS" and "orders_matched=2" in r["why"]


def test_individual_multiple_fills_and_missing_fee_evidence():
    first = matched(0, TOKEN, 40_000_000, 100_000_000, idx=1)
    second = matched(0, TOKEN, 10_000_000, 25_000_000, idx=3)
    second['topics'][1] = '0x' + 'cc' * 32
    rows = api_rows() + [dict(api_rows()[0], size=25.0)]
    r = C.classify_tx(rows, receipt([first, second, filled(MAKER, 1, TOKEN, 100_000_000, 40_000_000)]), 1000)
    assert r['individual_orders']['matched_unique'] == 3
    assert r['individual_orders']['fees_compared'] == 0
    assert not r['individual_orders']['fees_complete']


def test_taker_fee_is_compared_only_when_matching_order_fill_exists():
    taker_fill = filled(TAKER, 0, TOKEN, 40_000_000, 100_000_000, idx=4)
    taker_fill['topics'][1] = '0x' + 'aa' * 32
    taker_fill['data'] = W(0, TOKEN, 40_000_000, 100_000_000, 50, 0, 0)
    rows = api_rows()
    rows[0]['fee_native_units'] = 50
    rows[1]['fee_native_units'] = 0
    result = C.classify_tx(rows, receipt(GOOD['logs'] + [taker_fill]), 1000)['individual_orders']
    assert result['matched_unique'] == 2 and result['fees_compared'] == 2 and result['fees_complete']
    rows[0]['fee_native_units'] = 49
    result = C.classify_tx(rows, receipt(GOOD['logs'] + [taker_fill]), 1000)['individual_orders']
    assert result['fee_mismatches'] == 1 and not result['fees_complete']


def test_api_timestamp_one_second_off_is_recorded_not_hidden():
    r = C.classify_tx(api_rows(ts=1001), GOOD, 1000)
    assert r["timestamp_equal"] is False and r["timestamp_diff_s"] == 1


def test_logs_of_other_contracts_and_unknown_layouts_are_counted_not_decoded_as_fills():
    weird = dict(matched(0, TOKEN, 1, 1), topics=["0x" + "ee" * 32, "0x" + "aa" * 32, A(TAKER)])         # known exchange, unknown event
    other = dict(matched(0, TOKEN, 1, 1), address="0x" + "33" * 20)
    d = C.decode_logs(receipt([weird, other, matched(0, TOKEN, 40_000_000, 100_000_000)]))
    assert d["unknown_layout_from_known_exchange"] == 1 and d["other_contract_logs"] == 1 and len(d["matched"]) == 1


def test_v1_layout_decoders_map_buy_and_sell_like_v2():
    bl = {"address": "0x4bfb41d5b3570defd03c39a9a4d8de6bd8b8982e", "topics": [rpc.topic0(rpc.ORDERS_MATCHED_V1_SIG), "0x" + "aa" * 32, A(TAKER)],
          "data": W(0, TOKEN, 40_000_000, 100_000_000), "blockNumber": "0x10", "logIndex": "0x1", "transactionHash": "0xtx"}
    d = rpc.decode_orders_matched_v1(bl)
    assert d["side"] == 0 and d["token_id"] == TOKEN                       # maker asset 0 = collateral: the taker BUYS the token
    sell = dict(bl, data=W(TOKEN, 0, 100_000_000, 40_000_000))
    assert rpc.decode_orders_matched_v1(sell)["side"] == 1
    assert rpc.EXCHANGES["0x4bfb41d5b3570defd03c39a9a4d8de6bd8b8982e"]["status"] == "documented"
    complementary = rpc.decode_orders_matched_v1(dict(bl, data=W(TOKEN, TOKEN + 1, 40_000_000, 100_000_000)))
    assert complementary['side'] is None and complementary['token_id'] is None
    assert complementary['maker_asset_id'] == TOKEN and complementary['taker_asset_id'] == TOKEN + 1


def test_campaign_stops_at_the_first_refusal_and_keeps_what_it_has(tmp_cfg):
    class Fake:
        label, bytes_downloaded, requests_made = "fake", 0, 0
        def call(self, method, params=None):
            self.requests_made += 1
            if self.requests_made > 3:
                raise rpc.RpcRefused("HTTP 410 Gone")
            return GOOD if method == "eth_getTransactionReceipt" else {"timestamp": hex(1000)}
    sample = [{"tx": f"0xt{i}", "rows": api_rows(), "ts": 1000, "month": "2026-01", "category": "x", "size_bin": 0} for i in range(5)]
    out = C.run_campaign(tmp_cfg, Fake(), sample)
    # calls: receipt+block for tx 0, receipt only for tx 1 (block cached), the 4th call is refused
    assert out["transactions_tested"] == 2 and out["stopped_by"].startswith("refused") and out["class_counts"] == {"EXACT": 2}


def test_absent_maker_evidence_and_repeated_log_indexes_are_not_verified():
    assert C.reconcile_makers([], [], '0xtx')['maker_class'] == 'NOT_COMPARABLE'
    f = C.decode_logs(GOOD)['filled'][0]
    assert C.reconcile_makers(api_rows()[1:] * 2, [f, f], '0xtx')['execution_mapping'] == 'INVALID_LOG_INDEX'
