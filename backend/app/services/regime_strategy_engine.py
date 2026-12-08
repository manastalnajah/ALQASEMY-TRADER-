"""Regime-adaptive strategy selection with independent playbooks.

The engine selects one strategy family for the current market regime instead of
requiring unrelated trend and mean-reversion strategies to vote unanimously.
All calculations use closed candles supplied by the caller.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd

from app.indicators.adx import calculate_adx
from app.indicators.atr import calculate_atr
from app.indicators.moving_average import calculate_ema
from app.indicators.rsi import calculate_rsi
from app.services.consensus_engine import StrategyVote, ConsensusResult
from app.services.named_strategy_consensus import NamedStrategyConsensus


MIN_HISTORY = 60
TREND_ADX_MIN = 18.0
RANGE_ADX_MAX = 16.0
TREND_SCORE_MIN = 70
RANGE_SCORE_MIN = 75


def _frame(raw: Any) -> pd.DataFrame | None:
    if not isinstance(raw, (list, tuple)) or len(raw) < MIN_HISTORY:
        return None
    try:
        frame = pd.DataFrame(raw)
        for col in ("open", "high", "low", "close"):
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
        frame = frame.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
        if len(frame) < MIN_HISTORY:
            return None
        values = frame[["open", "high", "low", "close"]].tail(MIN_HISTORY).to_numpy()
        if not all(math.isfinite(float(value)) and float(value) > 0 for row in values for value in row):
            return None
        if (frame["high"] < frame[["open", "close", "low"]].max(axis=1)).any():
            return None
        if (frame["low"] > frame[["open", "close", "high"]].min(axis=1)).any():
            return None
        return frame
    except (TypeError, ValueError, KeyError):
        return None


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _direction(fast: float, slow: float, plus_di: float, minus_di: float) -> str:
    if fast > slow and plus_di > minus_di:
        return "BUY"
    if fast < slow and minus_di > plus_di:
        return "SELL"
    return "HOLD"


def _vote(layer: str, direction: str, market: dict, snapshot_id: str,
          candle_time: str, reason: str, ready: bool = True) -> StrategyVote:
    return StrategyVote(
        layer=layer, direction=direction,
        symbol=str(market.get("symbol", "")).upper(),
        timeframe=str(market.get("timeframe", "M5")).upper(),
        snapshot_id=snapshot_id, candle_time=candle_time,
        ready=ready, reason=reason,
    )


def _enabled_playbooks(settings: Any) -> tuple[bool, bool, tuple[str, ...]]:
    configured = tuple(
        str(name).strip().lower()
        for name in getattr(settings, "enabled_strategies", ())
        if str(name).strip()
    )
    adaptive = "regime_adaptive" in configured or "adaptive" in configured
    trend = adaptive or any(name in configured for name in ("golden", "golden_setup"))
    mean_reversion = adaptive or any(
        name in configured for name in ("rsi", "rsi_reversion", "rsi_mean_reversion", "mean_reversion")
    )
    if trend and not bool(getattr(settings, "allow_golden_setup", True)):
        trend = False
    # Mean reversion is a distinct playbook, not a second vote against trend.
    return trend, mean_reversion, configured


def evaluate_regime_strategy(
    market: dict,
    structure: dict,
    quant: dict,
    snapshot_id: str,
    candle_time: str,
    settings: Any,
) -> dict:
    """Return one regime-selected BUY/SELL candidate or a diagnostic HOLD."""
    symbol = str(market.get("symbol", "")).upper()
    m5 = _frame(market.get("candles", []))
    m15 = _frame(market.get("candles_m15", []))
    h1 = _frame(market.get("candles_h1", []))
    trend_enabled, range_enabled, configured = _enabled_playbooks(settings)

    def blocked(reason: str, layer: str = "readiness", diagnostics: dict | None = None) -> dict:
        votes = (
            _vote("regime", "HOLD", market, snapshot_id, candle_time, reason, False),
            _vote("setup", "HOLD", market, snapshot_id, candle_time, reason, False),
            _vote("execution", "HOLD", market, snapshot_id, candle_time, reason, False),
        )
        consensus = ConsensusResult(False, "HOLD", reason, snapshot_id, votes)
        named = NamedStrategyConsensus(False, "HOLD", None, reason, {})
        return {
            "approved": False, "direction": "HOLD", "reason": reason,
            "stage": "regime_strategy_v2", "votes": votes, "consensus": consensus,
            "strategy_votes": {}, "named_consensus": named, "active_strategies": (),
            "diagnostics": diagnostics or {},
        }

    if not symbol or not snapshot_id or not candle_time:
        return blocked("missing_snapshot_identity")
    if m5 is None or m15 is None or h1 is None:
        return blocked("insufficient_or_invalid_closed_candle_history", diagnostics={
            "m5_bars": len(market.get("candles", []) or []),
            "m15_bars": len(market.get("candles_m15", []) or []),
            "h1_bars": len(market.get("candles_h1", []) or []),
            "minimum_bars": MIN_HISTORY,
        })
    if not trend_enabled and not range_enabled:
        return blocked("no_enabled_regime_playbook", diagnostics={"configured": configured})

    # A missing spread is not silently treated as free execution.
    spread = _number(market.get("spread_points"))
    max_spread_value = _number(market.get("max_spread_points"))
    max_spread = 350.0 if max_spread_value is None else max_spread_value
    if spread is None or spread < 0 or spread > max_spread:
        return blocked("spread_missing_or_above_limit", diagnostics={
            "spread_points": spread, "max_spread_points": max_spread,
        })

    h1_ema20 = float(calculate_ema(h1, "close", 20).iloc[-1])
    h1_ema50 = float(calculate_ema(h1, "close", 50).iloc[-1])
    h1_adx_frame = calculate_adx(h1, 14)
    h1_adx = _number(h1_adx_frame["ADX"].iloc[-1])
    h1_plus = _number(h1_adx_frame["+DI"].iloc[-1])
    h1_minus = _number(h1_adx_frame["-DI"].iloc[-1])
    h1_atr = _number(calculate_atr(h1, 14).iloc[-1])
    if None in (h1_adx, h1_plus, h1_minus, h1_atr) or h1_atr <= 0:
        return blocked("invalid_H1_regime_indicators")
    h1_direction = _direction(h1_ema20, h1_ema50, h1_plus, h1_minus)

    m15_ema20 = float(calculate_ema(m15, "close", 20).iloc[-1])
    m15_ema50 = float(calculate_ema(m15, "close", 50).iloc[-1])
    m15_adx_frame = calculate_adx(m15, 14)
    m15_adx = _number(m15_adx_frame["ADX"].iloc[-1])
    m15_plus = _number(m15_adx_frame["+DI"].iloc[-1])
    m15_minus = _number(m15_adx_frame["-DI"].iloc[-1])
    if None in (m15_adx, m15_plus, m15_minus):
        return blocked("invalid_M15_confirmation_indicators")
    m15_direction = _direction(m15_ema20, m15_ema50, m15_plus, m15_minus)

    close = m5["close"]
    open_ = m5["open"]
    high = m5["high"]
    low = m5["low"]
    atr_series = calculate_atr(m5, 14)
    rsi_series = calculate_rsi(m5, "close", 14)
    atr = _number(atr_series.iloc[-1])
    rsi_now = _number(rsi_series.iloc[-1])
    rsi_prev = _number(rsi_series.iloc[-2])
    if None in (atr, rsi_now, rsi_prev) or atr <= 0:
        return blocked("invalid_M5_entry_indicators")

    price = float(close.iloc[-1])
    previous_close = float(close.iloc[-2])
    candle_open = float(open_.iloc[-1])
    ema20_m5 = float(calculate_ema(m5, "close", 20).iloc[-1])
    structure_h1 = str((structure or {}).get("H1", {}).get("trend", "")).upper()
    structure_m15 = str((structure or {}).get("M15", {}).get("trend", "")).upper()
    quant_regime = str((quant or {}).get("market_regime", "UNKNOWN")).upper()
    diagnostics = {
        "symbol": symbol, "regime_adx_h1": round(h1_adx, 4),
        "h1_direction": h1_direction, "m15_direction": m15_direction,
        "m15_adx": round(m15_adx, 4), "rsi14_m5": round(rsi_now, 4),
        "atr14_m5": atr, "spread_points": spread, "max_spread_points": max_spread,
        "quant_regime_advisory": quant_regime,
        "structure_h1_advisory": structure_h1,
        "structure_m15_advisory": structure_m15,
        "configured_playbooks": configured,
    }

    selected_name = None
    direction = "HOLD"
    score = 0
    score_parts: dict[str, int] = {}
    regime = "TRANSITIONAL"

    # Trend-following playbook: H1 regime + M15 directional confirmation +
    # M5 pullback reclaim. RSI and structure add confidence; they do not veto
    # a valid setup merely because they abstain.
    if trend_enabled and h1_adx >= TREND_ADX_MIN and h1_direction in ("BUY", "SELL"):
        regime = "TRENDING"
        if m15_direction == h1_direction:
            direction = h1_direction
            score_parts["h1_trend_and_adx"] = 25
            score_parts["m15_alignment"] = 20
            if direction == "BUY":
                pullback_reclaim = (
                    float(low.iloc[-1]) <= ema20_m5 + 0.20 * atr
                    and price > ema20_m5 and price > candle_open and price > previous_close
                )
                rsi_ok = 45.0 <= rsi_now <= 68.0
                structure_ok = structure_h1 in ("TREND_UP", "TRANSITION_UP") and structure_m15 in ("TREND_UP", "TRANSITION_UP")
            else:
                pullback_reclaim = (
                    float(high.iloc[-1]) >= ema20_m5 - 0.20 * atr
                    and price < ema20_m5 and price < candle_open and price < previous_close
                )
                rsi_ok = 32.0 <= rsi_now <= 55.0
                structure_ok = structure_h1 in ("TREND_DOWN", "TRANSITION_DOWN") and structure_m15 in ("TREND_DOWN", "TRANSITION_DOWN")
            if pullback_reclaim:
                score_parts["m5_pullback_reclaim"] = 25
            if rsi_ok:
                score_parts["rsi_momentum_support"] = 10
            if structure_ok:
                score_parts["structure_support"] = 10
            score_parts["spread_quality"] = 10
            score = sum(score_parts.values())
            selected_name = "trend_pullback_v2"
            diagnostics["setup_triggered"] = pullback_reclaim
            diagnostics["rsi_support"] = rsi_ok
            diagnostics["score_parts"] = score_parts
            diagnostics["score"] = score
            diagnostics["minimum_score"] = TREND_SCORE_MIN
            if not pullback_reclaim or score < TREND_SCORE_MIN:
                return blocked("trend_setup_not_confirmed", diagnostics=diagnostics)
        else:
            return blocked("higher_timeframe_trend_not_aligned", diagnostics=diagnostics)

    # Mean-reversion is considered only in a demonstrably weak-trend regime.
    # It uses a Bollinger re-entry plus RSI turn, not a prediction that price
    # must return to a simple moving average.
    elif range_enabled and h1_adx <= RANGE_ADX_MAX and m15_adx <= 22.0:
        regime = "RANGE"
        m5_mid = close.rolling(20).mean()
        m5_std = close.rolling(20).std(ddof=0)
        lower = m5_mid - 2.0 * m5_std
        upper = m5_mid + 2.0 * m5_std
        prev_lower, now_lower = _number(lower.iloc[-2]), _number(lower.iloc[-1])
        prev_upper, now_upper = _number(upper.iloc[-2]), _number(upper.iloc[-1])
        if None in (prev_lower, now_lower, prev_upper, now_upper):
            return blocked("invalid_range_bands", diagnostics=diagnostics)
        buy_reentry = float(close.iloc[-2]) <= prev_lower and price > now_lower
        sell_reentry = float(close.iloc[-2]) >= prev_upper and price < now_upper
        if buy_reentry and sell_reentry:
            return blocked("ambiguous_two_sided_range_reentry", diagnostics=diagnostics)
        if buy_reentry:
            direction = "BUY"
            score_parts = {"low_ADX_range_regime": 30, "bollinger_reentry": 30,
                           "spread_quality": 10}
            if rsi_prev < 38.0 and rsi_now > rsi_prev:
                score_parts["rsi_reversal"] = 20
            if price > candle_open:
                score_parts["candle_confirmation"] = 10
        elif sell_reentry:
            direction = "SELL"
            score_parts = {"low_ADX_range_regime": 30, "bollinger_reentry": 30,
                           "spread_quality": 10}
            if rsi_prev > 62.0 and rsi_now < rsi_prev:
                score_parts["rsi_reversal"] = 20
            if price < candle_open:
                score_parts["candle_confirmation"] = 10
        score = sum(score_parts.values())
        selected_name = "volatility_band_reversal_v2"
        diagnostics.update({
            "bollinger_buy_reentry": buy_reentry,
            "bollinger_sell_reentry": sell_reentry,
            "score_parts": score_parts, "score": score,
            "minimum_score": RANGE_SCORE_MIN,
        })
        if direction == "HOLD" or score < RANGE_SCORE_MIN:
            return blocked("range_reversal_not_confirmed", diagnostics=diagnostics)
    else:
        return blocked("market_regime_not_suitable_for_enabled_playbooks", diagnostics=diagnostics)

    if direction not in ("BUY", "SELL") or not selected_name:
        return blocked("no_valid_strategy_candidate", diagnostics=diagnostics)

    diagnostics.update({"selected_strategy": selected_name, "regime": regime,
                        "direction": direction, "score": score})
    strategy_result = {
        "decision": direction, "strategy": selected_name,
        "message": f"{regime} playbook approved with score {score}/100",
        "score": score, "diagnostics": diagnostics,
    }
    votes = (
        _vote("regime", direction, market, snapshot_id, candle_time,
              f"{regime}; H1 ADX={h1_adx:.2f}"),
        _vote("setup", direction, market, snapshot_id, candle_time,
              f"{selected_name}; score={score}/100"),
        _vote("execution", direction, market, snapshot_id, candle_time,
              f"spread={spread:g} points; within limit"),
    )
    consensus = ConsensusResult(True, direction, "regime_selected_playbook_approved",
                                snapshot_id, votes)
    named = NamedStrategyConsensus(True, direction, None,
                                   "selected_playbook_approved",
                                   {selected_name: strategy_result})
    return {
        "approved": True, "direction": direction,
        "reason": "regime_selected_playbook_approved",
        "stage": "approved", "votes": votes, "consensus": consensus,
        "strategy_votes": named.results, "named_consensus": named,
        "active_strategies": (selected_name,), "diagnostics": diagnostics,
    }
