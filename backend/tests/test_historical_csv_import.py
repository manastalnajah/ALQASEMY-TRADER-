import gzip
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from scripts.import_historical_csv import (
    iter_csv_batches,
    parse_row,
    parse_timestamp,
)


def test_parse_naive_timestamp_as_utc():
    assert parse_timestamp("2024-01-02 03:04:00") == datetime(
        2024, 1, 2, 3, 4, tzinfo=timezone.utc
    )


def test_parse_z_timestamp():
    assert parse_timestamp("2024-01-02T03:04:00Z").tzinfo == timezone.utc


def test_parse_unix_epoch_milliseconds_from_dukascopy():
    assert parse_timestamp("1578010140000") == datetime(
        2020, 1, 3, 0, 9, tzinfo=timezone.utc
    )


def test_parse_unix_epoch_seconds():
    assert parse_timestamp("1578010140") == datetime(
        2020, 1, 3, 0, 9, tzinfo=timezone.utc
    )


def test_parse_fractional_epoch_seconds_without_float_rounding():
    assert parse_timestamp("1578010140.125") == datetime(
        2020, 1, 3, 0, 9, 0, 125000, tzinfo=timezone.utc
    )


def test_parse_rejects_non_finite_epoch_timestamp():
    with pytest.raises(ValueError, match="finite"):
        parse_timestamp("NaN")


def test_parse_row_accepts_dukascopy_title_case_headers():
    row = {
        "Gmt time": "2024-01-02 03:04:00",
        "Open": "1.10000",
        "High": "1.10100",
        "Low": "1.09900",
        "Close": "1.10050",
        "Volume": "120",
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


def test_bid_ask_import_requires_exact_timestamp_alignment(tmp_path):
    bid = tmp_path / "bid.csv"
    ask = tmp_path / "ask.csv"
    header = "Gmt time,Open,High,Low,Close,Volume\n"
    bid.write_text(header + "2024-01-02 03:04:00,1.1,1.2,1.0,1.15,10\n")
    ask.write_text(header + "2024-01-02 03:05:00,1.11,1.21,1.01,1.16,10\n")
    with pytest.raises(ValueError, match="timestamp mismatch"):
        list(iter_csv_batches(bid, ask, "EURUSD", "M1", 10))


def test_gzip_bid_ask_import_supports_epoch_millisecond_timestamps(tmp_path):
    bid = tmp_path / "bid.csv.gz"
    ask = tmp_path / "ask.csv.gz"
    header = "Gmt time,Open,High,Low,Close,Volume\\n"
    stamp = "1578010140000"
    with gzip.open(bid, "wt", encoding="utf-8", newline="") as handle:
        handle.write(header + f"{stamp},1.100,1.120,1.090,1.110,10\\n")
    with gzip.open(ask, "wt", encoding="utf-8", newline="") as handle:
        handle.write(header + f"{stamp},1.101,1.121,1.091,1.111,10\\n")

    batches = list(iter_csv_batches(bid, ask, "EURUSD", "M1", 1))
    assert len(batches) == 1
    assert batches[0][0][2] == datetime(2020, 1, 3, 0, 9, tzinfo=timezone.utc)
    assert batches[0][0][12] > batches[0][0][8]


def test_bid_ask_import_yields_both_quote_sides_in_one_row(tmp_path):
    bid = tmp_path / "bid.csv"
    ask = tmp_path / "ask.csv"
    header = "Gmt time,Open,High,Low,Close,Volume\n"
    bid.write_text(header + "2024-01-02 03:04:00,1.100,1.120,1.090,1.110,10\n")
    ask.write_text(header + "2024-01-02 03:04:00,1.101,1.121,1.091,1.111,10\n")
    batches = list(iter_csv_batches(bid, ask, "EURUSD", "M1", 10))
    assert len(batches) == 1
    row = batches[0][0]
    assert row[3:7] == (row[8], row[9], row[10], row[11])
    assert row[12:16] == (row[8] + Decimal("0.001"), row[9] + Decimal("0.001"),
                           row[10] + Decimal("0.001"), row[11] + Decimal("0.001"))


def test_bid_ask_import_rejects_different_file_lengths(tmp_path):
    bid = tmp_path / "bid.csv"
    ask = tmp_path / "ask.csv"
    header = "time,open,high,low,close,volume\n"
    bid.write_text(header + "2024-01-02T03:04:00Z,1.1,1.2,1.0,1.15,10\n")
    ask.write_text(header)
    with pytest.raises(ValueError, match="different row counts"):
        list(iter_csv_batches(bid, ask, "EURUSD", "M1", 10))


def test_bid_ask_import_rejects_negative_quote_spread(tmp_path):
    bid = tmp_path / "bid.csv"
    ask = tmp_path / "ask.csv"
    header = "time,open,high,low,close,volume\n"
    bid.write_text(header + "2024-01-02T03:04:00Z,1.100,1.120,1.090,1.110,10\n")
    ask.write_text(header + "2024-01-02T03:04:00Z,1.099,1.119,1.089,1.109,10\n")
    with pytest.raises(ValueError, match="below corresponding BID"):
        list(iter_csv_batches(bid, ask, "EURUSD", "M1", 10))
