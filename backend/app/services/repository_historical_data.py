"""Local-only Dukascopy BID/ASK candle loading and timeframe aggregation.

This module reads repository CSV.GZ files only. It has no database, HTTP,
Supabase, Render, MT5, or trading-command dependencies.
"""
from __future__ import annotations

from pathlib import Path
import re

import pandas as pd

from app.services.market_sessions import filter_open_m1

_TIMEFRAMES = {"M5": 5, "M15": 15, "H1": 60}
_PRICE_FIELDS = ("open", "high", "low", "close")


def _parse_timestamp(values: pd.Series) -> pd.Series:
    numeric = pd.to_numeric(values, errors="coerce")
    if numeric.notna().all():
        # Repository Dukascopy exports use Unix epoch milliseconds.
        result = pd.to_datetime(numeric, unit="ms", utc=True, errors="coerce")
    else:
        result = pd.to_datetime(values, utc=True, errors="coerce")
    if result.isna().any():
        raise ValueError("historical CSV contains an invalid timestamp")
    return result


def _read_side(path: Path, side: str) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"missing {side.upper()} history file: {path}")
    frame = pd.read_csv(path, compression="gzip")
    required = {"timestamp", *_PRICE_FIELDS}
    if not required.issubset(frame.columns):
        raise ValueError(f"{path} must contain timestamp, open, high, low, close")
    result = pd.DataFrame({"open_time": _parse_timestamp(frame["timestamp"])})
    for field in _PRICE_FIELDS:
        result[f"{side}_{field}"] = pd.to_numeric(frame[field], errors="coerce")
    result = result.sort_values("open_time").reset_index(drop=True)
    if result["open_time"].duplicated().any():
        raise ValueError(f"duplicate timestamps in {path}")
    values = result[[f"{side}_{field}" for field in _PRICE_FIELDS]]
    if values.isna().any().any() or (values <= 0).any().any():
        raise ValueError(f"invalid or non-positive {side.upper()} prices in {path}")
    opening, high, low, closing = (result[f"{side}_{field}"] for field in _PRICE_FIELDS)
    if ((high < pd.concat([opening, closing, low], axis=1).max(axis=1)) |
            (low > pd.concat([opening, closing, high], axis=1).min(axis=1))).any():
        raise ValueError(f"inconsistent {side.upper()} OHLC in {path}")
    if not (result["open_time"] == result["open_time"].dt.floor("min")).all():
        raise ValueError(f"timestamps are not minute-aligned in {path}")
    return result


def load_paired_m1(data_dir: str | Path, symbol: str,
                   start: pd.Timestamp | None = None,
                   end: pd.Timestamp | None = None) -> pd.DataFrame:
    """Load paired BID/ASK files in a bounded window, retaining caller warm-up."""
    root = Path(data_dir).expanduser().resolve()
    symbol = symbol.strip().lower()
    if not re.fullmatch(r"[a-z0-9]+", symbol):
        raise ValueError("invalid symbol name")
    symbol_dir = root / symbol
    bid_files = sorted(symbol_dir.glob(f"*/{symbol}_m1_bid_*.csv.gz"))
    if not bid_files:
        raise FileNotFoundError(f"no M1 BID files found for {symbol.upper()} under {symbol_dir}")

    start_stamp = pd.Timestamp(start) if start is not None else None
    end_stamp = pd.Timestamp(end) if end is not None else None
    if start_stamp is not None and start_stamp.tzinfo is None:
        raise ValueError("start timestamp must be timezone-aware")
    if end_stamp is not None and end_stamp.tzinfo is None:
        raise ValueError("end timestamp must be timezone-aware")
    if start_stamp is not None:
        start_stamp = start_stamp.tz_convert("UTC")
    if end_stamp is not None:
        end_stamp = end_stamp.tz_convert("UTC")
    if start_stamp is not None and end_stamp is not None and start_stamp >= end_stamp:
        raise ValueError("start must be earlier than end")
    yearly_frames = []
    for bid_path in bid_files:
        match = re.search(r"_m1_bid_(\d{4})\.csv\.gz$", bid_path.name)
        if not match:
            raise ValueError(f"unexpected historical filename: {bid_path.name}")
        year = int(match.group(1))
        if end_stamp is not None and year > end_stamp.year:
            continue
        if start_stamp is not None and year < start_stamp.year:
            continue
        ask_path = bid_path.with_name(bid_path.name.replace("_bid_", "_ask_"))
        bid = _read_side(bid_path, "bid")
        ask = _read_side(ask_path, "ask")
        if not bid["open_time"].equals(ask["open_time"]):
            raise ValueError(f"BID/ASK timestamps or row counts do not match for {year}")
        paired = pd.DataFrame({"open_time": bid["open_time"]})
        for field in _PRICE_FIELDS:
            paired[field] = bid[f"bid_{field}"]
            paired[f"bid_{field}"] = bid[f"bid_{field}"]
            paired[f"ask_{field}"] = ask[f"ask_{field}"]
            if (paired[f"ask_{field}"] < paired[f"bid_{field}"]).any():
                raise ValueError(f"ASK below BID for {symbol.upper()} {year} {field}")
        yearly_frames.append(paired)

    if not yearly_frames:
        raise ValueError(f"no {symbol.upper()} data exists before requested end")
    frame = pd.concat(yearly_frames, ignore_index=True)
    frame = frame.sort_values("open_time").reset_index(drop=True)
    if frame["open_time"].duplicated().any():
        raise ValueError("duplicate timestamps across yearly files")
    if start_stamp is not None:
        frame = frame[frame["open_time"] >= start_stamp].reset_index(drop=True)
    if end_stamp is not None:
        frame = frame[frame["open_time"] < end_stamp].reset_index(drop=True)
    if frame.empty:
        raise ValueError(f"no {symbol.upper()} candles in the selected range")
    return frame


