from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services.shadow_candidate_adapter import (
    _bars_for_candidate,
    build_candle_time_index,
    build_research_dataset,
    composite_match_key,
    convert_candles,
    load_cost_profile,
    reconcile_portfolio_trades,
)
from app.services.shadow_outcome_engine import ShadowCostProfile


BACKEND = Path(__file__).resolve().parents[1]
FIXTURE = (
    BACKEND / "tests" / "fixtures"
    / "synthetic_broker_profile.test-only.json"
)
ICMARKETS = (
    BACKEND / "config"
    / "historical_broker_profile_icmarkets_global_raw_usd.reference.json"
)


def stamp(minutes=0):
    return (
        datetime(2025, 1, 6, tzinfo=timezone.utc)
        + timedelta(minutes=minutes)
    ).isoformat()


def candidate(**overrides):
    value = {
        "feed_key": "test:feed",
        "symbol": "EURUSD",
        "timeframe": "M5",
        "strategy_id": "test_strategy",
        "strategy_version": "1",
        "candidate_payload_version": "v1",
        "signal_time": stamp(),
        "direction": "BUY",
        "entry_reference": 1.1000,
        "stop_price": 1.0990,
        "target_price": 1.1020,
        "selection_eligible": True,
        "selected_for_portfolio": False,
        "executed_by_portfolio": False,
    }
    value.update(overrides)
    return value


def candle(
    minutes,
    *,
    bid_open=1.1000,
    bid_high=1.1010,
    bid_low=1.0995,
    bid_close=1.1000,
    ask_open=1.1001,
    ask_high=1.1011,
    ask_low=1.0996,
    ask_close=1.1001,
):
    return {
        "open_time": stamp(minutes),
        "bid_open": bid_open,
        "bid_high": bid_high,
        "bid_low": bid_low,
        "bid_close": bid_close,
        "ask_open": ask_open,
        "ask_high": ask_high,
        "ask_low": ask_low,
        "ask_close": ask_close,
    }


def costs():
    return ShadowCostProfile(
        profile_id="unit-test",
        profile_version="1",
        tick_size=0.00001,
        tick_value_per_lot=1.0,
        commission_per_lot_round_turn=7.0,
        slippage_price_per_side=0.00001,
    )


def test_load_official_synthetic_fixture_with_account_currency_fields():
    profile, metadata = load_cost_profile(FIXTURE, "EURUSD")
    assert profile.tick_value_per_lot == 1.0
    assert profile.commission_per_lot_round_turn == 7.0
    assert profile.slippage_price_per_side == 0.00003
    assert metadata["profile_sha256"]
    assert metadata["values"]["point"] == 0.00001


def test_icmarkets_reference_is_rejected_for_null_slippage_not_missing_aliases():
    with pytest.raises(ValueError) as error:
        load_cost_profile(ICMARKETS, "EURUSD")
    message = str(error.value)
    assert "slippage_price_per_side" in message
    assert "tick_value_per_lot" not in message
    assert "commission_per_lot_round_turn" not in message


def test_cost_profile_supports_canonical_runner_field_names(tmp_path):
    payload = {
        "profile_name": "canonical",
        "profile_version": 3,
        "symbols": {
            "EURUSD": {
                "point": 0.00001,
                "tick_size": 0.00001,
                "tick_value_per_lot": 1,
                "volume_min": 0.01,
                "volume_max": 100,
                "volume_step": 0.01,
                "slippage_price_per_side": 0.00002,
                "commission_per_lot_round_turn": 6,
            }
        },
    }
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    profile, _ = load_cost_profile(path, "EURUSD")
    assert profile.commission_per_lot_round_turn == 6


def test_cost_profile_rejects_missing_or_null_required_fields(tmp_path):
    payload = {
        "symbols": {
            "EURUSD": {
                "point": 0.00001,
                "tick_size": 0.00001,
                "tick_value_per_lot_account_currency": 1,
                "volume_min": 0.01,
                "volume_max": 100,
                "volume_step": 0.01,
                "slippage_price_per_side": None,
                "commission_per_lot_round_turn_account_currency": 7,
            }
        }
    }
    path = tmp_path / "incomplete.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="slippage_price_per_side"):
        load_cost_profile(path, "EURUSD")


def test_rejects_timestamp_without_timezone():
    with pytest.raises(ValueError, match="timestamp_timezone_missing"):
        convert_candles([{"open_time": "2025-01-06T00:00:00"}])


def test_rejects_missing_open_time():
    with pytest.raises(ValueError, match="open_time_missing"):
        convert_candles([{"time": stamp()}])


def test_rejects_invalid_timestamp():
    with pytest.raises(ValueError, match="timestamp_invalid"):
        convert_candles([{"open_time": "not-a-date"}])


def test_rejects_out_of_order_candles_without_sorting():
    with pytest.raises(ValueError, match="candles_not_chronological"):
        convert_candles([candle(5), candle(0)])


def test_rejects_duplicate_candle_timestamps():
    with pytest.raises(ValueError, match="duplicate_candle_timestamp"):
        convert_candles([candle(0), candle(0)])


def test_convert_candles_preserves_order_and_adds_time():
    result = convert_candles([candle(0), candle(5)])
    assert [row["time"] for row in result] == [stamp(0), stamp(5)]
    assert result[0]["open_time"] == stamp(0)


def test_bisect_slice_starts_at_signal_and_is_bounded_to_horizon_plus_two():
    index = build_candle_time_index([candle(i * 5) for i in range(30)])
    result = _bars_for_candidate(
        candidate(signal_time=stamp(25)),
        index,
        horizon_bars=4,
    )
    assert result[0]["time"] == stamp(25)
    assert len(result) == 6


