from datetime import datetime, timedelta, timezone
import ast
from pathlib import Path
import pytest
from app.services.shadow_outcome_engine import (
    PRIMARY_HORIZON_BARS, SENSITIVITY_HORIZONS, ShadowCostProfile,
    evaluate_shadow_outcome,
)

COSTS = ShadowCostProfile("test", "v1", 0.01, 1.0, 2.0, 0.01)
START = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)


def bar(i, *, bid=(100, 101, 99, 100), ask=(100.2, 101.2, 99.2, 100.2)):
    stamp = START + timedelta(minutes=5 * i)
    return {
        "time": stamp.isoformat(), "open": 100, "high": 101, "low": 99, "close": 100,
        **{f"bid_{k}": v for k, v in zip(("open", "high", "low", "close"), bid)},
        **{f"ask_{k}": v for k, v in zip(("open", "high", "low", "close"), ask)},
    }


def candidate(**overrides):
    value = {
        "feed_key": "dukascopy:repository:eurusd", "symbol": "EURUSD",
        "timeframe": "M5", "strategy_id": "trend_following", "strategy_version": "v1",
        "candidate_payload_version": "v1",
        "signal_time": START.isoformat(), "direction": "BUY",
        "entry_reference": 100.1, "stop_price": 98.0, "target_price": 104.0,
        "selection_eligible": False, "selected_for_portfolio": False,
        "executed_by_portfolio": False, "portfolio_not_executed_reason": "not_selected",
    }
    value.update(overrides)
    return value


def test_primary_horizon_and_sensitivity_are_fixed():
    assert PRIMARY_HORIZON_BARS == 288
    assert SENSITIVITY_HORIZONS == (144, 576)


def test_buy_uses_ask_entry_bid_exit_and_charges_costs_once():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(1), bar(2, bid=(100.2, 104.2, 100.1, 104.0))], COSTS)
    assert result["status"] == "TAKE_PROFIT"
    assert result["entry_price"] == pytest.approx(100.21)
    assert result["exit_price"] == pytest.approx(103.99)
    assert result["commission_per_lot"] == 2.0
    assert result["gross_pnl_per_lot"] == pytest.approx(378.0)
    assert result["net_pnl_per_lot"] == pytest.approx(376.0)
    assert result["label_available_at"] == result["exit_time"]


def test_sell_uses_bid_entry_and_ask_exit():
    sell = candidate(direction="SELL", entry_reference=100.1, stop_price=102.0, target_price=96.0)
    result = evaluate_shadow_outcome(sell, [bar(0), bar(1), bar(2, ask=(99.8, 100.0, 95.8, 96.0))], COSTS)
    assert result["status"] == "TAKE_PROFIT"
    assert result["entry_price"] == pytest.approx(99.99)
    assert result["exit_price"] == pytest.approx(96.01)


def test_both_barriers_same_bar_stop_first_and_mark_ambiguity():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(1, bid=(100.2, 105.0, 97.0, 100.0))], COSTS)
    assert result["status"] == "STOP_LOSS"
    assert result["exit_price"] == pytest.approx(97.99)
    assert result["intrabar_ambiguous"] is True


def test_stop_gap_fills_at_worse_open():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(1), bar(2, bid=(95.0, 96.0, 94.0, 95.5))], COSTS)
    assert result["status"] == "STOP_LOSS"
    assert result["exit_price"] == pytest.approx(94.99)


def test_delayed_entry_after_closure_or_missing_m5_is_not_simulated():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(2)], COSTS)
    assert result["status"] == "ENTRY_DELAYED_BY_CLOSURE"
    assert result["exit_time"] is None
    assert result["label_available_at"] is None


def test_entry_gap_through_original_target_invalidates_candidate():
    gap = bar(1, ask=(105.0, 106.0, 104.0, 105.5))
    result = evaluate_shadow_outcome(candidate(), [bar(0), gap], COSTS)
    assert result["status"] == "ENTRY_GAP_INVALIDATED"
    assert result["label_available_at"] is None


def test_end_of_data_is_censored_not_a_training_label():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(1), bar(2)], COSTS, horizon_bars=3)
    assert result["status"] == "CENSORED_END_OF_DATA"
    assert result["label_available_at"] is None


def test_time_barrier_closes_at_executable_bid_close():
    result = evaluate_shadow_outcome(candidate(), [bar(i) for i in range(4)], COSTS, horizon_bars=3)
    assert result["status"] == "TIME"
    assert result["bars_held"] == 3
    assert result["exit_price"] == pytest.approx(99.99)
    assert result["label_available_at"] == result["exit_time"]


def test_ineligible_and_unselected_candidate_still_gets_shadow_outcome():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(1), bar(2, bid=(100.2, 104.2, 100.1, 104.0))], COSTS)
    assert result["selection_eligible"] is False
    assert result["selected_for_portfolio"] is False
    assert result["executed_by_portfolio"] is False
    assert result["portfolio_not_executed_reason"] == "not_selected"
    assert result["status"] == "TAKE_PROFIT"


