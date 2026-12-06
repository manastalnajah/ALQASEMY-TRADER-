import pytest
from datetime import datetime, timezone
from app.services.historical_backtest import (
    validate_closed_bars, build_consensus_signals, resolve_historical_data_source, _as_candles,
)


def _bars(start, count, minutes, base=1.1):
    from datetime import timedelta
    rows = []
    for i in range(count):
        p = base + i * 0.00001
        rows.append({
            "open_time": start + timedelta(minutes=minutes * i),
            "open": p, "high": p + 0.0002, "low": p - 0.0002,
            "close": p + 0.00005, "volume": 100,
        })
    return rows


def test_validate_closed_bars_sorts_and_normalizes_utc():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 3, 5)
    frame = validate_closed_bars(rows[::-1], "M5")
    assert len(frame) == 3
    assert frame.iloc[0]["open_time"].tzinfo is not None
    assert frame.iloc[0]["close_time"] > frame.iloc[0]["open_time"]


def test_validate_closed_bars_preserves_complete_bid_ask_ohlc():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 2, 5)
    for row in rows:
        for part in ("open", "high", "low", "close"):
            row[f"bid_{part}"] = row[part]
            row[f"ask_{part}"] = row[part] + 0.0001
    frame = validate_closed_bars(rows, "M5")
    candles = _as_candles(frame)
    assert candles[0]["bid_open"] == rows[0]["open"]
    assert candles[0]["ask_open"] == pytest.approx(rows[0]["open"] + 0.0001)


def test_validate_closed_bars_rejects_partial_bid_ask_coverage():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 2, 5)
    for part in ("open", "high", "low", "close"):
        rows[0][f"bid_{part}"] = rows[0][part]
        rows[0][f"ask_{part}"] = rows[0][part] + 0.0001
    with pytest.raises(ValueError, match="coverage is incomplete"):
        validate_closed_bars(rows, "M5")


def test_validate_closed_bars_rejects_duplicate_timestamps():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 2, 5)
    rows[1]["open_time"] = rows[0]["open_time"]
    with pytest.raises(ValueError, match="duplicate"):
        validate_closed_bars(rows, "M5")


def test_validate_closed_bars_rejects_invalid_ohlc():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 2, 5)
    rows[0]["high"] = rows[0]["low"] - 1
    with pytest.raises(ValueError, match="inconsistent"):
        validate_closed_bars(rows, "M5")


def test_replay_requires_symbol_point_specification():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="point"):
        build_consensus_signals(
            _bars(start, 60, 5), _bars(start, 60, 15),
            _bars(start, 60, 60), "EURUSD", 0.0001, point=0.0,
        )



def test_historical_replay_requires_one_matching_source_across_timeframes():
    rows = {
        "M5": [{"data_source": "DUKASCOPY"}],
        "M15": [{"data_source": "DUKASCOPY"}],
        "H1": [{"data_source": "DUKASCOPY"}],
    }
    assert resolve_historical_data_source(rows) == "DUKASCOPY"


def test_historical_replay_rejects_mixed_sources_within_timeframe():
    rows = {
        "M5": [{"data_source": "MT5"}, {"data_source": "DUKASCOPY"}],
        "M15": [{"data_source": "MT5"}],
        "H1": [{"data_source": "MT5"}],
    }
    with pytest.raises(ValueError, match="mix data sources"):
        resolve_historical_data_source(rows)


def test_historical_replay_rejects_source_mismatch_across_timeframes():
    rows = {
        "M5": [{"data_source": "MT5"}],
        "M15": [{"data_source": "MT5"}],
        "H1": [{"data_source": "DUKASCOPY"}],
    }
    with pytest.raises(ValueError, match="same data source"):
        resolve_historical_data_source(rows)


def test_historical_replay_treats_unlabelled_legacy_rows_consistently():
    rows = {
        "M5": [{"data_source": None}],
        "M15": [{"data_source": None}],
        "H1": [{"data_source": None}],
    }
    assert resolve_historical_data_source(rows) == "LEGACY"
