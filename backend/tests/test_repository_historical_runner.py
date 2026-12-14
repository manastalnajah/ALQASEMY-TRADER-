import ast
import json
from pathlib import Path

import pytest

from scripts.run_repository_historical_backtest import _load_profile, _utc_datetime


def test_local_runner_requires_symbol_specific_contract_and_cost_values(tmp_path):
    profile = {
        "symbols": {
            "EURUSD": {
                "point": 0.00001,
                "tick_size": 0.00001,
                "tick_value_per_lot": 1.0,
                "volume_min": 0.01,
                "volume_max": 50.0,
                "volume_step": 0.01,
                "spread_price": 0.00012,
                "slippage_price_per_side": 0.00002,
                "commission_per_lot_round_turn": 7.0,
            }
        }
    }
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(profile), encoding="utf-8")
    loaded = _load_profile(path, ("EURUSD",))
    assert loaded["EURUSD"]["tick_value_per_lot"] == 1.0
    assert loaded["EURUSD"]["commission_per_lot_round_turn"] == 7.0


def test_local_runner_derives_spread_when_profile_omits_it(tmp_path):
    profile = {
        "symbols": {
            "EURUSD": {
                "point": 0.00001, "tick_size": 0.00001, "tick_value_per_lot": 1.0,
                "volume_min": 0.01, "volume_max": 500.0, "volume_step": 0.01,
                "slippage_price_per_side": 0.0, "commission_per_lot_round_turn": 0.0,
                "max_volume": 2.0,
            }
        }
    }
    path = tmp_path / "profile.json"
    path.write_text(json.dumps(profile), encoding="utf-8")
    loaded = _load_profile(path, ("EURUSD",))
    assert "spread_price" not in loaded["EURUSD"]
    assert loaded["EURUSD"]["max_volume"] == 2.0


def test_local_runner_rejects_missing_broker_values(tmp_path):
    path = tmp_path / "profile.json"
    path.write_text('{"symbols":{"EURUSD":{"point":0.00001}}}', encoding="utf-8")
    with pytest.raises(SystemExit, match="incomplete"):
        _load_profile(path, ("EURUSD",))


def test_local_runner_rejects_naive_timestamps():
    with pytest.raises(Exception, match="UTC offset"):
        _utc_datetime("2025-01-01T00:00:00")


def test_local_runner_has_no_database_network_or_live_execution_imports():
    script = Path(__file__).parents[1] / "scripts" / "run_repository_historical_backtest.py"
    tree = ast.parse(script.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    forbidden = {"database", "supabase", "httpx", "requests", "MetaTrader5", "trade_service"}
    assert imported.isdisjoint(forbidden)



def test_spread_statistics_ignore_weekly_market_closure_rows():
    import pandas as pd
    from scripts.run_repository_historical_backtest import _spread_window_comparison

    frame = pd.DataFrame({
        "open_time": pd.to_datetime([
            "2025-01-03T21:58:00Z",  # Friday before closure
            "2025-01-03T22:00:00Z",  # Friday 17:00 EST, closed
            "2025-01-04T12:00:00Z",  # Saturday, closed
            "2025-01-05T22:00:00Z",  # Sunday 17:00 EST, open
        ], utc=True),
        "bid_open": [1.0, 1.0, 1.0, 1.0],
        "ask_open": [1.0001, 1.0100, 1.0200, 1.0003],
    })
    before, after = _spread_window_comparison(
        frame, pd.Timestamp("2025-01-03T00:00:00Z"),
        pd.Timestamp("2025-01-06T00:00:00Z"), 0.00001,
    )
    assert before["observations"] == 4
    assert after["observations"] == 2
    assert after["median_price"] == pytest.approx(0.0002)
    assert after["p95_price"] == pytest.approx(0.00029)
    assert after["median_price"] != before["median_price"]
