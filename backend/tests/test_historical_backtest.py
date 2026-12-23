import pytest
import pandas as pd
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services import historical_backtest, signal_decision
from app.services.historical_backtest import (
    validate_closed_bars, build_strategy_signals, resolve_historical_data_source, _as_candles,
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


def test_shared_historical_snapshot_has_complete_feed_identity_and_bid_ask(monkeypatch):
    monkeypatch.setattr(historical_backtest, "apply_closed_candle_strategy_context", lambda market, candles, point: None)
    stamp = datetime(2025, 12, 1, 10, tzinfo=timezone.utc)
    current = {
        "open_time": stamp, "close": 1.1001,
        "bid_open": 1.1000, "ask_open": 1.1002,
        "bid_close": 1.1000, "ask_close": 1.1002,
    }
    market, snapshot, candle_time = historical_backtest.build_historical_market_snapshot(
        "EURUSD", current, [{"close_time": (stamp + timedelta(minutes=5)).isoformat()}],
        [], [], point=0.00001, max_spread_points=350,
        broker_key="dukascopy", server_key="repository",
        feed_key="dukascopy:repository:eurusd", spread_fallback_price=0.0001,
    )
    assert market["broker_key"] == "dukascopy"
    assert market["server_key"] == "repository"
    assert market["feed_key"] == "dukascopy:repository:eurusd"
    assert market["point"] == pytest.approx(0.00001)
    assert market["bid"] == pytest.approx(1.1000)
    assert market["ask"] == pytest.approx(1.1002)
    assert market["spread_points"] == pytest.approx(20)
    assert snapshot == f"dukascopy|repository|dukascopy:repository:eurusd|EURUSD|M5|{stamp.isoformat()}"
    assert candle_time == stamp.isoformat()


def test_as_candles_preserves_open_and_close_timestamps_for_engine_sync():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    frame = validate_closed_bars(_bars(start, 2, 5), "M5")
    candles = _as_candles(frame)
    assert candles[0]["open_time"] == start.isoformat()
    assert candles[0]["close_time"] == (start + timedelta(minutes=5)).isoformat()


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
        build_strategy_signals(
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

def test_historical_replay_passes_feed_identity_and_emits_strategy_specific_geometry(monkeypatch):
    start = datetime(2025, 12, 1, tzinfo=timezone.utc)
    m5 = _bars(start, 250, 5)
    m15 = _bars(start - timedelta(hours=25), 100, 15)
    h1 = _bars(start - timedelta(hours=100), 100, 60)

    class FakeQuantAnalyzer:
        def analyze_single_asset(self, closes):
            return {"status": "success"}

    class FakeStructureEngine:
        def __init__(self, quant):
            pass

        def analyze_structure(self, candles_h1, candles_m15, candles_m5):
            return {"H1": {}, "M15": {}, "M5": {}}

    def fake_decision(market, structure, quant, snapshot, candle_time, **kwargs):
        assert market["broker_key"] == "demo-broker"
        assert market["server_key"] == "demo-server"
        assert market["feed_key"] == "demo-feed"
        assert snapshot.startswith("demo-broker|demo-server|demo-feed|EURUSD|M5|")
        assert market["point"] == pytest.approx(0.00001)
        assert market["candles"][-1]["close_time"]
        assert market["bid"] < market["ask"]
        return {
            "approved": True,
            "direction": "BUY",
            "reason": "test_candidate",
            "active_strategies": ("trend_following",),
            "selected_strategy": "trend_following",
            "strategy_candidates": {
                "trend_following": {
                    "strategy_version": "3.1.0",
                    "direction": "BUY",
                    "confidence": 0.8,
                    "entry_reference": 1.101,
                    "invalidation_reference": 1.100,
                    "target_reference": 1.103,
                    "regime": "TRENDING",
                    "reason": "test",
                    "selection_eligible": True,
                    "selected_for_portfolio": True,
                    "candidate_score": 88.0,
                },
            },
        }

    monkeypatch.setattr(historical_backtest, "QuantAnalyzer", FakeQuantAnalyzer)
    monkeypatch.setattr(historical_backtest, "MarketStructureEngine", FakeStructureEngine)
    monkeypatch.setattr(historical_backtest, "evaluate_signal_decision", fake_decision)

    decision_trace = []
    matrix = build_strategy_signals(
        m5, m15, h1, "EURUSD",
        spread_price=0.0001, point=0.00001,
        feed_key="demo-feed", broker_key="demo-broker",
        server_key="demo-server", return_strategy_signals=True,
        decision_trace=decision_trace,
    )
    assert len(decision_trace) == len(m5)
    evaluated = [row for row in decision_trace if row["decision_status"] == "evaluated"]
    assert evaluated
    assert evaluated[0]["reason"] == "test_candidate"
    assert evaluated[0]["selected_strategy"] == "trend_following"
    assert set(evaluated[0]["strategy_candidates"]) == {"trend_following"}
    assert set(matrix) == {"trend_following", "open_intraday"}
    trend_emitted = [item for item in matrix["trend_following"] if item is not None]
    assert trend_emitted
    assert all(item["strategy_version"] == "3.1.0" for item in trend_emitted)
    assert all(item["stop_distance"] == pytest.approx(0.001) for item in trend_emitted)
    assert all(item["target_distance"] == pytest.approx(0.002) for item in trend_emitted)
    assert all(item["selected_for_portfolio"] is True for item in trend_emitted)
    assert all(item["selection_eligible"] is True for item in trend_emitted)


def test_historical_m5_query_is_feed_scoped_and_contract_metadata_is_selected():
    import inspect
    source=inspect.getsource(historical_backtest.run_symbol_historical_report)
    assert "WHERE feed_key=:feed_key AND symbol_name=:symbol AND timeframe=:timeframe" in source
    assert "tick_value_loss" in source
    assert "load_contract_spec(db, symbol, account_id=account_id)" in source
    assert "broker_key=broker_key, server_key=server_key, feed_key=feed_key" in source



def test_shared_market_open_sql_is_used_for_all_database_read_windows():
    import inspect
    source = inspect.getsource(historical_backtest.run_symbol_historical_report)
    assert source.count("{MARKET_OPEN_SQL}") == 3
    assert "ORDER BY open_time DESC LIMIT 300" in source


def test_historical_report_query_filters_stored_closure_rows_before_warmup_limit():
    from app.services.market_sessions import MARKET_OPEN_SQL
    import inspect
    source = inspect.getsource(historical_backtest.run_symbol_historical_report)
    warmup_where = source.index("AND {MARKET_OPEN_SQL}", source.index("WITH warmup"))
    warmup_limit = source.index("LIMIT 300", source.index("WITH warmup"))
    assert warmup_where < warmup_limit
    assert "AND {MARKET_OPEN_SQL}" in source
    assert "America/New_York" in MARKET_OPEN_SQL


def test_historical_snapshot_uses_close_spread_not_open_spread():
    import pandas as pd
    from app.services.historical_backtest import build_historical_market_snapshot

    current = pd.Series({
        "open_time": pd.Timestamp("2025-01-02T10:00:00Z"),
        "close": 1.1000,
        "bid_open": 1.0990, "ask_open": 1.1010,
        "bid_close": 1.0999, "ask_close": 1.1001,
    })
    market, _, _ = build_historical_market_snapshot(
        "EURUSD", current, [], [], [], point=0.00001,
        max_spread_points=35, broker_key="broker", server_key="server",
        feed_key="feed", spread_fallback_price=0.0003,
        digits=5, max_spread_pips=3.5,
    )
    assert market["spread_points"] == pytest.approx(20.0)
    assert market["spread_pips"] == pytest.approx(2.0)


def test_open_intraday_candidate_is_retained_in_strategy_signal_matrix(monkeypatch):
    start = datetime(2025, 12, 1, tzinfo=timezone.utc)
    m5 = _bars(start, 250, 5)
    m15 = _bars(start - timedelta(hours=25), 100, 15)
    h1 = _bars(start - timedelta(hours=100), 100, 60)

    class FakeQuantAnalyzer:
        def analyze_single_asset(self, closes):
            return {"status": "success"}

    class FakeStructureEngine:
        def __init__(self, quant):
            pass
        def analyze_structure(self, *args):
            return {}

    def fake_decision(*args, **kwargs):
        return {
            "approved": True, "direction": "BUY",
            "reason": "open_intraday_candidate_selected",
            "selected_strategy": "open_intraday",
            "strategy_candidates": {
                "open_intraday": {
                    "strategy_version": "1.0.0", "direction": "BUY",
                    "entry_reference": 1.101, "invalidation_reference": 1.100,
                    "target_reference": 1.103, "confidence": 1.0,
                    "candidate_score": 100.0, "selection_eligible": True,
                    "selected_for_portfolio": True, "reason": "closed_m5_direction",
                    "evidence": {"market_engine_id": "eurusd_buy_open_intraday"},
                }
            },
        }

    monkeypatch.setattr(historical_backtest, "QuantAnalyzer", FakeQuantAnalyzer)
    monkeypatch.setattr(historical_backtest, "MarketStructureEngine", FakeStructureEngine)
    monkeypatch.setattr(historical_backtest, "evaluate_signal_decision", fake_decision)
    matrix = build_strategy_signals(
        m5, m15, h1, "EURUSD", spread_price=0.0001, point=0.00001,
        feed_key="demo-feed", broker_key="demo-broker", server_key="demo-server",
        return_strategy_signals=True,
    )
    emitted = [item for item in matrix["open_intraday"] if item is not None]
    assert emitted
    assert all(item["strategy_id"] == "open_intraday" for item in emitted)
    assert all(item["strategy_version"] == "1.0.0" for item in emitted)
