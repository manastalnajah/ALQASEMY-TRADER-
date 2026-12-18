from __future__ import annotations

import csv
import gzip
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services.shadow_artifact_writer import write_shadow_artifacts
from app.services.shadow_candidate_adapter import build_research_dataset
from app.services.shadow_outcome_engine import ShadowCostProfile


def stamp(minutes=0):
    return (
        datetime(2025, 1, 6, tzinfo=timezone.utc)
        + timedelta(minutes=minutes)
    ).isoformat()


def candidate(direction="BUY", **overrides):
    base = {
        "feed_key": "test:feed",
        "symbol": "EURUSD",
        "timeframe": "M5",
        "strategy_id": "test_strategy",
        "strategy_version": "1",
        "candidate_payload_version": "v1",
        "signal_time": stamp(),
        "direction": direction,
        "entry_reference": 1.1000,
        "stop_price": 1.0990 if direction == "BUY" else 1.1010,
        "target_price": 1.1020 if direction == "BUY" else 1.0980,
    }
    base.update(overrides)
    return base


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


def cost_profile():
    return ShadowCostProfile(
        profile_id="artifact-test",
        profile_version="1",
        tick_size=0.00001,
        tick_value_per_lot=1.0,
        commission_per_lot_round_turn=7.0,
        slippage_price_per_side=0.00001,
    )


def make_dataset():
    # Continuous M5 candle sequence: 00:00, 00:05, ..., 00:30.
    # BUY signal at minute 0: target is reached in its entry candle.
    # SELL signal at minute 20: stop is reached in its entry candle.
    continuous_candles = [
        candle(0),
        candle(5, bid_high=1.1030, ask_high=1.1031),
        candle(10),
        candle(15),
        candle(20),
        candle(25, bid_high=1.1030, ask_high=1.1031),
        candle(30),
    ]

    buy = candidate("BUY", signal_time=stamp(0))
    sell = candidate(
        "SELL",
        signal_time=stamp(20),
        stop_price=1.1010,
        target_price=1.0980,
    )

    return build_research_dataset(
        [buy, sell],
        {"EURUSD": continuous_candles},
        {"EURUSD": cost_profile()},
        horizon_bars=2,
    )


