"""Stream Dukascopy BID/ASK CSV files into the existing candles table.

Canonical OHLC is BID for backward compatibility with the live strategy code.
Separate bid_* and ask_* columns retain both quote sides for realistic research.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import gzip
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
from pathlib import Path
from typing import Iterator

UPSERT_SQL = """
INSERT INTO candles (
    id, feed_key, symbol_name, timeframe, open_time,
    open, high, low, close, volume,
    bid_open, bid_high, bid_low, bid_close,
    ask_open, ask_high, ask_low, ask_close, data_source, is_closed
) VALUES (
    uuid_generate_v4(), $17, $1, $2, $3,
    $4, $5, $6, $7, $8,
    $9, $10, $11, $12,
    $13, $14, $15, $16, 'DUKASCOPY', TRUE
)
ON CONFLICT (feed_key, symbol_name, timeframe, open_time) DO UPDATE SET
    open = EXCLUDED.open,
    high = EXCLUDED.high,
    low = EXCLUDED.low,
    close = EXCLUDED.close,
    volume = EXCLUDED.volume,
    bid_open = EXCLUDED.bid_open,
    bid_high = EXCLUDED.bid_high,
    bid_low = EXCLUDED.bid_low,
    bid_close = EXCLUDED.bid_close,
    ask_open = COALESCE(EXCLUDED.ask_open, candles.ask_open),
    ask_high = COALESCE(EXCLUDED.ask_high, candles.ask_high),
    ask_low = COALESCE(EXCLUDED.ask_low, candles.ask_low),
    ask_close = COALESCE(EXCLUDED.ask_close, candles.ask_close),
    data_source = 'DUKASCOPY',
    is_closed = TRUE
"""

_SENTINEL = object()


def _normalise_row(row: dict[str, str]) -> dict[str, str]:
    return {(key or "").strip().lower(): (value or "").strip()
            for key, value in row.items()}


def _open_csv(path: Path):
    """Open plain CSV or gzip-compressed CSV as a streaming text handle."""
    opener = gzip.open if path.suffix.lower() == ".gz" else open
    return opener(path, "rt", encoding="utf-8-sig", newline="")


def parse_timestamp(value: str) -> datetime:
    """Parse ISO-8601 or Unix epoch timestamps (seconds or milliseconds).

    Dukascopy exports may encode candle times as Unix epoch milliseconds,
    e.g. 1578010140000. Numeric values below the millisecond epoch range are
    interpreted as epoch seconds. Naive ISO timestamps retain the historical
    importer contract and are interpreted as UTC.
    """
    raw = str(value).strip()
    if not raw:
        raise ValueError("empty candle timestamp")

    # Parse numeric epochs without routing them through fromisoformat().
    # Decimal avoids float precision loss for millisecond timestamps.
    try:
        epoch_value = Decimal(raw)
    except InvalidOperation:
        epoch_value = None

    if epoch_value is not None:
        if not epoch_value.is_finite():
            raise ValueError(f"numeric candle timestamp must be finite: {value!r}")
        # Current epoch milliseconds are ~1e12; epoch seconds are ~1e9.
        epoch_seconds = (
            epoch_value / Decimal(1000)
            if abs(epoch_value) >= Decimal("100000000000")
            else epoch_value
        )
        try:
            micros = int(epoch_seconds * Decimal(1_000_000))
            return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(
                microseconds=micros
            )
        except (OverflowError, ValueError) as exc:
            raise ValueError(f"candle timestamp is outside datetime range: {value!r}") from exc

    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    stamp = datetime.fromisoformat(raw)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def parse_row(row: dict[str, str], symbol: str, timeframe: str):
    row = _normalise_row(row)
    timestamp = (row.get("time") or row.get("date") or row.get("timestamp")
                 or row.get("datetime") or row.get("gmt time"))
    try:
        open_time = parse_timestamp(timestamp or "")
        prices = [Decimal(row[name]) for name in ("open", "high", "low", "close")]
        volume_raw = row.get("volume") or row.get("tick_volume") or "0"
        volume_decimal = Decimal(volume_raw or "0")
        if not volume_decimal.is_finite() or volume_decimal < 0:
            raise ValueError("volume must be finite and non-negative")
        volume = int(volume_decimal)
    except (KeyError, InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"invalid candle row: {row}") from exc

    opening, high, low, closing = prices
    if any(not price.is_finite() or price <= 0 for price in prices):
        raise ValueError("OHLC prices must be finite and positive")
    if high < max(opening, closing, low) or low > min(opening, closing, high):
        raise ValueError("inconsistent OHLC range")
    return (symbol, timeframe, open_time, opening, high, low, closing, volume)


def _iter_reader(reader, symbol: str, timeframe: str):
    previous = None
    count = 0
    for raw in reader:
        item = parse_row(raw, symbol, timeframe)
        stamp = item[2]
        if previous is not None and stamp <= previous:
            reason = "duplicate" if stamp == previous else "out-of-order"
            raise ValueError(f"{reason} candle timestamp in CSV")
        previous = stamp
        count += 1
        yield item


def iter_csv_batches(bid_path: Path, ask_path: Path | None, symbol: str,
                     timeframe: str, batch_size: int, feed_key: str = "dukascopy") -> Iterator[list[tuple]]:
    """Merge BID/ASK streams by timestamp, with bounded memory and strict alignment."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")

    with _open_csv(bid_path) as bid_handle:
        bid_reader = csv.DictReader(bid_handle)
        if not bid_reader.fieldnames:
            raise ValueError("BID CSV has no header")
        bid_fields = {name.strip().lower() for name in bid_reader.fieldnames}
        if not {"open", "high", "low", "close"}.issubset(bid_fields):
            raise ValueError("BID CSV must contain open, high, low, close columns")

        if ask_path:
            ask_handle = _open_csv(ask_path)
        else:
            ask_handle = None

        try:
            ask_reader = csv.DictReader(ask_handle) if ask_handle else None
            if ask_reader:
                if not ask_reader.fieldnames:
                    raise ValueError("ASK CSV has no header")
                ask_fields = {name.strip().lower() for name in ask_reader.fieldnames}
                if not {"open", "high", "low", "close"}.issubset(ask_fields):
                    raise ValueError("ASK CSV must contain open, high, low, close columns")

            bid_iter = _iter_reader(bid_reader, symbol, timeframe)
            ask_iter = _iter_reader(ask_reader, symbol, timeframe) if ask_reader else None
            batch = []
            pairs = zip_longest(bid_iter, ask_iter, fillvalue=_SENTINEL) if ask_iter else (
                (bid, None) for bid in bid_iter
            )
            count = 0
            for bid, ask in pairs:
                if bid is _SENTINEL or ask is _SENTINEL:
                    raise ValueError("BID and ASK CSV files have different row counts")
                if ask is not None and bid[2] != ask[2]:
                    raise ValueError(
                        f"BID/ASK timestamp mismatch: {bid[2].isoformat()} != "
                        f"{ask[2].isoformat()}"
                    )
                ask_prices = ask[3:7] if ask else (None, None, None, None)
                if ask and any(a < b for a, b in zip(ask_prices, bid[3:7])):
                    raise ValueError("ASK OHLC quotes cannot be below corresponding BID quotes")
                batch.append((*bid, *bid[3:7], *ask_prices, feed_key))
                count += 1
                if len(batch) >= batch_size:
                    yield batch
                    batch = []
            if batch:
                yield batch
            if count == 0:
                raise ValueError("BID CSV contains no candles")
        finally:
            if ask_handle:
                ask_handle.close()


