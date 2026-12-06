import csv
import gzip
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from app.services.repository_historical_data import aggregate_m1, load_paired_m1


def _write_side(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["timestamp", "open", "high", "low", "close"])
        writer.writerows(rows)


def _make_files(root: Path, symbol="eurusd", count=10, missing=None, ask_offset=0.0001):
    year_dir = root / symbol / "2025"
    start = datetime(2025, 1, 2, tzinfo=timezone.utc)
    bid_rows, ask_rows = [], []
    for index in range(count):
        if index == missing:
            continue
        stamp = int((start.timestamp() + index * 60) * 1000)
        price = 1.1 + index * 0.00001
        bid = [stamp, price, price + 0.0002, price - 0.0002, price + 0.00005]
        ask = [stamp, price + ask_offset, price + ask_offset + 0.0002,
               price + ask_offset - 0.0002, price + ask_offset + 0.00005]
        bid_rows.append(bid)
        ask_rows.append(ask)
    _write_side(year_dir / f"{symbol}_m1_bid_2025.csv.gz", bid_rows)
    _write_side(year_dir / f"{symbol}_m1_ask_2025.csv.gz", ask_rows)


def test_local_loader_pairs_epoch_millisecond_bid_ask_and_aggregates(tmp_path):
    _make_files(tmp_path)
    frame = load_paired_m1(tmp_path, "EURUSD")
    assert len(frame) == 10
    assert frame.iloc[0]["open_time"] == pd.Timestamp("2025-01-02T00:00:00Z")

    m5 = aggregate_m1(frame, "M5")
    assert len(m5) == 2
    assert m5.iloc[0]["open"] == pytest.approx(frame.iloc[0]["bid_open"])
    assert m5.iloc[0]["close"] == pytest.approx(frame.iloc[4]["bid_close"])
    assert m5.iloc[0]["ask_open"] == pytest.approx(frame.iloc[0]["ask_open"])
    assert m5.iloc[0]["bid_high"] == pytest.approx(frame.iloc[:5]["bid_high"].max())


def test_local_aggregator_skips_incomplete_buckets(tmp_path):
    _make_files(tmp_path, count=10, missing=2)
    frame = load_paired_m1(tmp_path, "EURUSD")
    m5 = aggregate_m1(frame, "M5")
    assert len(m5) == 1
    assert m5.iloc[0]["open_time"] == pd.Timestamp("2025-01-02T00:05:00Z")


def test_local_loader_rejects_bid_ask_timestamp_mismatch(tmp_path):
    _make_files(tmp_path)
    ask_path = tmp_path / "eurusd" / "2025" / "eurusd_m1_ask_2025.csv.gz"
    with gzip.open(ask_path, "rt", encoding="utf-8") as stream:
        rows = list(csv.reader(stream))
    rows[-1][0] = str(int(rows[-1][0]) + 60_000)
    with gzip.open(ask_path, "wt", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerows(rows)
    with pytest.raises(ValueError, match="do not match"):
        load_paired_m1(tmp_path, "EURUSD")


def test_local_loader_rejects_ask_below_bid(tmp_path):
    _make_files(tmp_path, ask_offset=-0.001)
    with pytest.raises(ValueError, match="ASK below BID"):
        load_paired_m1(tmp_path, "EURUSD")


def test_local_loader_applies_timezone_aware_window(tmp_path):
    _make_files(tmp_path)
    start = pd.Timestamp("2025-01-02T00:03:00Z")
    end = pd.Timestamp("2025-01-02T00:08:00Z")
    frame = load_paired_m1(tmp_path, "EURUSD", start=start, end=end)
    assert frame["open_time"].min() == start
    assert frame["open_time"].max() < end
    assert len(frame) == 5


def test_local_aggregator_rejects_unknown_timeframe():
    with pytest.raises(ValueError, match="unsupported timeframe"):
        aggregate_m1(pd.DataFrame(), "M1")
