"""Five independent, fail-closed analytical layers for trade consensus."""
from __future__ import annotations

import math
from typing import Any

from app.indicators.adx import calculate_adx
from app.indicators.atr import calculate_atr
from app.indicators.moving_average import calculate_ema
from app.indicators.rsi import calculate_rsi
import pandas as pd

from app.services.consensus_engine import StrategyVote, REQUIRED_LAYERS


def _frame(candles: list[dict]) -> pd.DataFrame | None:
    if not isinstance(candles, list) or len(candles) < 60:
        return None
    try:
        df = pd.DataFrame(candles)
        for col in ("open", "high", "low", "close"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna(subset=["open", "high", "low", "close"])
        if len(df) < 60 or not all(math.isfinite(float(x)) for x in df["close"].tail(60)):
            return None
        return df.reset_index(drop=True)
    except (TypeError, ValueError, KeyError):
        return None


def _direction_from_structure(item: dict) -> str:
    trend = str(item.get("trend", "")).upper()
    if trend in ("TREND_UP", "TRANSITION_UP"):
        return "BUY"
    if trend in ("TREND_DOWN", "TRANSITION_DOWN"):
        return "SELL"
    return "HOLD"


def _make_vote(layer: str, direction: str, market: dict, snapshot_id: str,
               candle_time: str, ready: bool, reason: str, **extra: Any) -> StrategyVote:
    return StrategyVote(
        layer=layer, direction=direction, symbol=str(market.get("symbol", "")).upper(),
        timeframe=str(market.get("timeframe", "M5")).upper(),
        snapshot_id=snapshot_id, candle_time=candle_time, ready=ready,
        reason=reason, **extra,
    )


def evaluate_strategy_layers(market: dict, structure: dict, quant: dict,
                             snapshot_id: str, candle_time: str) -> list[StrategyVote]:
    """Run regime, structure, momentum, entry and quant independently.

    Regime, structure and entry are mandatory core votes. Momentum and quant
    are secondary confirmations: they may abstain, but ready opposing votes
    still veto in consensus_engine. All inputs are closed-candle snapshots.
    """
    h1 = _frame(market.get("candles_h1", []))
    m15 = _frame(market.get("candles_m15", []))
    m5 = _frame(market.get("candles", []))
    symbol = str(market.get("symbol", "")).upper()
    timeframe = str(market.get("timeframe", "M5")).upper()
    votes: list[StrategyVote] = []

    # 1) Regime: higher-timeframe EMA structure + ADX strength.
    if h1 is None:
        votes.append(_make_vote("regime", "HOLD", market, snapshot_id, candle_time, False, "insufficient_H1_history"))
    else:
        h1["ema20"] = calculate_ema(h1, "close", 20)
        h1["ema50"] = calculate_ema(h1, "close", 50)
        adx = calculate_adx(h1, 14)
        fast, slow = float(h1["ema20"].iloc[-1]), float(h1["ema50"].iloc[-1])
        strength = float(adx["ADX"].iloc[-1])
        direction = "BUY" if fast > slow else "SELL" if fast < slow else "HOLD"
        ready = math.isfinite(strength) and strength >= 18.0 and direction != "HOLD"
        votes.append(_make_vote("regime", direction if ready else "HOLD", market, snapshot_id,
                                candle_time, True, f"H1 EMA20/50; ADX={strength:.2f}; min=18"))

    # 2) Structure: require H1 and M15 alignment, plus non-opposing M5 structure.
    if not isinstance(structure, dict) or not all(k in structure for k in ("H1", "M15", "M5")):
        votes.append(_make_vote("structure", "HOLD", market, snapshot_id, candle_time, False, "structure_unavailable"))
    else:
        h1_dir = _direction_from_structure(structure["H1"])
        m15_dir = _direction_from_structure(structure["M15"])
        m5_dir = _direction_from_structure(structure["M5"])
        direction = h1_dir if h1_dir == m15_dir and h1_dir != "HOLD" and m5_dir in (h1_dir, "HOLD") else "HOLD"
        votes.append(_make_vote("structure", direction, market, snapshot_id, candle_time, True,
                                f"H1={h1_dir},M15={m15_dir},M5={m5_dir}"))

    # 3) Momentum: RSI zone, candle impulse and short-term price change.
    if m5 is None:
        votes.append(_make_vote("momentum", "HOLD", market, snapshot_id, candle_time, False, "insufficient_M5_history"))
    else:
        rsi_series = calculate_rsi(m5, "close", 14)
        rsi_now = float(rsi_series.iloc[-1])
        close_now, close_prev = float(m5["close"].iloc[-1]), float(m5["close"].iloc[-2])
        open_now = float(m5["open"].iloc[-1])
        direction = "BUY" if 52.0 <= rsi_now <= 68.0 and close_now > close_prev and close_now > open_now else (
            "SELL" if 32.0 <= rsi_now <= 48.0 and close_now < close_prev and close_now < open_now else "HOLD")
        ready = math.isfinite(rsi_now)
        votes.append(_make_vote("momentum", direction, market, snapshot_id, candle_time, ready,
                                f"RSI14={rsi_now:.2f}; closed-candle impulse"))

    # 4) Entry: validate a controlled pullback, candle confirmation and spread.
    if m5 is None:
        votes.append(_make_vote("entry", "HOLD", market, snapshot_id, candle_time, False, "insufficient_entry_history"))
    else:
        atr_series = calculate_atr(m5, 14)
        ema20 = calculate_ema(m5, "close", 20)
        atr = float(atr_series.iloc[-1])
        price = float(m5["close"].iloc[-1])
        ema = float(ema20.iloc[-1])
        spread_raw = market.get("spread_points")
        spread = float(spread_raw) if spread_raw is not None else math.inf
        max_spread = float(market.get("max_spread_points") or 350.0)
        distance_ok = math.isfinite(atr) and atr > 0 and abs(price - ema) <= atr * 0.8
        # Missing live spread is not interpreted as zero: it vetoes entry.
        spread_ok = math.isfinite(spread) and spread >= 0 and spread <= max_spread
        candle_up = price > float(m5["open"].iloc[-1])
        candle_down = price < float(m5["open"].iloc[-1])
        direction = "BUY" if distance_ok and spread_ok and candle_up else (
            "SELL" if distance_ok and spread_ok and candle_down else "HOLD")
        votes.append(_make_vote("entry", direction, market, snapshot_id, candle_time, True,
                                f"EMA20 pullback; ATR={atr:.8g}; spread_points={spread:g}; spread_present={spread_raw is not None}"))

    # 5) Quant: only trust a complete quant report; direction from its independent model.
    if not isinstance(quant, dict) or quant.get("status") != "success":
        votes.append(_make_vote("quant", "HOLD", market, snapshot_id, candle_time, False, "quant_report_unavailable"))
    else:
        regime = str(quant.get("market_regime", "")).upper()
        suggested = str(quant.get("suggested_signal", "NEUTRAL")).upper()
        hurst = float(quant.get("hurst_exponent", 0.5))
        zscore = float(quant.get("z_score", 0.0))
        if regime == "MEAN_REVERTING" and suggested in ("BUY", "SELL"):
            direction = suggested
        elif regime == "TRENDING" and h1 is not None:
            closes = [float(x) for x in h1["close"].tail(30)]
            slope = closes[-1] - closes[0]
            direction = "BUY" if slope > 0 else "SELL" if slope < 0 else "HOLD"
        else:
            direction = "HOLD"
        votes.append(_make_vote("quant", direction, market, snapshot_id, candle_time, True,
                                f"regime={regime}; Hurst={hurst:.3f}; Z={zscore:.3f}"))

    # Defensive contract: implementation changes cannot silently omit a layer.
    if tuple(v.layer for v in votes) != REQUIRED_LAYERS:
        raise RuntimeError("strategy layer registry does not match consensus contract")
    return votes
