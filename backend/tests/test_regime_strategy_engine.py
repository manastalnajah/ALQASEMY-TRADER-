from types import SimpleNamespace
import math

import pandas as pd

from app.services.regime_strategy_engine import evaluate_regime_strategy
from app.indicators.atr import calculate_atr
from app.indicators.moving_average import calculate_ema


def _trend_bars(n=100, base=1.10, step=0.0002):
    rows = []
    for i in range(n):
        close = base + i * step
        rows.append({
            "open": close - step * 0.2,
            "high": close + step * 0.5,
            "low": close - step * 0.5,
            "close": close,
        })
    return rows


def _range_bars(n=100, base=1.10):
    rows = []
    for i in range(n):
        close = base + 0.00005 * math.sin(i * math.pi / 5)
        rows.append({
            "open": close - 0.000002,
            "high": close + 0.00002,
            "low": close - 0.00002,
            "close": close,
        })
    return rows


def _trend_market():
    h1 = _trend_bars(100, 1.10, 0.0003)
    m15 = _trend_bars(100, 1.10, 0.00015)
    m5 = _trend_bars(100, 1.10, 0.00003)
    frame = pd.DataFrame(m5)
    ema = float(calculate_ema(frame, "close", 20).iloc[-1])
    atr = float(calculate_atr(frame, 14).iloc[-1])
    previous = ema - 0.20 * atr
    m5[-1] = {
        "open": ema - 0.10 * atr,
        "high": ema + 0.30 * atr,
        "low": ema - 1.20 * atr,
        "close": ema + 0.20 * atr,
    }
    m5[-2] = {
        "open": previous - 0.05 * atr,
        "high": previous + 0.10 * atr,
        "low": previous - 0.30 * atr,
        "close": previous,
    }
    return {
        "symbol": "EURUSD", "timeframe": "M5",
        "candles": m5, "candles_m15": m15, "candles_h1": h1,
        "spread_points": 8, "max_spread_points": 350,
    }


def _range_market():
    h1 = _range_bars(100)
    m15 = _range_bars(100)
    m5 = _range_bars(100)
    base = 1.10
    m5[-2] = {
        "open": base - 0.0005, "high": base - 0.0004,
        "low": base - 0.0012, "close": base - 0.001,
    }
    m5[-1] = {
        "open": base - 0.0001, "high": base + 0.0002,
        "low": base - 0.0001, "close": base + 0.0001,
    }
    return {
        "symbol": "GBPUSD", "timeframe": "M5",
        "candles": m5, "candles_m15": m15, "candles_h1": h1,
        "spread_points": 9, "max_spread_points": 350,
    }


def _settings(*names):
    return SimpleNamespace(
        enabled_strategies=names or ("regime_adaptive",),
        allow_golden_setup=True,
        allow_scalping=False,
    )


def _evaluate(market, structure=None, quant=None, settings=None):
    return evaluate_regime_strategy(
        market, structure or {}, quant or {}, "snapshot-1", "2026-01-01T10:00:00Z",
        settings or _settings(),
    )


def test_trending_market_selects_trend_pullback_without_unanimous_legacy_votes():
    result = _evaluate(
        _trend_market(),
        {"H1": {"trend": "TREND_UP"}, "M15": {"trend": "TREND_UP"}},
        {"status": "success", "market_regime": "MEAN_REVERTING", "suggested_signal": "SELL"},
    )
    assert result["approved"] is True
    assert result["direction"] == "BUY"
    assert result["active_strategies"] == ("trend_pullback_v2",)
    assert result["diagnostics"]["regime"] == "TRENDING"
    assert result["diagnostics"]["score"] >= 70


def test_range_market_selects_mean_reversion_playbook_independently():
    result = _evaluate(_range_market())
    assert result["diagnostics"]["regime_adx_h1"] <= 16
    assert result["diagnostics"]["regime"] == "RANGE"
    assert result["approved"] is True
    assert result["direction"] == "BUY"
    assert result["active_strategies"] == ("volatility_band_reversal_v2",)


def test_missing_spread_blocks_even_when_strategy_context_is_valid():
    market = _trend_market()
    market.pop("spread_points")
    result = _evaluate(market)
    assert not result["approved"]
    assert result["reason"] == "spread_missing_or_above_limit"


def test_excessive_spread_blocks_candidate():
    market = _trend_market()
    market["spread_points"] = 351
    result = _evaluate(market)
    assert not result["approved"]
    assert result["reason"] == "spread_missing_or_above_limit"


def test_incomplete_history_fails_closed_with_diagnostic():
    market = _trend_market()
    market["candles_h1"] = market["candles_h1"][:40]
    result = _evaluate(market)
    assert not result["approved"]
    assert result["reason"] == "insufficient_or_invalid_closed_candle_history"
    assert result["diagnostics"]["minimum_bars"] == 60


def test_adaptive_profile_can_trade_range_when_trend_setup_is_not_active():
    result = _evaluate(_range_market(), settings=_settings("regime_adaptive"))
    assert result["approved"]
    assert result["active_strategies"] == ("volatility_band_reversal_v2",)


def test_legacy_golden_only_profile_does_not_silently_activate_range_strategy():
    result = _evaluate(_range_market(), settings=_settings("golden_setup"))
    assert not result["approved"]
    assert result["reason"] == "market_regime_not_suitable_for_enabled_playbooks"


def test_no_configured_playbook_fails_closed():
    settings = SimpleNamespace(enabled_strategies=(), allow_golden_setup=True, allow_scalping=False)
    result = _evaluate(_trend_market(), settings=settings)
    assert not result["approved"]
    assert result["reason"] == "no_enabled_regime_playbook"


def test_mean_reversion_profile_does_not_trade_a_strong_trend():
    result = _evaluate(_trend_market(), settings=_settings("rsi_reversion"))
    assert not result["approved"]
    assert result["reason"] == "market_regime_not_suitable_for_enabled_playbooks"


def test_disabling_golden_does_not_allow_a_trend_entry():
    settings = SimpleNamespace(
        enabled_strategies=("regime_adaptive",),
        allow_golden_setup=False,
        allow_scalping=False,
    )
    result = _evaluate(_trend_market(), settings=settings)
    assert not result["approved"]
    assert result["reason"] == "market_regime_not_suitable_for_enabled_playbooks"


def test_range_playbook_rejects_a_strong_m15_directional_trend():
    market = _range_market()
    market["candles_m15"] = _trend_bars(100, 1.10, 0.00015)
    result = _evaluate(market, settings=_settings("rsi_reversion"))
    assert not result["approved"]
    assert result["reason"] == "market_regime_not_suitable_for_enabled_playbooks"
