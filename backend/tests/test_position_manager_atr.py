from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services.position_manager import SmartPositionManager


def test_position_manager_wilder_atr_stays_positive_after_flat_tail():
    bars = [{"close": 100.0, "high": 100.0, "low": 100.0}]
    for high, low, close in [
        (101.0, 100.0, 101.0),
        (102.0, 101.0, 102.0),
        (103.0, 102.0, 103.0),
        (103.0, 103.0, 103.0),
        (103.0, 103.0, 103.0),
        (103.0, 103.0, 103.0),
    ]:
        bars.append({"high": high, "low": low, "close": close})
    atr = SmartPositionManager._calculate_atr_distance(bars, 3)
    assert atr is not None and atr > 0


def test_position_manager_atr_requires_enough_closed_bars():
    bars = [{"high": 1.0, "low": 1.0, "close": 1.0}] * 3
    assert SmartPositionManager._calculate_atr_distance(bars, 3) is None


def test_position_manager_atr_rejects_stale_market_data():
    latest = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    assert SmartPositionManager._atr_data_is_fresh(
        latest, "M15", latest + timedelta(minutes=35)
    )
    assert not SmartPositionManager._atr_data_is_fresh(
        latest, "M15", latest + timedelta(minutes=50)
    )


def test_sell_position_peak_price_is_updated_using_sell_direction():
    source = (Path(__file__).parents[1] / "app" / "services" / "position_manager.py").read_text(
        encoding="utf-8"
    )
    call = source[source.index("state = await self.command_repo.update_peak_profit"):source.index("# --------------------------------------------------------\n        # 3.")]
    assert "position_type=side" in call
