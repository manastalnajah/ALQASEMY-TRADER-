import pandas as pd

from scripts.diagnose_signal_rejections import _production_closed_windows


def _frame(count: int, minutes: int, *, start: str = "2025-12-01T00:00:00Z") -> pd.DataFrame:
    opened = pd.date_range(start, periods=count, freq=f"{minutes}min")
    return pd.DataFrame({
        "open_time": opened,
        "close_time": opened + pd.Timedelta(minutes=minutes),
    })


def test_diagnostic_windows_match_live_closed_candle_limits():
    m5 = _frame(300, 5)
    m15 = _frame(150, 15)
    h1 = _frame(150, 60, start="2025-11-26T20:00:00Z")
    decision_time = m5.iloc[-1]["close_time"]

    window_m5, closed_m15, closed_h1 = _production_closed_windows(
        m5, m15, h1, len(m5) - 1, decision_time
    )

    assert len(window_m5) == 250
    assert len(closed_m15) == 100
    assert len(closed_h1) == 100
    assert window_m5.iloc[0]["open_time"] == m5.iloc[50]["open_time"]
    assert (closed_m15["close_time"] <= decision_time).all()
    assert (closed_h1["close_time"] <= decision_time).all()


def test_diagnostic_windows_exclude_unclosed_higher_timeframe_candles():
    m5 = _frame(300, 5)
    m15 = _frame(150, 15)
    h1 = _frame(150, 60)
    decision_time = m5.iloc[-1]["close_time"]

    _, closed_m15, closed_h1 = _production_closed_windows(
        m5, m15, h1, len(m5) - 1, decision_time
    )

    assert closed_m15["close_time"].max() <= decision_time
    assert closed_h1["close_time"].max() <= decision_time
