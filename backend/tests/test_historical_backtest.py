import pytest
import pandas as pd
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services import historical_backtest, signal_decision
from app.services.consensus_engine import REQUIRED_LAYERS, StrategyVote
from app.services.historical_backtest import (
    validate_closed_bars, build_consensus_signals, resolve_historical_data_source, _as_candles,
)


def _bars(start, count, minutes, base=1.1):
    from datetime import timedelta
    rows = []
    for i in range(count):
        p = base + i * 0.00001
        rows.append({
            "open_time": start + timedelta(minutes=minutes * i),
            "open": p, "high": p + 0.0002, "low": p - 0.0002,
            "close": p + 0.00005, "volume": 100,
        })
    return rows


def test_validate_closed_bars_sorts_and_normalizes_utc():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 3, 5)
    frame = validate_closed_bars(rows[::-1], "M5")
    assert len(frame) == 3
    assert frame.iloc[0]["open_time"].tzinfo is not None
    assert frame.iloc[0]["close_time"] > frame.iloc[0]["open_time"]


def test_validate_closed_bars_preserves_complete_bid_ask_ohlc():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 2, 5)
    for row in rows:
        for part in ("open", "high", "low", "close"):
            row[f"bid_{part}"] = row[part]
            row[f"ask_{part}"] = row[part] + 0.0001
    frame = validate_closed_bars(rows, "M5")
    candles = _as_candles(frame)
    assert candles[0]["bid_open"] == rows[0]["open"]
    assert candles[0]["ask_open"] == pytest.approx(rows[0]["open"] + 0.0001)


def test_validate_closed_bars_rejects_partial_bid_ask_coverage():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 2, 5)
    for part in ("open", "high", "low", "close"):
        rows[0][f"bid_{part}"] = rows[0][part]
        rows[0][f"ask_{part}"] = rows[0][part] + 0.0001
    with pytest.raises(ValueError, match="coverage is incomplete"):
        validate_closed_bars(rows, "M5")


def test_validate_closed_bars_rejects_duplicate_timestamps():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 2, 5)
    rows[1]["open_time"] = rows[0]["open_time"]
    with pytest.raises(ValueError, match="duplicate"):
        validate_closed_bars(rows, "M5")


def test_validate_closed_bars_rejects_invalid_ohlc():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = _bars(start, 2, 5)
    rows[0]["high"] = rows[0]["low"] - 1
    with pytest.raises(ValueError, match="inconsistent"):
        validate_closed_bars(rows, "M5")


def test_replay_requires_symbol_point_specification():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="point"):
        build_consensus_signals(
            _bars(start, 60, 5), _bars(start, 60, 15),
            _bars(start, 60, 60), "EURUSD", 0.0001, point=0.0,
        )



def test_historical_replay_requires_one_matching_source_across_timeframes():
    rows = {
        "M5": [{"data_source": "DUKASCOPY"}],
        "M15": [{"data_source": "DUKASCOPY"}],
        "H1": [{"data_source": "DUKASCOPY"}],
    }
    assert resolve_historical_data_source(rows) == "DUKASCOPY"


def test_historical_replay_rejects_mixed_sources_within_timeframe():
    rows = {
        "M5": [{"data_source": "MT5"}, {"data_source": "DUKASCOPY"}],
        "M15": [{"data_source": "MT5"}],
        "H1": [{"data_source": "MT5"}],
    }
    with pytest.raises(ValueError, match="mix data sources"):
        resolve_historical_data_source(rows)


def test_historical_replay_rejects_source_mismatch_across_timeframes():
    rows = {
        "M5": [{"data_source": "MT5"}],
        "M15": [{"data_source": "MT5"}],
        "H1": [{"data_source": "DUKASCOPY"}],
    }
    with pytest.raises(ValueError, match="same data source"):
        resolve_historical_data_source(rows)


def test_historical_replay_treats_unlabelled_legacy_rows_consistently():
    rows = {
        "M5": [{"data_source": None}],
        "M15": [{"data_source": None}],
        "H1": [{"data_source": None}],
    }
    assert resolve_historical_data_source(rows) == "LEGACY"

@pytest.mark.parametrize(
    ("gate_approved", "expected_approved"),
    [(True, True), (False, False)],
)
def test_historical_replay_uses_shared_regime_gate(
    monkeypatch, gate_approved, expected_approved
):
    start = datetime(2025, 12, 1, tzinfo=timezone.utc)
    m5 = _bars(start, 250, 5)
    m15 = _bars(start - timedelta(days=2), 100, 15)
    h1 = _bars(start - timedelta(days=10), 100, 60)

    class FakeQuantAnalyzer:
        def analyze_single_asset(self, closes):
            return {"status": "success"}

    class FakeStructureEngine:
        def __init__(self, quant):
            pass

        def analyze_structure(self, candles_h1, candles_m15, candles_m5):
            return {"H1": {}, "M15": {}, "M5": {}}

    monkeypatch.setattr(historical_backtest, "QuantAnalyzer", FakeQuantAnalyzer)
    monkeypatch.setattr(historical_backtest, "MarketStructureEngine", FakeStructureEngine)
    monkeypatch.setattr(
        historical_backtest, "calculate_atr",
        lambda frame, period: pd.Series([0.001] * len(frame)),
    )

    seen = []

    def fake_shared_gate(market_data, structure, quant_report, snapshot_id,
                         candle_time, *, strategy_manager, settings):
        seen.append(market_data)
        return {
            "approved": gate_approved,
            "direction": "BUY" if gate_approved else "HOLD",
            "reason": "test_regime_gate",
            "active_strategies": ("trend_pullback_v2",) if gate_approved else (),
        }

    monkeypatch.setattr(historical_backtest, "evaluate_signal_decision", fake_shared_gate)
    manager = object()
    settings = SimpleNamespace(
        enabled_strategies=("regime_adaptive",),
        allow_golden_setup=True,
        allow_smart_limits=False,
        allow_scalping=False,
        max_spread_points=350.0,
        atr_sl_multiplier=1.5,
        reward_risk=2.0,
    )
    signals = build_consensus_signals(
        m5, m15, h1, "EURUSD",
        spread_price=0.0001, point=0.00001,
        strategy_manager=manager, settings=settings,
    )

    emitted = [signal for signal in signals if signal is not None]
    assert bool(emitted) is expected_approved
    assert seen
    # The shared gate receives the same maximum closed-candle windows as live.
    assert max(len(market["candles"]) for market in seen) == 250
    last_market = seen[-1]
    assert last_market["point"] == pytest.approx(0.00001)
    assert last_market["strategy_close"] is not None
    assert last_market["close_prev"] is not None
    assert last_market["rsi"] is not None
    assert last_market["rsi_prev"] is not None
    assert last_market["ma_14"] is not None
    assert last_market["ma_14_prev"] is not None
    assert last_market["atr"] is not None
    assert last_market["spread_points"] == pytest.approx(10.0)
    if expected_approved:
        assert all(signal["direction"] == "BUY" for signal in emitted)
        assert all(signal["active_strategies"] == ["trend_pullback_v2"] for signal in emitted)
    else:
        assert emitted == []