def read_gzip_csv(path: Path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_writes_all_expected_artifacts_and_manifest_hashes(tmp_path):
    dataset = make_dataset()
    result = write_shadow_artifacts(dataset, tmp_path)

    expected = {
        "candidates.csv.gz",
        "outcomes.csv.gz",
        "reconciliation.json",
        "summary.json",
        "manifest.json",
    }
    assert expected == {path.name for path in tmp_path.iterdir()}

    manifest = json.loads(
        (tmp_path / "manifest.json").read_text(encoding="utf-8")
    )
    for name, details in manifest["artifacts"].items():
        digest = hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
        assert digest == details["sha256"]

    assert result["manifest_sha256"]


def test_csv_columns_are_union_of_all_record_keys(tmp_path):
    dataset = {
        "candidates": [{"a": 1}, {"b": 2}],
        "outcomes": [
            {"status": "INVALID"},
            {"status": "INVALID", "extra": "x"},
        ],
        "reconciliation": {},
        "summary": {
            "candidate_count": 2,
            "outcome_count": 2,
            "terminal_state_counts": {"INVALID": 2},
        },
    }

    write_shadow_artifacts(dataset, tmp_path)
    rows = read_gzip_csv(tmp_path / "candidates.csv.gz")

    assert set(rows[0]) == {"a", "b"}
    assert rows[0]["a"] == "1"
    assert rows[1]["b"] == "2"


def test_take_profit_and_stop_loss_round_trip_through_all_artifacts(tmp_path):
    dataset = make_dataset()

    statuses = [item["status"] for item in dataset["outcomes"]]
    assert statuses == ["TAKE_PROFIT", "STOP_LOSS"]

    for outcome in dataset["outcomes"]:
        assert outcome["entry_time"]
        assert outcome["entry_price"] > 0
        assert outcome["exit_time"]
        assert outcome["exit_price"] > 0
        assert outcome["label_available_at"]
        assert outcome["gross_pnl_per_lot"] is not None
        assert outcome["commission_per_lot"] is not None
        assert outcome["net_pnl_per_lot"] is not None
        assert outcome["net_r"] is not None

    write_shadow_artifacts(dataset, tmp_path)

    reread_candidates = read_gzip_csv(
        tmp_path / "candidates.csv.gz"
    )
    reread_outcomes = read_gzip_csv(
        tmp_path / "outcomes.csv.gz"
    )
    reread_reconciliation = json.loads(
        (tmp_path / "reconciliation.json").read_text(encoding="utf-8")
    )
    reread_summary = json.loads(
        (tmp_path / "summary.json").read_text(encoding="utf-8")
    )
    reread_manifest = json.loads(
        (tmp_path / "manifest.json").read_text(encoding="utf-8")
    )

    assert len(reread_candidates) == 2
    assert len(reread_outcomes) == 2
    assert [row["status"] for row in reread_outcomes] == [
        "TAKE_PROFIT",
        "STOP_LOSS",
    ]

    assert reread_summary["terminal_state_counts"]["TAKE_PROFIT"] == 1
    assert reread_summary["terminal_state_counts"]["STOP_LOSS"] == 1
    assert sum(
        reread_summary["terminal_state_counts"].values()
    ) == reread_summary["candidate_count"]

    assert reread_reconciliation["candidate_count"] == 2
    assert reread_manifest["artifact_count"] == 4

    for name, details in reread_manifest["artifacts"].items():
        assert hashlib.sha256(
            (tmp_path / name).read_bytes()
        ).hexdigest() == details["sha256"]


def test_writer_rejects_candidate_outcome_count_mismatch(tmp_path):
    dataset = {
        "candidates": [{}],
        "outcomes": [],
        "reconciliation": {},
        "summary": {
            "candidate_count": 1,
            "outcome_count": 0,
            "terminal_state_counts": {},
        },
    }

    with pytest.raises(ValueError, match="candidate/outcome count mismatch"):
        write_shadow_artifacts(dataset, tmp_path)


def test_writer_rejects_summary_candidate_count_mismatch(tmp_path):
    dataset = {
        "candidates": [{}],
        "outcomes": [{}],
        "reconciliation": {},
        "summary": {
            "candidate_count": 2,
            "outcome_count": 1,
            "terminal_state_counts": {"INVALID": 1},
        },
    }

    with pytest.raises(ValueError, match="summary candidate_count mismatch"):
        write_shadow_artifacts(dataset, tmp_path)


def test_writer_rejects_summary_outcome_count_mismatch(tmp_path):
    dataset = {
        "candidates": [{}],
        "outcomes": [{}],
        "reconciliation": {},
        "summary": {
            "candidate_count": 1,
            "outcome_count": 2,
            "terminal_state_counts": {"INVALID": 1},
        },
    }

    with pytest.raises(ValueError, match="summary outcome_count mismatch"):
        write_shadow_artifacts(dataset, tmp_path)


def test_writer_rejects_terminal_state_count_mismatch(tmp_path):
    dataset = {
        "candidates": [{}],
        "outcomes": [{}],
        "reconciliation": {},
        "summary": {
            "candidate_count": 1,
            "outcome_count": 1,
            "terminal_state_counts": {"INVALID": 0},
        },
    }

    with pytest.raises(ValueError, match="terminal state count mismatch"):
        write_shadow_artifacts(dataset, tmp_path)


def test_manifest_does_not_try_to_hash_itself(tmp_path):
    dataset = {
        "candidates": [],
        "outcomes": [],
        "reconciliation": {},
        "summary": {
            "candidate_count": 0,
            "outcome_count": 0,
            "terminal_state_counts": {},
        },
    }

    write_shadow_artifacts(dataset, tmp_path)
    manifest = json.loads(
        (tmp_path / "manifest.json").read_text(encoding="utf-8")
    )
    assert "manifest.json" not in manifest["artifacts"]