def test_bisect_slice_is_shorter_at_end_of_data():
    index = build_candle_time_index([candle(i * 5) for i in range(5)])
    result = _bars_for_candidate(
        candidate(signal_time=stamp(20)),
        index,
        horizon_bars=10,
    )
    assert result[0]["time"] == stamp(20)
    assert len(result) == 1


def test_composite_match_key_uses_normalized_four_fields():
    key = composite_match_key(candidate(
        symbol="eurusd",
        direction="buy",
        signal_time="2025-01-06T03:00:00+03:00",
    ))
    assert key == ("EURUSD", "test_strategy", stamp(), "BUY")


def test_composite_match_key_rejects_missing_required_field():
    row = candidate()
    row.pop("strategy_id")
    assert composite_match_key(row) is None


@pytest.mark.parametrize(
    ("signal_time", "expected_reason"),
    [
        ("garbage", "candidate_invalid_signal_time_invalid"),
        ("2025-01-06T00:00:00", "candidate_invalid_signal_time_invalid"),
        (None, "candidate_invalid_signal_time_missing"),
    ],
)
def test_bad_signal_time_becomes_counted_invalid(signal_time, expected_reason):
    dataset = build_research_dataset(
        [candidate(signal_time=signal_time)],
        {"EURUSD": [candle(0), candle(5)]},
        {"EURUSD": costs()},
        horizon_bars=2,
    )
    assert dataset["outcomes"][0]["status"] == "INVALID"
    assert dataset["outcomes"][0]["invalid_reason"] == expected_reason
    assert dataset["summary"]["terminal_state_counts"]["INVALID"] == 1
    assert dataset["reconciliation"]["invalid_reason_counts"][expected_reason] == 1


def test_bad_candidate_between_valid_candidates_does_not_stop_evaluation():
    rows = [
        candidate(signal_time=stamp(0)),
        candidate(signal_time="garbage"),
        candidate(signal_time=stamp(10)),
    ]
    dataset = build_research_dataset(
        rows,
        {"EURUSD": [candle(0), candle(5), candle(10), candle(15)]},
        {"EURUSD": costs()},
        horizon_bars=2,
    )
    assert len(dataset["outcomes"]) == 3
    assert dataset["outcomes"][1]["status"] == "INVALID"
    assert dataset["outcomes"][1]["invalid_reason"] == (
        "candidate_invalid_signal_time_invalid"
    )
    assert dataset["outcomes"][0]["status"] != "INVALID"
    assert dataset["outcomes"][2]["status"] != "INVALID"
    assert dataset["summary"]["terminal_state_counts"]["INVALID"] == 1


def test_missing_symbol_candles_has_distinct_invalid_reason():
    dataset = build_research_dataset(
        [candidate()],
        {},
        {"EURUSD": costs()},
        horizon_bars=2,
    )
    outcome = dataset["outcomes"][0]
    assert outcome["status"] == "INVALID"
    assert outcome["invalid_reason"] == (
        "candidate_invalid_candles_missing_for_symbol"
    )
    assert dataset["reconciliation"]["invalid_reason_counts"][
        "candidate_invalid_candles_missing_for_symbol"
    ] == 1


def test_reconciliation_matches_only_exact_composite_keys():
    row = candidate()
    result = reconcile_portfolio_trades([row], [dict(row)])
    assert result["matched_count"] == 1
    assert result["match_key_fields"] == [
        "symbol", "strategy_id", "signal_time", "direction"
    ]


def test_reconciliation_marks_duplicate_candidate_keys_ambiguous():
    row = candidate()
    result = reconcile_portfolio_trades([row, dict(row)], [row])
    assert result["ambiguous_candidate_key_count"] == 1
    assert result["matched_count"] == 0


def test_reconciliation_marks_duplicate_trade_keys_ambiguous():
    row = candidate()
    result = reconcile_portfolio_trades([row], [row, dict(row)])
    assert result["ambiguous_trade_key_count"] == 1
    assert result["matched_count"] == 0


def test_missing_entry_reference_is_not_inferred_and_becomes_invalid():
    row = candidate()
    row.pop("entry_reference")
    dataset = build_research_dataset(
        [row],
        {"EURUSD": [candle(0), candle(5)]},
        {"EURUSD": costs()},
        horizon_bars=2,
    )
    assert dataset["candidates"][0]["entry_reference"] is None
    assert dataset["outcomes"][0]["status"] == "INVALID"


def test_missing_signal_bar_after_filter_is_distinct_invalid_and_counted():
    dataset = build_research_dataset(
        [candidate(signal_time=stamp(5))],
        {"EURUSD": [candle(0), candle(10), candle(15)]},
        {"EURUSD": costs()},
        horizon_bars=2,
    )
    outcome = dataset["outcomes"][0]
    assert outcome["status"] == "INVALID"
    assert outcome["invalid_reason"] == "candidate_invalid_signal_bar_missing"
    assert dataset["summary"]["terminal_state_counts"]["INVALID"] == 1
    assert dataset["reconciliation"]["invalid_reason_counts"][
        "candidate_invalid_signal_bar_missing"
    ] == 1


def test_dataset_returns_one_outcome_for_each_candidate():
    rows = [candidate(), candidate(signal_time=stamp(10))]
    dataset = build_research_dataset(
        rows,
        {"EURUSD": [candle(0), candle(5), candle(10), candle(15)]},
        {"EURUSD": costs()},
        horizon_bars=2,
    )
    assert len(dataset["candidates"]) == 2
    assert len(dataset["outcomes"]) == 2
    assert sum(dataset["summary"]["terminal_state_counts"].values()) == 2
