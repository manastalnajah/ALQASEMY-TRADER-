from app.services.portfolio_research import build_portfolio_research_report


def _report(symbol, values, direction="BUY"):
    curve = [
        {"time": f"2025-01-0{index + 1}T00:00:00+00:00", "equity": value}
        for index, value in enumerate(values)
    ]
    trades = [{
        "entry_time": "2025-01-01T01:00:00+00:00",
        "exit_time": "2025-01-02T01:00:00+00:00",
        "direction": direction,
        "net_pnl": values[-1] - values[0],
    }]
    metrics = {"trade_count": 1, "net_profit": values[-1] - values[0]}
    return {
        "symbol": symbol,
        "strategy_reports": {
            "trend_following": {
                "strategy_version": "2.0.0",
                "full_period": {"metrics": metrics, "trades": trades, "equity_curve": curve},
            }
        },
        "full_period": {"metrics": metrics, "trades": trades, "equity_curve": curve},
    }


def test_portfolio_report_computes_cross_symbol_correlation_and_exposure_overlap():
    reports = {
        "EURUSD": _report("EURUSD", [10000, 10100, 10200]),
        "GBPUSD": _report("GBPUSD", [10000, 10100, 10200]),
    }
    report = build_portfolio_research_report(reports, initial_balance=10000)
    assert report["symbols"] == ["EURUSD", "GBPUSD"]
    assert report["portfolio_metrics"]["trade_count"] == 2
    assert report["daily_return_correlation"]["EURUSD"]["GBPUSD"] > 0.99
    assert report["exposure_overlap"]["max_concurrent_positions"] == 2
    assert "trend_following" in report["strategy_portfolios"]


def test_portfolio_report_does_not_invent_correlation_for_insufficient_observations():
    report = build_portfolio_research_report(
        {"EURUSD": _report("EURUSD", [10000, 10100])},
        initial_balance=10000,
    )
    assert report["daily_return_correlation"]["EURUSD"]["EURUSD"] == 0.0
    assert report["portfolio_metrics"]["observed_days"] == 2