def test_label_is_not_available_before_exit():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(1), bar(2, bid=(100.2, 104.2, 100.1, 104.0))], COSTS)
    assert result["label_available_at"] == result["exit_time"]
    assert result["label_available_at"] > result["signal_time"]


def test_engine_has_no_import_dependency_on_portfolio_backtester():
    path = Path(__file__).parents[1] / "app/services/shadow_outcome_engine.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden = {"app.services.backtesting", "backtesting"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name not in forbidden for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert module not in forbidden and not module.endswith(".backtesting")



def test_signal_time_is_signal_bar_open_and_entry_is_next_m5_open():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(1), bar(2, bid=(100.2, 104.2, 100.1, 104.0))], COSTS)
    assert result["status"] == "TAKE_PROFIT"
    assert result["entry_time"] == (START + timedelta(minutes=5)).isoformat()


def test_signal_time_mismatch_returns_invalid_not_exception():
    result = evaluate_shadow_outcome(candidate(signal_time=(START + timedelta(minutes=10)).isoformat()), [bar(0), bar(1)], COSTS)
    assert result["status"] == "INVALID"
    assert result["invalid_reason"].startswith("candidate_invalid_")


def test_invalid_buy_geometry_returns_invalid():
    result = evaluate_shadow_outcome(candidate(stop_price=105.0), [bar(0), bar(1)], COSTS)
    assert result["status"] == "INVALID"
    assert "geometry" in result["invalid_reason"]


def test_net_r_uses_currency_risk_per_lot_manual_calculation():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(1), bar(2, bid=(100.2, 104.2, 100.1, 104.0))], COSTS)
    expected_risk = abs(result["entry_price"] - 98.0) / COSTS.tick_size * COSTS.tick_value_per_lot
    assert result["risk_currency_per_lot"] == pytest.approx(expected_risk)
    assert result["net_r"] == pytest.approx(result["net_pnl_per_lot"] / expected_risk)


def test_target_price_and_intrabar_flag_exist_on_completed_outcome():
    result = evaluate_shadow_outcome(candidate(), [bar(0), bar(1), bar(2, bid=(100.2, 104.2, 100.1, 104.0))], COSTS)
    assert result["target_price"] == 104.0
    assert result["intrabar_ambiguous"] is False


def test_mid_trade_weekend_gap_through_stop_fills_at_worse_open():
    bars = [bar(0), bar(1), bar(2), bar(10, bid=(95.0, 96.0, 94.0, 95.5))]
    result = evaluate_shadow_outcome(candidate(), bars, COSTS)
    assert result["status"] == "STOP_LOSS"
    assert result["exit_price"] == pytest.approx(94.99)


def test_mid_trade_gap_through_target_fills_at_target_without_improvement():
    bars = [bar(0), bar(1), bar(2), bar(10, bid=(106.0, 107.0, 105.0, 106.5))]
    result = evaluate_shadow_outcome(candidate(), bars, COSTS)
    assert result["status"] == "TAKE_PROFIT"
    assert result["exit_price"] == pytest.approx(103.99)


def test_mid_trade_gap_not_crossing_barrier_continues_monitoring():
    bars = [bar(0), bar(1), bar(2), bar(10, bid=(101.0, 102.0, 100.5, 101.5)),
            bar(11, bid=(100.2, 104.2, 100.1, 104.0))]
    result = evaluate_shadow_outcome(candidate(), bars, COSTS)
    assert result["status"] == "TAKE_PROFIT"
    assert result["exit_time"] == bar(11)["time"]


def test_sell_stop_loss_is_supported():
    sell = candidate(direction="SELL", entry_reference=100.1, stop_price=102.0, target_price=96.0)
    result = evaluate_shadow_outcome(sell, [bar(0), bar(1), bar(2, ask=(102.5, 103.0, 101.0, 102.7))], COSTS)
    assert result["status"] == "STOP_LOSS"
    assert result["exit_price"] == pytest.approx(102.51)


def test_sell_same_bar_stop_and_target_is_ambiguous_stop_first():
    sell = candidate(direction="SELL", entry_reference=100.1, stop_price=102.0, target_price=96.0)
    result = evaluate_shadow_outcome(sell, [bar(0), bar(1, ask=(100.2, 103.0, 95.0, 100.0))], COSTS)
    assert result["status"] == "STOP_LOSS"
    assert result["intrabar_ambiguous"] is True


def test_invalid_candidate_identity_still_returns_invalid_record():
    result = evaluate_shadow_outcome({"direction": "BUY", "signal_time": "bad"}, [], COSTS)
    assert result["status"] == "INVALID"
    # Partial identity: an id is derived from the identity fields that are present.
    assert isinstance(result["candidate_id"], str) and result["candidate_id"]


def test_candidate_without_any_identity_fields_has_no_candidate_id():
    result = evaluate_shadow_outcome({}, [], COSTS)
    assert result["status"] == "INVALID"
    assert result["candidate_id"] is None


def test_completed_time_barrier_has_consistent_fields():
    result = evaluate_shadow_outcome(candidate(), [bar(i) for i in range(4)], COSTS, horizon_bars=3)
    assert "intrabar_ambiguous" in result
    assert "target_price" in result
