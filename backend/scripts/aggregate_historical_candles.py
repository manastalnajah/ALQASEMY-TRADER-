"""Build complete higher-timeframe candles from closed M1 candles.

Incomplete buckets and buckets containing missing M1 timestamps are skipped.
Aggregation is server-side so large histories do not have to be loaded into RAM.
"""
from __future__ import annotations

import argparse
import asyncio
import os
from datetime import datetime, timedelta, timezone

TIMEFRAMES = {
    "M5": 5,
    "M15": 15,
    "H1": 60,
}

UPSERT_SQL = """
WITH grouped AS (
    SELECT
        symbol_name,
        date_bin($1::interval, open_time, TIMESTAMPTZ '1970-01-01 00:00:00+00') AS bucket,
        (array_agg(open ORDER BY open_time))[1] AS o,
        MAX(high) AS h,
        MIN(low) AS l,
        (array_agg(close ORDER BY open_time DESC))[1] AS c,
        SUM(volume)::bigint AS v,
        (array_agg(COALESCE(bid_open, open) ORDER BY open_time))[1] AS bo,
        MAX(COALESCE(bid_high, high)) AS bh,
        MIN(COALESCE(bid_low, low)) AS bl,
        (array_agg(COALESCE(bid_close, close) ORDER BY open_time DESC))[1] AS bc,
        CASE WHEN BOOL_AND(ask_open IS NOT NULL AND ask_high IS NOT NULL
                           AND ask_low IS NOT NULL AND ask_close IS NOT NULL)
             THEN (array_agg(ask_open ORDER BY open_time))[1] END AS ao,
        CASE WHEN BOOL_AND(ask_open IS NOT NULL AND ask_high IS NOT NULL
                           AND ask_low IS NOT NULL AND ask_close IS NOT NULL)
             THEN MAX(ask_high) END AS ah,
        CASE WHEN BOOL_AND(ask_open IS NOT NULL AND ask_high IS NOT NULL
                           AND ask_low IS NOT NULL AND ask_close IS NOT NULL)
             THEN MIN(ask_low) END AS al,
        CASE WHEN BOOL_AND(ask_open IS NOT NULL AND ask_high IS NOT NULL
                           AND ask_low IS NOT NULL AND ask_close IS NOT NULL)
             THEN (array_agg(ask_close ORDER BY open_time DESC))[1] END AS ac,
        MIN(data_source) AS source,
        BOOL_AND(date_trunc('minute', open_time) = open_time) AS minute_aligned
    FROM candles
    WHERE symbol_name = $2
      AND timeframe = 'M1'
      AND is_closed = TRUE
      -- Filter source M1 rows before grouping; PostgreSQL resolves EST/EDT
      -- from the IANA zone rather than a fixed UTC offset.
      AND NOT (
          (EXTRACT(DOW FROM open_time AT TIME ZONE 'America/New_York') = 5
           AND (EXTRACT(HOUR FROM open_time AT TIME ZONE 'America/New_York') * 60
                + EXTRACT(MINUTE FROM open_time AT TIME ZONE 'America/New_York')) >= 1020)
          OR EXTRACT(DOW FROM open_time AT TIME ZONE 'America/New_York') = 6
          OR (EXTRACT(DOW FROM open_time AT TIME ZONE 'America/New_York') = 0
              AND (EXTRACT(HOUR FROM open_time AT TIME ZONE 'America/New_York') * 60
                   + EXTRACT(MINUTE FROM open_time AT TIME ZONE 'America/New_York')) < 1020)
      )
      AND ($3::timestamptz IS NULL OR open_time >= $3)
      AND ($4::timestamptz IS NULL OR open_time < $4)
    GROUP BY symbol_name,
             date_bin($1::interval, open_time, TIMESTAMPTZ '1970-01-01 00:00:00+00')
    HAVING COUNT(*) = $5
       AND MAX(open_time) - MIN(open_time) = ($5 - 1) * INTERVAL '1 minute'
       AND BOOL_AND(date_trunc('minute', open_time) = open_time)
       AND COUNT(DISTINCT COALESCE(data_source, 'LEGACY')) = 1
)
INSERT INTO candles (
    id, symbol_name, timeframe, open_time,
    open, high, low, close, volume,
    bid_open, bid_high, bid_low, bid_close,
    ask_open, ask_high, ask_low, ask_close, data_source, is_closed
)
SELECT
    uuid_generate_v4(), symbol_name, $6, bucket,
    o, h, l, c, v,
    bo, bh, bl, bc,
    ao, ah, al, ac, source, TRUE
FROM grouped
ON CONFLICT (symbol_name, timeframe, open_time) DO UPDATE SET
    open = EXCLUDED.open,
    high = EXCLUDED.high,
    low = EXCLUDED.low,
    close = EXCLUDED.close,
    volume = EXCLUDED.volume,
    bid_open = EXCLUDED.bid_open,
    bid_high = EXCLUDED.bid_high,
    bid_low = EXCLUDED.bid_low,
    bid_close = EXCLUDED.bid_close,
    ask_open = EXCLUDED.ask_open,
    ask_high = EXCLUDED.ask_high,
    ask_low = EXCLUDED.ask_low,
    ask_close = EXCLUDED.ask_close,
    data_source = EXCLUDED.data_source,
    is_closed = TRUE
"""


def parse_optional_datetime(value: str | None):
    if not value:
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


async def aggregate(database_url: str, symbol: str, timeframe: str,
                    start: datetime | None, end: datetime | None) -> str:
    try:
        import asyncpg
    except ImportError as exc:
        raise RuntimeError("Install backend requirements (asyncpg is required)") from exc
    minutes = TIMEFRAMES[timeframe]
    interval = timedelta(minutes=minutes)
    url = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    connection = await asyncpg.connect(url)
    try:
        result = await connection.execute(
            UPSERT_SQL, interval, symbol, start, end, minutes, timeframe
        )
        return result
    finally:
        await connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--timeframe", required=True, choices=tuple(TIMEFRAMES))
    parser.add_argument("--from", dest="start", help="Inclusive ISO-8601 UTC timestamp")
    parser.add_argument("--to", dest="end", help="Exclusive ISO-8601 UTC timestamp")
    args = parser.parse_args()
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL environment variable is required")
    start, end = parse_optional_datetime(args.start), parse_optional_datetime(args.end)
    if start and end and start >= end:
        parser.error("--from must be earlier than --to")
    result = asyncio.run(aggregate(
        database_url, args.symbol.strip().upper(), args.timeframe, start, end
    ))
    print(f"Aggregated {args.symbol.upper()} {args.timeframe}: {result}")


if __name__ == "__main__":
    main()
