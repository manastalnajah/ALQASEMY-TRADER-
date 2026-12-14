from datetime import datetime, timezone

from scripts.aggregate_historical_candles import (
    TIMEFRAMES,
    UPSERT_SQL,
    parse_optional_datetime,
)


def test_supported_aggregation_timeframes_have_exact_minute_widths():
    assert TIMEFRAMES == {"M5": 5, "M15": 15, "H1": 60}


def test_aggregation_uses_utc_epoch_bucket_boundaries():
    assert "date_bin($1::interval, open_time, TIMESTAMPTZ '1970-01-01 00:00:00+00')" in UPSERT_SQL


def test_aggregation_uses_only_closed_m1_candles():
    assert "timeframe = 'M1'" in UPSERT_SQL
    assert "is_closed = TRUE" in UPSERT_SQL


def test_aggregation_skips_incomplete_or_unaligned_buckets():
    assert "HAVING COUNT(*) = $5" in UPSERT_SQL
    assert "MAX(open_time) - MIN(open_time) = ($5 - 1) * INTERVAL '1 minute'" in UPSERT_SQL
    assert "BOOL_AND(date_trunc('minute', open_time) = open_time)" in UPSERT_SQL


def test_aggregation_rejects_mixed_data_sources_inside_a_bucket():
    assert "COUNT(DISTINCT COALESCE(data_source, 'LEGACY')) = 1" in UPSERT_SQL


def test_ask_ohlc_is_written_only_when_every_minute_has_complete_ask():
    assert "BOOL_AND(ask_open IS NOT NULL AND ask_high IS NOT NULL" in UPSERT_SQL
    assert "AND ask_low IS NOT NULL AND ask_close IS NOT NULL)" in UPSERT_SQL


def test_aggregation_date_filters_are_utc_and_end_exclusive():
    start = parse_optional_datetime("2025-01-01T03:00:00+03:00")
    end = parse_optional_datetime("2025-01-02T00:00:00Z")
    assert start == datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2025, 1, 2, 0, 0, tzinfo=timezone.utc)



def test_database_aggregation_filters_friday_weekend_closure_before_grouping():
    assert "open_time AT TIME ZONE 'America/New_York'" in UPSERT_SQL
    assert "EXTRACT(DOW FROM open_time AT TIME ZONE 'America/New_York') = 5" in UPSERT_SQL
    assert "EXTRACT(DOW FROM open_time AT TIME ZONE 'America/New_York') = 6" in UPSERT_SQL
    assert "EXTRACT(DOW FROM open_time AT TIME ZONE 'America/New_York') = 0" in UPSERT_SQL
    assert "GROUP BY symbol_name" in UPSERT_SQL
