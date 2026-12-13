from datetime import datetime, timedelta, timezone

from app.services.backtesting import BacktestConfig, run_backtest
from app.services.candidate_calibration import fit_candidate_calibration
from scripts.run_repository_historical_backtest import (
    _signal_eligibility_counts,
    _trade_eligibility_counts,
)


def _bars():
    start = datetime(2025, 1, 6, 9, 0, tzinfo=timezone.utc)
    rows = []
    values = [
        (1.1000, 1.1002, 1.0998, 1.1001),
        (1.1001, 1.1010, 1.0980, 1.1000),
        (1.1000, 1.1002, 1.0998, 1.1001),
    ]
    for index, (open_, high, low, close) in enumerate(values):
        stamp = start + timedelta(minutes=5 * index)
        rows.append({
            "time": stamp.isoformat(),
            "open": open_, "high": high, "low": low, "close": close,
        })
    return rows


def _config():
    return BacktestConfig(
        initial_balance=10000.0,
        risk_pct=1.0,
        tick_size=0.00001,
        tick_value=1.0,
        volume_min=0.01,
        volume_max=10.0,
        volume_step=0.01,
        max_volume=10.0,
        spread=0.0,
        slippage=0.0,
        commission_per_lot_round_turn=0.0,
        daily_loss_limit_pct=100.0,
        max_drawdown_pct=100.0,
    )


def test_calibration_training_includes_completed_trade_from_ineligible_signal():
    bars = _bars()
    ineligible_signal = {
        "signal_time": bars[0]["time"],
        "direction": "BUY",
        "stop_distance": 0.001,
        "target_distance": 0.002,
        "stop_price": 1.099,
        "target_price": 1.102,
        "strategy_id": "trend_following",
        "strategy_version": "3.1.0",
        "candidate_score": 60.0,
        "selection_eligible": False,
        "selected_for_portfolio": False,
    }
    all_signals = [ineligible_signal, None, None]

    all_result = run_backtest(bars, all_signals, _config())
    assert len(all_result.trades) == 1
    assert all_result.trades[0]["candidate_score"] == 60.0

    eligibility = _trade_eligibility_counts(all_result.trades, all_signals)
    assert eligibility["completed_training_trades"] == 1
    assert eligibility["selection_eligible_false"] == 1
    assert eligibility["selection_eligible_false_pct"] == 100.0

    all_calibration = fit_candidate_calibration(all_result.trades, min_samples=1)
    assert all_calibration["training_trade_count"] == 1

    eligible_only_signals = [
        signal if signal is not None and signal.get("selection_eligible") is True else None
        for signal in all_signals
    ]
    eligible_only_result = run_backtest(bars, eligible_only_signals, _config())
    eligible_only_calibration = fit_candidate_calibration(
        eligible_only_result.trades, min_samples=1
    )
    assert len(eligible_only_result.trades) == 0
    assert eligible_only_calibration["training_trade_count"] == 0


def test_signal_eligibility_diagnostic_counts_false_candidates_and_percentage():
    counts = _signal_eligibility_counts([
        {"selection_eligible": True, "selected_for_portfolio": True},
        {"selection_eligible": False, "selected_for_portfolio": False},
        {"selection_eligible": False, "selected_for_portfolio": False},
        None,
    ])
    assert counts["emitted_candidate_signals"] == 3
    assert counts["selection_eligible_true"] == 1
    assert counts["selection_eligible_false"] == 2
    assert counts["selection_eligible_false_pct"] == (2 / 3 * 100.0)
