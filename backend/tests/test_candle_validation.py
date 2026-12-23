from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.domain.schemas import CandleItem, CandlesSyncRequest


def _candle(**overrides):
    values = {
        "symbol": "EURUSD",
        "timeframe": "M5",
        "open_time": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "open": 1.1000,
        "high": 1.1010,
        "low": 1.0990,
        "close": 1.1005,
        "volume": 10,
        "is_closed": True,
    }
    values.update(overrides)
    return values


def test_live_candle_rejects_inconsistent_ohlc():
    with pytest.raises(ValidationError, match="high must be"):
        CandleItem.model_validate(_candle(high=1.0995))


def test_live_candle_rejects_naive_timestamp():
    with pytest.raises(ValidationError, match="timezone-aware"):
        CandleItem.model_validate(_candle(open_time=datetime(2026, 1, 1)))


def test_live_candle_rejects_non_finite_prices():
    with pytest.raises(ValidationError):
        CandleItem.model_validate(_candle(close=float("nan")))


def test_candle_sync_rejects_symbol_or_timeframe_mismatch():
    payload = {
        "account_number": 123,
        "broker": "Broker",
        "server": "Demo",
        "symbol": "EURUSD",
        "timeframe": "M5",
        "ea_id": "ea-1",
        "candles": [_candle(symbol="GBPUSD")],
    }
    with pytest.raises(ValidationError, match="symbol does not match"):
        CandlesSyncRequest.model_validate(payload)


def test_candle_sync_rejects_duplicate_timestamps():
    first = _candle()
    second = _candle(open=1.1001, high=1.1011, low=1.0991, close=1.1006)
    payload = {
        "account_number": 123,
        "broker": "Broker",
        "server": "Demo",
        "symbol": "EURUSD",
        "timeframe": "M5",
        "ea_id": "ea-1",
        "candles": [first, second],
    }
    with pytest.raises(ValidationError, match="duplicate candle timestamp"):
        CandlesSyncRequest.model_validate(payload)