def aggregate_m1(
    frame: pd.DataFrame, timeframe: str, *, apply_market_filter: bool = True
) -> pd.DataFrame:
    """Aggregate complete UTC buckets, optionally applying the weekly FX closure.

    The default preserves production behavior. Counterfactual diagnostics must
    explicitly disable it for the unfiltered baseline.
    """
    timeframe = timeframe.upper()
    if timeframe not in _TIMEFRAMES:
        raise ValueError(f"unsupported timeframe: {timeframe}")
    minutes = _TIMEFRAMES[timeframe]
    required = {"open_time", *_PRICE_FIELDS,
                *(f"{side}_{field}" for side in ("bid", "ask") for field in _PRICE_FIELDS)}
    if frame.empty or not required.issubset(frame.columns):
        raise ValueError("paired M1 frame is empty or missing quote fields")
    source = frame.copy()
    source["open_time"] = pd.to_datetime(source["open_time"], utc=True, errors="coerce")
    if source["open_time"].isna().any() or source["open_time"].duplicated().any():
        raise ValueError("M1 timestamps must be valid and unique")
    if not (source["open_time"] == source["open_time"].dt.floor("min")).all():
        raise ValueError("M1 timestamps must be minute-aligned")
    # Keep filtering explicit so baseline and filtered counterfactuals differ.
    source = source.reset_index(drop=True)
    if apply_market_filter:
        source = filter_open_m1(source)
        if source.empty:
            raise ValueError("no market-open M1 candles remain after weekly closure filtering")
    source = source.sort_values("open_time").set_index("open_time")
    aggregations = {}
    for side in ("bid", "ask"):
        aggregations[f"{side}_open"] = "first"
        aggregations[f"{side}_high"] = "max"
        aggregations[f"{side}_low"] = "min"
        aggregations[f"{side}_close"] = "last"
    rule = f"{minutes}min"
    grouped = source.resample(rule, origin="epoch", closed="left", label="left")
    result = grouped.agg(aggregations)
    # Unique, minute-aligned rows plus an exact count prove each bucket is complete.
    complete = grouped["bid_open"].count() == minutes
    result = result.loc[complete].dropna()
    if result.empty:
        raise ValueError(f"no complete {timeframe} candles could be aggregated")
    result = result.reset_index()
    for field in _PRICE_FIELDS:
        result[field] = result[f"bid_{field}"]
    result["volume"] = 0
    for side in ("bid", "ask"):
        opening, high, low, closing = (result[f"{side}_{field}"] for field in _PRICE_FIELDS)
        if ((high < pd.concat([opening, closing, low], axis=1).max(axis=1)) |
                (low > pd.concat([opening, closing, high], axis=1).min(axis=1))).any():
            raise ValueError(f"aggregated {side.upper()} OHLC is inconsistent")
    for field in _PRICE_FIELDS:
        if (result[f"ask_{field}"] < result[f"bid_{field}"]).any():
            raise ValueError("aggregated ASK quote below BID quote")
    return result.sort_values("open_time").reset_index(drop=True)