async def import_csv(database_url: str, bid_path: Path, ask_path: Path | None,
                     symbol: str, timeframe: str, batch_size: int, feed_key: str = "dukascopy") -> int:
    try:
        import asyncpg
    except ImportError as exc:
        raise RuntimeError("Install backend requirements (asyncpg is required)") from exc

    url = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    connection = await asyncpg.connect(url)
    try:
        total = 0
        for batch in iter_csv_batches(bid_path, ask_path, symbol, timeframe, batch_size, feed_key):
            async with connection.transaction():
                await connection.executemany(UPSERT_SQL, batch)
            total += len(batch)
        return total
    finally:
        await connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bid-csv", "--csv", dest="bid_csv", required=True, type=Path)
    parser.add_argument("--ask-csv", type=Path,
                        help="Optional aligned ASK export; timestamps must match BID exactly")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--timeframe", required=True,
                        choices=("M1", "M5", "M15", "M30", "H1", "H4", "D1"))
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--feed-key", default="dukascopy")
    args = parser.parse_args()

    if args.batch_size < 1 or not args.bid_csv.is_file():
        parser.error("batch-size must be positive and --bid-csv must exist")
    if args.ask_csv and not args.ask_csv.is_file():
        parser.error("--ask-csv must exist when supplied")
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL environment variable is required")

    symbol = args.symbol.strip().upper()
    count = asyncio.run(import_csv(
        database_url, args.bid_csv, args.ask_csv, symbol, args.timeframe,
        args.batch_size, args.feed_key.strip().lower()
    ))
    print(f"Imported/upserted {count} {symbol} {args.timeframe} BID candles"
          + (" with aligned ASK quotes" if args.ask_csv else " (ASK not supplied)"))


if __name__ == "__main__":
    main()
