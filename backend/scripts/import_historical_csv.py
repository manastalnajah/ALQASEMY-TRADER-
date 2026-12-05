"""Import a prepared historical OHLCV CSV into the existing candles table.

The importer streams and validates the source file, then bulk-upserts bounded
batches. Run it as an operator task, never inside the live trading request path.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import os
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterator

UPSERT_SQL = """
INSERT INTO candles
    (id, symbol_name, timeframe, open_time, open, high, low, close, volume, is_closed)
VALUES
    (uuid_generate_v4(), $1, $2, $3, $4, $5, $6, $7, $8, TRUE)
ON CONFLICT (symbol_name, timeframe, open_time) DO UPDATE SET
    open = EXCLUDED.open,
    high = EXCLUDED.high,
    low = EXCLUDED.low,
    close = EXCLUDED.close,
    volume = EXCLUDED.volume,
    is_closed = TRUE
"""


def parse_timestamp(value: str) -> datetime:
    raw = value.strip()
    if not raw:
        raise ValueError("empty candle timestamp")
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    stamp = datetime.fromisoformat(raw)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def parse_row(row: dict[str, str], symbol: str, timeframe: str):
    timestamp = row.get("time") or row.get("Time") or row.get("Date") or row.get("timestamp")
    try:
        open_time = parse_timestamp(timestamp or "")
        prices = [Decimal(str(row[name]).strip()) for name in ("open", "high", "low", "close")]
        volume_raw = row.get("volume") or row.get("Volume") or row.get("tick_volume") or "0"
        volume = int(Decimal(str(volume_raw).strip() or "0"))
    except (KeyError, InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"invalid candle row: {row}") from exc

    opening, high, low, closing = prices
    if any(not price.is_finite() or price <= 0 for price in prices):
        raise ValueError("OHLC prices must be finite and positive")
    if high < max(opening, closing, low) or low > min(opening, closing, high):
        raise ValueError("inconsistent OHLC range")
    if volume < 0:
        raise ValueError("volume cannot be negative")
    return (symbol, timeframe, open_time, opening, high, low, closing, volume)


def iter_csv_batches(path: Path, symbol: str, timeframe: str,
                     batch_size: int) -> Iterator[list[tuple]]:
    """Yield chronological batches without loading a multi-year CSV into RAM."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV has no header")
        fields = {name.strip() for name in reader.fieldnames}
        if not {"open", "high", "low", "close"}.issubset(fields):
            raise ValueError("CSV must contain open, high, low, close columns")
        batch = []
        previous = None
        count = 0
        for raw in reader:
            item = parse_row(raw, symbol, timeframe)
            stamp = item[2]
            if previous is not None and stamp <= previous:
                reason = "duplicate" if stamp == previous else "out-of-order"
                raise ValueError(f"{reason} candle timestamp in CSV")
            previous = stamp
            batch.append(item)
            count += 1
            if len(batch) >= batch_size:
                yield batch
                batch = []
        if batch:
            yield batch
        if count == 0:
            raise ValueError("CSV contains no candles")


async def import_csv(database_url: str, path: Path, symbol: str,
                     timeframe: str, batch_size: int) -> int:
    try:
        import asyncpg
    except ImportError as exc:
        raise RuntimeError("Install backend requirements (asyncpg is required)") from exc

    url = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    connection = await asyncpg.connect(url)
    try:
        total = 0
        for batch in iter_csv_batches(path, symbol, timeframe, batch_size):
            await connection.executemany(UPSERT_SQL, batch)
            total += len(batch)
        return total
    finally:
        await connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--timeframe", required=True,
                        choices=("M1", "M5", "M15", "M30", "H1", "H4", "D1"))
    parser.add_argument("--batch-size", type=int, default=1000)
    args = parser.parse_args()

    if args.batch_size < 1 or not args.csv.is_file():
        parser.error("batch-size must be positive and --csv must exist")
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL environment variable is required")

    symbol = args.symbol.strip().upper()
    count = asyncio.run(import_csv(
        database_url, args.csv, symbol, args.timeframe, args.batch_size
    ))
    print(f"Imported/upserted {count} {symbol} {args.timeframe} candles")


if __name__ == "__main__":
    main()
