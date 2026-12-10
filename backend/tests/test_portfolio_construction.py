from app.services.portfolio_construction import construct_account_portfolio


def _candidate(symbol, score, direction="BUY"):
    return {
        "direction": direction,
        "candidate_score": score,
        "confidence": 0.8,
        "entry_reference": 1.1000,
        "risk_stop_reference": 1.0990 if direction == "BUY" else 1.1010,
        "market_data": {
            "symbol": symbol,
            "equity": 10000.0,
            "tick_size": 0.0001,
            "tick_value": 1.0,
            "volume_min": 0.01,
            "volume_max": 100.0,
            "volume_step": 0.01,
            "max_symbol_exposure_lots": 100.0,
            "commission_per_lot": 0.0,
            "commission_known": True,
        },
    }


def test_portfolio_allocator_selects_highest_quality_when_capacity_is_one():
    result = construct_account_portfolio(
        [_candidate("EURUSD", 72.0), _candidate("GBPUSD", 88.0)],
        risk_per_trade_pct=0.5,
        max_portfolio_risk_pct=1.5,
        max_currency_exposure_pct=1.0,
        max_new_positions=1,
    )
    assert result["approved"] is True
    assert [item["market_data"]["symbol"] for item in result["accepted"]] == ["GBPUSD"]
    assert result["rejected"][0]["reason"] == "account_position_capacity_exhausted"


def test_portfolio_allocator_fails_closed_when_existing_position_risk_is_unknown():
    result = construct_account_portfolio(
        [_candidate("EURUSD", 90.0)],
        risk_per_trade_pct=0.5,
        max_portfolio_risk_pct=1.5,
        max_currency_exposure_pct=1.0,
        max_new_positions=1,
        existing_positions=[{"symbol": "GBPUSD", "direction": "BUY"}],
    )
    assert result["approved"] is False
    assert result["reason"] == "existing_position_risk_unknown"


def test_portfolio_allocator_rejects_non_finite_candidate_scores_deterministically():
    result = construct_account_portfolio(
        [_candidate("EURUSD", float("nan")), _candidate("GBPUSD", 88.0)],
        risk_per_trade_pct=0.5,
        max_portfolio_risk_pct=1.5,
        max_currency_exposure_pct=1.0,
        max_new_positions=1,
    )
    assert result["approved"] is True
    assert result["accepted"][0]["market_data"]["symbol"] == "GBPUSD"
