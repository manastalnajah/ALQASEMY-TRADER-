"""Causal multi-timeframe market-structure analysis.

Only closed candles are accepted by callers. Swing points are not visible until
their right-hand confirmation bars have closed. Breaks require a close-through,
an ATR-normalized buffer, and a fresh structural level.
"""
from __future__ import annotations

import math
from statistics import mean
from typing import Any, Mapping, Sequence


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _atr(candles: Sequence[Mapping[str, Any]], period: int = 14) -> float | None:
    if len(candles) < period + 1:
        return None
    previous = _number(candles[0].get("close"))
    if previous is None:
        return None
    ranges = []
    for candle in candles[1:]:
        high, low, close = (_number(candle.get(k)) for k in ("high", "low", "close"))
        if high is None or low is None or close is None or high < low:
            return None
        ranges.append(max(high - low, abs(high - previous), abs(low - previous)))
        previous = close
    if len(ranges) < period:
        return None
    value = mean(ranges[:period])
    for item in ranges[period:]:
        value = ((period - 1) * value + item) / period
    return value if value > 0 and math.isfinite(value) else None


class MarketStructureEngine:
    """Causal swing/BOS/CHoCH engine and fail-closed MTF entry gate."""

    VERSION = "market-structure/2.0.0"
    MIN_CANDLES = 40
    SWING_LEFT = 2
    SWING_RIGHT = 2
    MAX_LEVEL_AGE = 40
    BREAK_BUFFER_ATR = 0.05

    def __init__(self, quant_analyzer=None):
        self.quant = quant_analyzer

    def _find_swings(self, candles: Sequence[Mapping[str, Any]],
                     left: int = 2, right: int = 2) -> dict:
        highs, lows = [], []
        # A pivot at i is emitted only after all 'right' confirmation candles
        # are present in this closed-candle snapshot.
        for i in range(left, len(candles) - right):
            high = _number(candles[i].get("high"))
            low = _number(candles[i].get("low"))
            if high is None or low is None:
                continue
            neighbours = candles[i-left:i] + candles[i+1:i+right+1]
            nh = [_number(c.get("high")) for c in neighbours]
            nl = [_number(c.get("low")) for c in neighbours]
            if any(v is None for v in nh + nl):
                continue
            if all(high > v for v in nh):
                highs.append({"index": i, "price": high})
            if all(low < v for v in nl):
                lows.append({"index": i, "price": low})
        return {"highs": highs, "lows": lows}

    def _analyze_timeframe_structure(self, candles: Sequence[Mapping[str, Any]],
                                     name: str) -> dict:
        if len(candles) < self.MIN_CANDLES:
            return {"trend": "UNKNOWN", "bos": "NONE", "choch": "NONE",
                    "structure": "UNKNOWN", "reason": "insufficient_closed_candles"}
        atr = _atr(candles)
        closes = [_number(c.get("close")) for c in candles]
        if atr is None or any(v is None for v in closes):
            return {"trend": "UNKNOWN", "bos": "NONE", "choch": "NONE",
                    "structure": "UNKNOWN", "reason": "invalid_ohlc_or_atr"}

        swings = self._find_swings(candles, self.SWING_LEFT, self.SWING_RIGHT)
        highs, lows = swings["highs"], swings["lows"]
        if len(highs) < 2 or len(lows) < 2:
            return {"trend": "UNKNOWN", "bos": "NONE", "choch": "NONE",
                    "structure": "UNKNOWN", "reason": "insufficient_confirmed_swings"}

        last_high, prev_high = highs[-1], highs[-2]
        last_low, prev_low = lows[-1], lows[-2]
        if len(candles) - 1 - last_high["index"] > self.MAX_LEVEL_AGE or len(candles) - 1 - last_low["index"] > self.MAX_LEVEL_AGE:
            return {"trend": "UNKNOWN", "bos": "NONE", "choch": "NONE",
                    "structure": "UNKNOWN", "reason": "stale_structural_levels"}

        hh = last_high["price"] > prev_high["price"] + atr * 0.02
        lh = last_high["price"] < prev_high["price"] - atr * 0.02
        hl = last_low["price"] > prev_low["price"] + atr * 0.02
        ll = last_low["price"] < prev_low["price"] - atr * 0.02

        structure = "RANGE"
        if hh and hl:
            structure = "BULLISH"
        elif lh and ll:
            structure = "BEARISH"

        previous_close, current_close = closes[-2], closes[-1]
        buffer = atr * self.BREAK_BUFFER_ATR
        bullish_break = previous_close <= last_high["price"] and current_close > last_high["price"] + buffer
        bearish_break = previous_close >= last_low["price"] and current_close < last_low["price"] - buffer

        bos, choch = "NONE", "NONE"
        trend = {"BULLISH": "TREND_UP", "BEARISH": "TREND_DOWN"}.get(structure, "RANGE")
        if bullish_break:
            if structure == "BULLISH":
                bos, trend = "BULLISH_BOS", "TREND_UP"
            else:
                choch, trend = "BULLISH_CHOCH", "TRANSITION_UP"
        elif bearish_break:
            if structure == "BEARISH":
                bos, trend = "BEARISH_BOS", "TREND_DOWN"
            else:
                choch, trend = "BEARISH_CHOCH", "TRANSITION_DOWN"

        return {
            "trend": trend, "structure": structure, "bos": bos, "choch": choch,
            "last_high": last_high["price"], "last_low": last_low["price"],
            "last_high_index": last_high["index"], "last_low_index": last_low["index"],
            "atr": atr, "swing_count_high": len(highs), "swing_count_low": len(lows),
            "version": self.VERSION, "reason": "confirmed_closed_candle_structure",
        }

    def analyze_structure(self, candles_h1, candles_m15, candles_m5) -> dict:
        return {
            "H1": self._analyze_timeframe_structure(candles_h1, "H1"),
            "M15": self._analyze_timeframe_structure(candles_m15, "M15"),
            "M5": self._analyze_timeframe_structure(candles_m5, "M5"),
            "version": self.VERSION,
        }

    def evaluate_candidate(self, candidate_signal: dict, structure: dict,
                           quant_report: dict) -> dict:
        signal = str(candidate_signal.get("signal", "")).upper()
        if not signal.startswith(("BUY", "SELL")):
            return {"approved": False, "reason": "invalid_or_non_directional_signal"}
        side = "UP" if signal.startswith("BUY") else "DOWN"

        if not isinstance(structure, dict) or not isinstance(quant_report, dict):
            return {"approved": False, "reason": "missing_structure_or_quant_report"}
        h1, m15, m5 = (structure.get(k) or {} for k in ("H1", "M15", "M5"))
        for name, frame in (("H1", h1), ("M15", m15), ("M5", m5)):
            if frame.get("trend") in (None, "UNKNOWN") or frame.get("reason") in {
                "insufficient_closed_candles", "invalid_ohlc_or_atr",
                "insufficient_confirmed_swings", "stale_structural_levels",
            }:
                return {"approved": False, "reason": f"{name.lower()}_structure_unavailable"}

        quant_status = str(quant_report.get("status", "")).lower()
        if quant_status != "success":
            return {"approved": False, "reason": "quant_analysis_unavailable"}
        regime = str(quant_report.get("market_regime", "")).upper()
        if regime != "TRENDING":
            return {"approved": False, "reason": f"quant_regime_not_trending:{regime or 'UNKNOWN'}"}
        hurst = _number(quant_report.get("hurst_exponent"))
        if hurst is None or hurst <= 0.55:
            return {"approved": False, "reason": "quant_trend_persistence_not_confirmed"}
        quant_signal = str(quant_report.get("suggested_signal", "NEUTRAL")).upper()
        if quant_signal in {"BUY", "SELL"} and quant_signal != signal:
            return {"approved": False, "reason": "quant_direction_conflicts_with_candidate"}

        h1_trend, m15_trend, m5_trend = h1.get("trend"), m15.get("trend"), m5.get("trend")
        expected = f"TREND_{side}"
        if h1_trend != expected:
            return {"approved": False, "reason": "h1_primary_direction_not_aligned"}
        if m15_trend != expected:
            return {"approved": False, "reason": "m15_confirmation_missing_or_opposed"}
        aligned_prefix = "BULLISH" if side == "UP" else "BEARISH"
        opposing_prefix = "BEARISH" if side == "UP" else "BULLISH"
        m5_bos = f"{aligned_prefix}_BOS"
        m5_choch = str(m5.get("choch", "NONE")).upper()
        # A CHoCH is a directional event: reject only a change against the
        # candidate. A same-direction CHoCH may serve as the M5 entry trigger.
        if m5_choch == f"{opposing_prefix}_CHOCH":
            return {"approved": False, "reason": "m5_countertrend_change_of_character"}
        if (m5.get("bos") != m5_bos and m5_trend != expected
                and m5_choch != f"{aligned_prefix}_CHOCH"):
            return {"approved": False, "reason": "m5_entry_structure_not_aligned"}
        return {
            "approved": True,
            "reason": "confirmed_h1_m15_trend_m5_trigger_and_quant_persistence",
            "evidence": {"side": side, "hurst": hurst, "quant_regime": regime,
                         "h1": h1_trend, "m15": m15_trend, "m5": m5_trend},
        }

    def evaluate_open_position(self, position_side: str, structure: dict,
                               quant_report: dict) -> dict:
        side = str(position_side).upper()
        h1 = structure.get("H1", {})
        m15 = structure.get("M15", {})
        if side == "BUY" and h1.get("trend") == "TREND_DOWN" and m15.get("trend") == "TREND_DOWN":
            return {"action": "CLOSE", "reason": "MSCE bailout: confirmed H1/M15 bearish reversal"}
        if side == "SELL" and h1.get("trend") == "TREND_UP" and m15.get("trend") == "TREND_UP":
            return {"action": "CLOSE", "reason": "MSCE bailout: confirmed H1/M15 bullish reversal"}
        return {"action": "HOLD", "reason": "no confirmed opposing H1/M15 structure"}
