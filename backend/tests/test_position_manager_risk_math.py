from datetime import datetime, timezone

import pytest

from app.services.position_manager import SmartPositionManager


def test_initial_risk_uses_broker_tick_value_not_symbol_name_multiplier():
    risk = SmartPositionManager._calculate_initial_risk(
        side="BUY", entry=1.1000, sl=1.0950, volume=0.20,
        tick_size=0.00001, tick_value=1.0,
    )
    assert risk == pytest.approx(100.0)


def test_profit_lock_converts_account_currency_using_tick_economics():
    sl = SmartPositionManager._money_to_sl(
        side="BUY", entry=1.1000, money=5.0, volume=0.20,
        tick_size=0.00001, tick_value=1.0,
    )
    assert sl == pytest.approx(1.10025)


def test_invalid_tick_economics_fail_closed():
    assert SmartPositionManager._calculate_initial_risk(
        side="BUY", entry=1.1, sl=1.0, volume=1.0,
        tick_size=0.0, tick_value=1.0,
    ) == 0.0
    assert SmartPositionManager._money_to_sl(
        side="SELL", entry=1.1, money=10, volume=1,
        tick_size=0.00001, tick_value=0,
    ) is None


class _Mappings:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return _Mappings(self._rows)


class _DB:
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, *_args, **_kwargs):
        return _Result(self.rows)


@pytest.mark.asyncio
async def test_atr_is_calculated_from_recent_closed_candles():
    now = datetime.now(timezone.utc)
    from datetime import timedelta
    rows = [
        {"open_time": now, "high": 1.4, "low": 1.2, "close": 1.3},
        {"open_time": now - timedelta(minutes=15), "high": 1.3, "low": 1.1, "close": 1.2},
        {"open_time": now - timedelta(minutes=30), "high": 1.2, "low": 1.0, "close": 1.1},
    ]
    manager = SmartPositionManager(_DB(rows))
    atr = await manager._fetch_atr_distance(symbol="EURUSD", timeframe="M15", period=2)
    assert atr == pytest.approx(0.20)


@pytest.mark.asyncio
async def test_atr_rejects_stale_candles():
    from datetime import timedelta

    stale = datetime.now(timezone.utc) - timedelta(hours=2)
    rows = [
        {"open_time": stale, "high": 1.4, "low": 1.2, "close": 1.3},
        {"open_time": stale - timedelta(minutes=15), "high": 1.3, "low": 1.1, "close": 1.2},
        {"open_time": stale - timedelta(minutes=30), "high": 1.2, "low": 1.0, "close": 1.1},
    ]
    manager = SmartPositionManager(_DB(rows))
    assert await manager._fetch_atr_distance(
        symbol="EURUSD", timeframe="M15", period=2
    ) is None
