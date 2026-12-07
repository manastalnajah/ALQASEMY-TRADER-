import pandas as pd

from app.strategies import golden_setup


def test_golden_setup_accepts_rsi_continuation_without_exact_cross(monkeypatch):
    count = 220
    candles = [
        {"open": 1.099, "high": 1.102, "low": 1.098, "close": 1.100}
        for _ in range(count)
    ]
    monkeypatch.setattr(
        golden_setup, "calculate_ema",
        lambda frame, column, period: pd.Series([1.095] * len(frame), index=frame.index),
    )
    rsi_values = [54.0] * (count - 1) + [56.0]
    monkeypatch.setattr(
        golden_setup, "calculate_rsi",
        lambda frame, column, period: pd.Series(rsi_values, index=frame.index),
    )
    monkeypatch.setattr(
        golden_setup, "calculate_adx",
        lambda frame, period: pd.DataFrame({"ADX": [30.0] * len(frame)}, index=frame.index),
    )

    result = golden_setup.GoldenSetupStrategy().analyze(
        {"symbol": "EURUSD", "candles": candles}
    )
    assert result["decision"] == "BUY"
