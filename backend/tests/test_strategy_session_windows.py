from datetime import date, datetime, timedelta, timezone

from app.services.regime_strategy_engine import (
    PreviousSessionFloorFadeStrategy,
    StrategyRegistry,
    _previous_completed_session,
)


def _bars(day, count=100):
    start = datetime(day.year, day.month, day.day, 0, 0, tzinfo=timezone.utc)
    return [
        {"open_time": (start + timedelta(minutes=5 * i)).isoformat(), "close": 1.0}
        for i in range(count)
    ]


def test_previous_session_uses_friday_when_current_day_is_monday():
    thursday = date(2026, 12, 3)
    friday = date(2026, 12, 4)
    monday = date(2026, 12, 7)
    selected = _previous_completed_session(_bars(thursday) + _bars(friday), monday)
    assert len(selected) == 100
    assert selected[0]["open_time"].startswith("2026-12-04")


def test_previous_session_requires_a_complete_prior_session():
    current_day = date(2026, 12, 7)
    assert _previous_completed_session(_bars(current_day), current_day) == []


def test_previous_session_skips_partial_sunday_and_uses_friday():
    friday = date(2026, 12, 4)
    sunday = date(2026, 12, 6)
    monday = date(2026, 12, 7)
    selected = _previous_completed_session(
        _bars(friday, 100) + _bars(sunday, 99) + _bars(monday, 120),
        monday,
    )
    assert len(selected) == 100
    assert selected[0]["open_time"].startswith("2026-12-04")


def test_session_fade_version_is_bumped_for_weekend_safe_session_selection():
    strategy = PreviousSessionFloorFadeStrategy()
    assert strategy.spec.version == "1.1.0"
    assert StrategyRegistry().get("previous_session_floor_fade").spec.version == "1.1.0"



def test_latest_complete_session_wins_over_older_complete_session():
    friday = date(2026, 12, 4)
    sunday = date(2026, 12, 6)
    monday = date(2026, 12, 7)
    selected = _previous_completed_session(
        _bars(friday, 100) + _bars(sunday, 110), monday
    )
    assert len(selected) == 110
    assert selected[0]["open_time"].startswith("2026-12-06")
