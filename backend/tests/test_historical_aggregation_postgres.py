"""PostgreSQL integration coverage for complete M1-to-HTF aggregation."""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from scripts.aggregate_historical_candles import TIMEFRAMES, UPSERT_SQL


DATABASE_URL = os.getenv("HISTORICAL_TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="HISTORICAL_TEST_DATABASE_URL is not configured")
def test_postgres_aggregation_skips_incomplete_m1_buckets():
    asyncio.run(_exercise_aggregation())


async def _exercise_aggregation():
    import asyncpg

    connection = await asyncpg.connect(DATABASE_URL)
    try:
        await connection.execute("""
            CREATE TEMP TABLE candles (
                id uuid PRIMARY KEY,
                symbol_name text NOT NULL,
                timeframe text NOT NULL,
                open_time timestamptz NOT NULL,
                open double precision NOT NULL,
                high double precision NOT NULL,
                low double precision NOT NULL,
                close double precision NOT NULL,
                volume bigint NOT NULL,
                bid_open double precision,
                bid_high double precision,
                bid_low double precision,
                bid_close double precision,
                ask_open double precision,
                ask_high double precision,
                ask_low double precision,
                ask_close double precision,
                data_source text,
                is_closed boolean NOT NULL,
                UNIQUE (symbol_name, timeframe, open_time)
            )
        """)
        start = datetime(2024, 1, 1, tzinfo=timezone.utc)
        rows = []
        for minute in range(120):
            if minute == 7:  # Missing source minute: its aggregate bucket must be skipped.
                continue
            price = 1.1 + minute * 0.00001
            closed = minute != 3  # An unclosed source minute also invalidates its bucket.
            rows.append((
                uuid4(), "EURUSD", "M1", start + timedelta(minutes=minute),
                price, price + 0.0002, price - 0.0002, price + 0.00005, 10,
                price, price + 0.0002, price - 0.0002, price + 0.00005,
                price + 0.0001, price + 0.0003, price - 0.0001, price + 0.00015,
                "DUKASCOPY", closed,
            ))
        await connection.executemany("""
            INSERT INTO candles VALUES (
                $1,$2,$3,$4,$5,$6,$7,$8,$9,
                $10,$11,$12,$13,$14,$15,$16,$17,$18,$19
            )
        """, rows)

        sql = UPSERT_SQL.replace("uuid_generate_v4()", "gen_random_uuid()")
        expected_counts = {"M5": 22, "M15": 7, "H1": 1}
        for timeframe, minutes in TIMEFRAMES.items():
            await connection.execute(
                sql, timedelta(minutes=minutes), "EURUSD", None, None,
                minutes, timeframe,
            )
            result = await connection.fetch(
                "SELECT open_time, open, high, low, close, volume, "
                "ask_open, ask_high, ask_low, ask_close, data_source "
                "FROM candles WHERE symbol_name='EURUSD' AND timeframe=$1 "
                "ORDER BY open_time",
                timeframe,
            )
            assert len(result) == expected_counts[timeframe]
            assert all(row["data_source"] == "DUKASCOPY" for row in result)
            assert all(row["ask_open"] is not None and row["ask_close"] is not None
                       for row in result)

        # The first full H1 bucket is 01:00 UTC; 00:00 was incomplete.
        h1 = await connection.fetchrow(
            "SELECT open_time FROM candles WHERE symbol_name='EURUSD' "
            "AND timeframe='H1'"
        )
        assert h1["open_time"] == start + timedelta(hours=1)
    finally:
        await connection.close()



@pytest.mark.skipif(not DATABASE_URL, reason="HISTORICAL_TEST_DATABASE_URL is not configured")
def test_postgres_weekly_closure_aggregation_and_stored_row_read_filter():
    asyncio.run(_exercise_weekly_closure())


async def _exercise_weekly_closure():
    import asyncpg
    from app.services.market_sessions import MARKET_OPEN_SQL

    connection = await asyncpg.connect(DATABASE_URL)
    try:
        await connection.execute("""
            CREATE TEMP TABLE candles (
                id uuid PRIMARY KEY, symbol_name text NOT NULL, timeframe text NOT NULL,
                open_time timestamptz NOT NULL, open double precision NOT NULL,
                high double precision NOT NULL, low double precision NOT NULL,
                close double precision NOT NULL, volume bigint NOT NULL,
                bid_open double precision, bid_high double precision,
                bid_low double precision, bid_close double precision,
                ask_open double precision, ask_high double precision,
                ask_low double precision, ask_close double precision,
                data_source text, is_closed boolean NOT NULL,
                UNIQUE (symbol_name, timeframe, open_time)
            )
        """)
        # Two complete M5 buckets around each side of the closure, in EST and EDT.
        cases = [
            ("EST", datetime(2025, 1, 3, 21, 55, tzinfo=timezone.utc),
             datetime(2025, 1, 5, 22, 0, tzinfo=timezone.utc)),
            ("EDT", datetime(2025, 7, 11, 20, 55, tzinfo=timezone.utc),
             datetime(2025, 7, 13, 21, 0, tzinfo=timezone.utc)),
        ]
        source_rows = []
        expected = set()
        for label, friday_start, sunday_start in cases:
            for stamp in (friday_start, sunday_start):
                expected.add(stamp)
                for minute in range(5):
                    ts = stamp + timedelta(minutes=minute)
                    price = 1.1 + len(source_rows) * 0.000001
                    source_rows.append((
                        uuid4(), label, "M1", ts, price, price + .0002,
                        price - .0002, price + .00005, 1,
                        price, price + .0002, price - .0002, price + .00005,
                        price + .0001, price + .0003, price - .0001,
                        price + .00015, "DUKASCOPY", True,
                    ))
            # Add rows on the closed side: Friday after 17:00 and Sunday before 17:00.
            for stamp in (friday_start + timedelta(minutes=5),
                          sunday_start - timedelta(minutes=5)):
                for minute in range(5):
                    ts = stamp + timedelta(minutes=minute)
                    price = 1.2 + len(source_rows) * 0.000001
                    source_rows.append((
                        uuid4(), label, "M1", ts, price, price + .0002,
                        price - .0002, price + .00005, 1,
                        price, price + .0002, price - .0002, price + .00005,
                        price + .0001, price + .0003, price - .0001,
                        price + .00015, "DUKASCOPY", True,
                    ))
        await connection.executemany("""
            INSERT INTO candles VALUES (
                $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19
            )
        """, source_rows)
        await connection.execute(
            UPSERT_SQL.replace("uuid_generate_v4()", "gen_random_uuid()"),
            timedelta(minutes=5), "EST", None, None, 5, "M5",
        )
        await connection.execute(
            UPSERT_SQL.replace("uuid_generate_v4()", "gen_random_uuid()"),
            timedelta(minutes=5), "EDT", None, None, 5, "M5",
        )
        produced = await connection.fetch(
            "SELECT symbol_name, open_time FROM candles WHERE timeframe='M5' ORDER BY symbol_name, open_time"
        )
        assert {(row["symbol_name"], row["open_time"]) for row in produced} == {
            (label, stamp) for label, friday, sunday in cases for stamp in (friday, sunday)
        }

        # A previously materialized closure-period HTF candle must be excluded at read time.
        await connection.execute("""
            INSERT INTO candles VALUES (
                $1,'READTEST','M5',$2,1.1,1.2,1.0,1.1,1,
                NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'DUKASCOPY',TRUE
            ), (
                $3,'READTEST','M5',$4,1.1,1.2,1.0,1.1,1,
                NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'DUKASCOPY',TRUE
            )
        """, uuid4(), datetime(2025, 1, 4, 12, tzinfo=timezone.utc),
             uuid4(), datetime(2025, 1, 3, 12, tzinfo=timezone.utc))
        readable = await connection.fetch(
            f"SELECT open_time FROM candles WHERE symbol_name='READTEST' AND timeframe='M5' AND {MARKET_OPEN_SQL} ORDER BY open_time"
        )
        assert [row["open_time"] for row in readable] == [
            datetime(2025, 1, 3, 12, tzinfo=timezone.utc)
        ]
    finally:
        await connection.close()
