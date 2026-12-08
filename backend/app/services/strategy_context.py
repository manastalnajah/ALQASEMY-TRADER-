"""Deterministic named-strategy inputs derived only from closed M5 candles."""
from __future__ import annotations

import math
from typing import Any

import pandas as pd

from app.indicators.moving_average import calculate_sma
from app.indicators.atr import calculate_atr
from app.indicators.rsi import calculate_rsi


def apply_closed_candle_strategy_context(
    market_data: dict[str, Any], candles: list[dict[str, Any]], point: float,
) -> dict[str, Any]:
    """Populate common strategy features identically for live and historical paths."""
    market_data["point"] = float(point or 0.0)
    if not candles:
        market_data.update({
            "strategy_close": 0.0, "close_prev": None, "rsi": None, "rsi_prev": None,
            "ma_14": None, "ma_14_prev": None, "atr": None, "support": 0.0, "resistance": 0.0,
        })
        return market_data

    frame = pd.DataFrame(candles)
    close = pd.to_numeric(frame["close"], errors="coerce")
    high = pd.to_numeric(frame["high"], errors="coerce")
    low = pd.to_numeric(frame["low"], errors="coerce")
    market_data["strategy_close"] = float(close.iloc[-1])
    market_data["close_prev"] = float(close.iloc[-2]) if len(close) >= 2 else None
    if len(frame) >= 40:
        market_data["support"] = float(low.tail(40).min())
        market_data["resistance"] = float(high.tail(40).max())
    else:
        market_data["support"] = 0.0
        market_data["resistance"] = 0.0

    rsi = calculate_rsi(frame, "close", 14)
    sma = calculate_sma(frame, "close", 14)
    atr = calculate_atr(frame, 14)
    market_data["rsi"] = float(rsi.iloc[-1]) if len(rsi) and math.isfinite(float(rsi.iloc[-1])) else None
    market_data["rsi_prev"] = (
        float(rsi.iloc[-2]) if len(rsi) >= 2 and math.isfinite(float(rsi.iloc[-2])) else None
    )
    market_data["ma_14"] = float(sma.iloc[-1]) if len(sma) and math.isfinite(float(sma.iloc[-1])) else None
    market_data["ma_14_prev"] = (
        float(sma.iloc[-2]) if len(sma) >= 2 and math.isfinite(float(sma.iloc[-2])) else None
    )
    market_data["atr"] = float(atr.iloc[-1]) if len(atr) and math.isfinite(float(atr.iloc[-1])) else None
    return market_data
