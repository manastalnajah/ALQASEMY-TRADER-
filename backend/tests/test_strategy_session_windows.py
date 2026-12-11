from datetime import date, datetime, timedelta, timezone

from app.services.regime_strategy_engine import _previous_completed_session


def _bars(day, count=100):
    start = datetime(day.year, day.month, day.day, 0, 0, tzinfo=timezone.utc)
    return [
        {"open_time": (start + timedelta(minutes=5 * i)).isoformat(), "close": 1.0}
        for i in range(count)
    ]


def test_previous_session_uses_friday_when_current_day_is_monday():
    friday = date(2026, 12, 4)
    monday = date(2026, 12, 7)
    thursday = date(2026, 12, 3)
    candles = _bars(thursday) + _bars(friday)
    selected = _previous_completed_session(candles, monday, minimum_bars=100)
    assert len(selected) == 100
    assert selected[0]["open_time"].startswith("2026-12-04")


def test_previous_session_requires_a_complete_prior_session():
    current_day = date(2026, 12, 7)
    selected = _previous_completed_session(_bars(current_day), current_day)
    assert selected == []


def test_previous_session_does_not_mix_multiple_dates():
    prior_day = date(2026, 12, 6)
    current_day = date(2026, 12, 7)
    candles = _bars(prior_day, 99) + _bars(current_day, 120)
    selected = _previous_completed_session(candles, current_day, minimum_bars=100)
    assert selected == []
