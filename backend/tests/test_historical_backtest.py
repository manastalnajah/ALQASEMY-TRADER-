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



def test_database_historical_replay_scopes_candles_by_feed_and_contract_by_broker():
    import inspect
    source=inspect.getsource(historical_backtest.run_symbol_historical_report)
    assert source.count("feed_key=:feed_key") >= 2
    assert "load_contract_spec(db, symbol, account_id=account_id)" in source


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

class _FakeNamedStrategyManager:
    def __init__(self, decision):
        self.decision = decision
        self.calls = 0
        self.max_candle_window = 0
        self.last_market_data = None

    def execute(self, name, market_data):
        self.calls += 1
        self.last_market_data = market_data
        self.max_candle_window = max(self.max_candle_window, len(market_data["candles"]))
        return {"decision": self.decision}


def _unanimous_buy_votes(**kwargs):
    return [
        StrategyVote(
            layer=layer, direction="BUY", symbol=kwargs["market"]["symbol"],
            timeframe="M5", snapshot_id=kwargs["snapshot_id"],
            candle_time=kwargs["candle_time"], ready=True, reason="test",
        )
        for layer in REQUIRED_LAYERS
    ]


@pytest.mark.parametrize(
    ("named_decision", "expected_approved"),
    [("BUY", True), ("SELL", False), ("HOLD", False)],
)
def test_historical_replay_uses_complete_shared_live_gate(
    monkeypatch, named_decision, expected_approved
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
    monkeypatch.setattr(
        signal_decision, "evaluate_strategy_layers", _unanimous_buy_votes
    )

    manager = _FakeNamedStrategyManager(named_decision)
    settings = SimpleNamespace(
        enabled_strategies=("golden_setup",),
        allow_golden_setup=True,
        allow_smart_limits=False,
        allow_scalping=False,
    )
    signals = build_consensus_signals(
        m5, m15, h1, "EURUSD",
        spread_price=0.0001, point=0.00001,
        strategy_manager=manager, settings=settings,
    )

    emitted = [signal for signal in signals if signal is not None]
    assert bool(emitted) is expected_approved
    assert manager.calls > 0
    # Golden Setup requires 210 bars; the live M5 window is 250, not 150.
    assert manager.max_candle_window == 250
    assert manager.last_market_data["point"] == pytest.approx(0.00001)
    assert manager.last_market_data["strategy_close"] is not None
    assert manager.last_market_data["close_prev"] is not None
    assert manager.last_market_data["rsi"] is not None
    assert manager.last_market_data["rsi_prev"] is not None
    assert manager.last_market_data["ma_14"] is not None
    assert manager.last_market_data["ma_14_prev"] is not None
    if expected_approved:
        assert all(signal["direction"] == "BUY" for signal in emitted)
        assert all(signal["active_strategies"] == ["golden_setup"] for signal in emitted)
    else:
        assert emitted == []


def test_historical_m5_query_is_feed_scoped_and_contract_metadata_is_selected():
    import inspect
    source=inspect.getsource(historical_backtest.run_symbol_historical_report)
    assert "WHERE feed_key=:feed_key AND symbol_name=:symbol AND timeframe=:timeframe" in source
    assert "tick_value_loss" in source
    assert "load_contract_spec(db, symbol, account_id=account_id)" in source
    assert "broker_key=broker_key, server_key=server_key, feed_key=feed_key" in source
