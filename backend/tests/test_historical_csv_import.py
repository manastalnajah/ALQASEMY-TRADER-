from datetime import datetime, timezone

import pytest

from scripts.import_historical_csv import parse_row, parse_timestamp


def test_parse_naive_timestamp_as_utc():
    assert parse_timestamp("2024-01-02 03:04:00") == datetime(
        2024, 1, 2, 3, 4, tzinfo=timezone.utc
    )


def test_parse_z_timestamp():
    assert parse_timestamp("2024-01-02T03:04:00Z").tzinfo == timezone.utc


def test_parse_row_validates_ohlc_and_maps_tick_volume():
    row = {
        "Date": "2024-01-02 03:04:00",
        "open": "1.10000",
        "high": "1.10100",
        "low": "1.09900",
        "close": "1.10050",
        "tick_volume": "120",
    }
    parsed = parse_row(row, "EURUSD", "M1")
    assert parsed[0:2] == ("EURUSD", "M1")
    assert parsed[2].tzinfo == timezone.utc
    assert parsed[-1] == 120


def test_parse_row_rejects_inconsistent_ohlc():
    row = {
        "time": "2024-01-02T03:04:00Z",
        "open": "1.10",
        "high": "1.09",
        "low": "1.08",
        "close": "1.10",
        "volume": "1",
    }
    with pytest.raises(ValueError, match="inconsistent"):
        parse_row(row, "EURUSD", "M1")
