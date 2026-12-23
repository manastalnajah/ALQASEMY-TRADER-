from datetime import datetime, timedelta, timezone

import pytest

from app.services.regime_strategy_engine import (
    Direction,
    MarketIdentity,
    MarketRegimeClassifier,
    Regime,
    RegimeAssessment,
    ResearchPromotionGate,
    StrategyRegistry,
    StrategyEngine,
    StrategySignal,
    TrendFollowingStrategy,
    _atr,
)
from app.services.portfolio_construction import construct_account_portfolio


def _market_windows(last_m5_time):
    # Higher-timeframe windows end on candles already closed by the M5
    # decision candle. Their open times are intentionally earlier than M5.
    h1_start = last_m5_time - timedelta(hours=60)
    m15_start = last_m5_time - timedelta(minutes=900)
    m5_start = last_m5_time - timedelta(minutes=295)

    def rows(start, count, minutes, step):
        result = []
        for index in range(count):
            close = 1.10 + index * step
            result.append({
                "open_time": (start + timedelta(minutes=index * minutes)).isoformat(),
                "close_time": (start + timedelta(minutes=(index + 1) * minutes)).isoformat(),
                "open": close - 0.00005,
                "high": close + 0.00010,
                "low": close - 0.00010,
                "close": close,
                "volume": 100,
            })
        return result

    return (
        rows(h1_start, 60, 60, 0.0002),
        rows(m15_start, 60, 15, 0.0002),
        rows(m5_start, 60, 5, 0.0002),
    )


def _identity(stamp):
    return MarketIdentity(
        symbol="EURUSD", broker_key="demo", server_key="demo-server",
        feed_key="mt5:demo:demo-server", snapshot_id=f"snapshot-{stamp.isoformat()}",
        candle_time=stamp.isoformat(),
    )


def test_wilder_atr_retains_prior_volatility_through_recent_flat_h1_bars():
    candles = []
    price = 1.1000
    for index in range(20):
        next_price = price + 0.0005
        candles.append({
            "open": price, "high": next_price + 0.0001,
            "low": price - 0.0001, "close": next_price,
        })
        price = next_price
    for _ in range(20):
        candles.append({
            "open": price, "high": price, "low": price, "close": price,
        })

    value = _atr(candles, period=14)
    assert value is not None
    assert value > 0.0


def test_wilder_atr_is_zero_for_a_completely_flat_price_series():
    candles = [
        {"open": 1.1, "high": 1.1, "low": 1.1, "close": 1.1}
        for _ in range(30)
    ]
    assert _atr(candles, period=14) == 0.0


def test_wilder_atr_requires_enough_true_range_observations():
    candles = [
        {"open": 1.1, "high": 1.101, "low": 1.099, "close": 1.1}
        for _ in range(14)
    ]
    assert _atr(candles, period=14) is None


def test_regime_classifier_requires_complete_identity_and_synchronized_closed_candles():
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    h1, m15, m5 = _market_windows(stamp)
    classifier = MarketRegimeClassifier()

    incomplete = MarketIdentity("EURUSD", "", "", "", "", "")
    assert classifier.classify(incomplete, h1, m15, m5).regime is Regime.UNKNOWN

    assessment = classifier.classify(_identity(stamp), h1, m15, m5)
    assert assessment.regime is Regime.TRANSITION
    assert assessment.reason.startswith("regime_hysteresis")

    next_stamp = stamp + timedelta(minutes=5)
    m5_next = m5 + [{
        **m5[-1],
        "open_time": next_stamp.isoformat(),
        "close_time": (next_stamp + timedelta(minutes=5)).isoformat(),
        "open": 1.1120,
        "high": 1.1122,
        "low": 1.1119,
        "close": 1.1121,
    }]
    stable = classifier.classify(_identity(next_stamp), h1, m15, m5_next)
    assert stable.regime is Regime.TRENDING
    assert stable.confidence >= 0.60
    assert stable.classifier_version == MarketRegimeClassifier.VERSION


def test_timeframe_sync_uses_completed_close_times_not_higher_timeframe_open_times():
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    h1, m15, m5 = _market_windows(stamp)

    # H1/M15 opened well before the M5 candle, but both closed before its decision.
    assert h1[-1]["open_time"] < m5[-1]["open_time"]
    assert m15[-1]["open_time"] < m5[-1]["open_time"]
    assessment = MarketRegimeClassifier().classify(_identity(stamp), h1, m15, m5)
    assert not assessment.reason.startswith("timeframe_snapshot_mismatch_or_stale:")


def test_timeframe_sync_rejects_higher_timeframe_candle_not_yet_closed():
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    h1, m15, m5 = _market_windows(stamp)
    h1[-1]["close_time"] = (stamp + timedelta(minutes=10)).isoformat()
    assessment = MarketRegimeClassifier().classify(_identity(stamp), h1, m15, m5)
    assert assessment.regime is Regime.UNKNOWN
    assert assessment.reason.startswith("timeframe_snapshot_mismatch_or_stale:")


def test_timeframe_snapshot_mismatch_fails_closed():
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    h1, m15, m5 = _market_windows(stamp)
    m5[-1]["open_time"] = (stamp - timedelta(minutes=5)).isoformat()
    result = MarketRegimeClassifier().classify(_identity(stamp), h1, m15, m5)
    assert result.regime is Regime.UNKNOWN
    assert result.reason.startswith("timeframe_snapshot_mismatch_or_stale:")


def test_registry_exposes_active_trend_and_open_intraday_signal_contracts():
    registry = StrategyRegistry()
    specs = {spec.strategy_id: spec for spec in registry.specs()}

    assert set(specs) == {"trend_following", "open_intraday"}
    assert specs["trend_following"].version == "3.1.0"
    assert specs["trend_following"].supported_regimes == frozenset({Regime.TRENDING})
    assert specs["open_intraday"].version == "1.0.0"
    # StrategyRegistry.all() remains the executable legacy engine collection;
    # open_intraday is registered as the shared signal-matrix contract.
    assert tuple(s.spec.strategy_id for s in registry.all()) == ("trend_following",)
    for retired_id in (
        "breakout", "pullback_continuation", "range_trading", "reversal",
        "mean_reversion", "orb_breakout",
    ):
        assert registry.get(retired_id) is None


def test_strategy_engine_invokes_exactly_one_canonical_strategy(monkeypatch):
    engine = StrategyEngine()
    strategy = engine.registry.get("trend_following")
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    identity = _identity(stamp)
    assessment = RegimeAssessment(identity, Regime.TRENDING, 0.9, {}, "test")
    calls = []

    monkeypatch.setattr(engine.classifier, "classify", lambda *args: assessment)

    def evaluate(*args):
        calls.append("trend_following")
        return None

    monkeypatch.setattr(strategy, "evaluate", evaluate)
    result = engine.evaluate(
        {"symbol": "EURUSD"}, "snapshot-1", stamp.isoformat()
    )

    assert calls == ["trend_following"]
    assert len(result.evaluations) == 1
    assert result.evaluations[0].spec.strategy_id == "trend_following"
    assert result.evaluations[0].status == "no_signal"
    assert result.selected is None


def test_live_promotion_gate_never_approves_without_versioned_oos_and_portfolio_evidence():
    stamp = datetime.now(timezone.utc)
    identity = _identity(stamp)
    signal = StrategySignal(
        "trend_following", "3.1.0", identity, Direction.BUY, 0.8, "test",
        Regime.TRENDING, 1.1, 1.099, 1.102, "BUY",
    )
    result = ResearchPromotionGate().evaluate(signal, {})
    assert result.approved is False
    assert result.reason == "database_backed_research_approval_required_at_execution_boundary"


def test_account_portfolio_limits_shared_currency_risk_before_execution():
    def candidate(symbol, confidence):
        return {
            "direction": "BUY",
            "confidence": confidence,
            "entry_reference": 1.1,
            "invalidation_reference": 1.099,
            "market_data": {
                "symbol": symbol, "equity": 10000, "balance": 10000,
                "tick_size": 0.00001, "tick_value": 1.0,
                "volume_min": 0.01, "volume_max": 100,
                "volume_step": 0.01,
                "commission_per_lot": 0.0, "commission_known": True,
            },
        }

    result = construct_account_portfolio(
        [candidate("EURUSD", 0.9), candidate("GBPUSD", 0.8)],
        risk_per_trade_pct=0.5,
        max_portfolio_risk_pct=1.5,
        max_currency_exposure_pct=0.75,
        max_new_positions=2,
    )
    assert result["approved"] is False
    assert result["accepted"] == []
    assert result["reason"] == "currency_concentration_limit"


def test_account_portfolio_respects_existing_position_capacity():
    result = construct_account_portfolio(
        [{"market_data": {"symbol": "EURUSD"}}],
        risk_per_trade_pct=0.5,
        max_portfolio_risk_pct=1.5,
        max_currency_exposure_pct=1.0,
        max_new_positions=0,
    )
    assert result["approved"] is False
    assert result["rejected"][0]["reason"] == "account_position_capacity_exhausted"


def test_existing_unknown_position_risk_blocks_all_new_candidates():
    result = construct_account_portfolio(
        [{"market_data": {"symbol": "EURUSD"}}],
        risk_per_trade_pct=0.5,
        max_portfolio_risk_pct=1.5,
        max_currency_exposure_pct=1.0,
        max_new_positions=2,
        existing_risk_unknown=True,
    )
    assert result["approved"] is False
    assert result["reason"] == "existing_position_risk_unknown"


def test_account_portfolio_recognizes_broker_suffix_fx_symbols():
    from app.services.portfolio_construction import _currency_pair

    assert _currency_pair("EURUSD.a") == ("EUR", "USD")
    assert _currency_pair("mGBPUSD") == ("GBP", "USD")


def test_account_portfolio_admits_single_candidate_within_risk_limits():
    candidate = {
        "direction": "BUY",
        "confidence": 0.9,
        "entry_reference": 1.1,
        "risk_stop_reference": 1.099,
        "market_data": {
            "symbol": "EURUSD", "equity": 10000, "balance": 10000,
            "tick_size": 0.00001, "tick_value": 1.0,
            "volume_min": 0.01, "volume_max": 100, "volume_step": 0.01,
            "commission_per_lot": 0.0, "commission_known": True,
        },
    }
    result = construct_account_portfolio(
        [candidate], risk_per_trade_pct=0.5, max_portfolio_risk_pct=1.5,
        max_currency_exposure_pct=1.0, max_new_positions=1,
    )
    assert result["approved"] is True
    assert len(result["accepted"]) == 1
    assert result["total_planned_risk_pct"] <= 0.5



def test_each_strategy_has_an_explicit_version_and_unique_identity():
    specs = {spec.strategy_id: spec for spec in StrategyRegistry().specs()}
    assert len(specs) == 2
    assert len({spec.strategy_id for spec in specs.values()}) == len(specs)
    assert "open_intraday" in specs
    assert specs["trend_following"].version == "3.1.0"
    assert all(spec.version for spec in specs.values())



def test_trend_following_v3_rejects_incomplete_market_windows():
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    identity = _identity(stamp)
    regime = RegimeAssessment(identity, Regime.TRENDING, 0.9, {}, "test")
    strategy = TrendFollowingStrategy()
    h1, m15, m5 = _market_windows(stamp)

    assert strategy.evaluate(identity, regime, {
        "point": 0.00001, "spread_points": 10, "max_spread_points": 350,
    }, h1[:20], m15, m5) is None


def test_trend_following_v3_rejects_spread_above_configured_limit():
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    identity = _identity(stamp)
    regime = RegimeAssessment(identity, Regime.TRENDING, 0.9, {}, "test")
    strategy = TrendFollowingStrategy()
    h1, m15, m5 = _market_windows(stamp)

    assert strategy.evaluate(identity, regime, {
        "point": 0.00001, "spread_points": 400, "max_spread_points": 350,
    }, h1, m15, m5) is None


def test_trend_following_v3_requires_trending_regime_not_range_or_unknown():
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    identity = _identity(stamp)
    strategy = TrendFollowingStrategy()
    h1, m15, m5 = _market_windows(stamp)

    for regime_name in (Regime.RANGING, Regime.TRANSITION, Regime.UNKNOWN,
                        Regime.HIGH_VOLATILITY):
        regime = RegimeAssessment(identity, regime_name, 0.95, {}, "test")
        assert strategy.evaluate(identity, regime, {
            "point": 0.00001, "spread_points": 10, "max_spread_points": 350,
        }, h1, m15, m5) is None

def test_regime_classifier_reports_specific_future_higher_timeframe_failure():
    from app.services.regime_strategy_engine import _timeframes_sync_reason

    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    h1, m15, m5 = _market_windows(stamp)
    h1[-1]["close_time"] = (stamp + timedelta(minutes=10)).isoformat()
    assert _timeframes_sync_reason(_identity(stamp), h1, m15, m5) == "h1_not_closed_by_m5_decision"


def test_regime_classifier_identifies_non_finite_close_series_without_compressing_it():
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    h1, m15, m5 = _market_windows(stamp)
    h1[-10]["close"] = float("nan")
    result = MarketRegimeClassifier().classify(_identity(stamp), h1, m15, m5)
    assert result.regime is Regime.UNKNOWN
    assert result.reason == "invalid_or_incomplete_price_series:h1_close"



def test_spread_gate_is_normalized_for_four_and_five_digit_brokers():
    from app.services.regime_strategy_engine import _spread_is_acceptable

    four_digit = {
        "point": 0.0001, "spread_points": 3, "spread_pips": 3.0,
        "max_spread_pips": 3.5,
    }
    five_digit = {
        "point": 0.00001, "spread_points": 30, "spread_pips": 3.0,
        "max_spread_pips": 3.5,
    }
    assert _spread_is_acceptable(four_digit) is True
    assert _spread_is_acceptable(five_digit) is True

    five_digit["spread_pips"] = 4.0
    assert _spread_is_acceptable(five_digit) is False


def test_invalid_normalized_spread_contract_fails_closed():
    from app.services.regime_strategy_engine import _spread_is_acceptable

    market = {
        "point": 0.00001, "spread_points": 10,
        "spread_pips": None, "max_spread_pips": float("nan"),
        "max_spread_points": 350,
    }
    assert _spread_is_acceptable(market) is False



def test_regime_classifier_marks_directional_efficiency_collapse_as_transition():
    stamp = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    h1, m15, m5 = _market_windows(stamp)
    # Keep the longer-term EMA separation, but remove recent H1 directional
    # efficiency: the regime must not keep calling this a healthy trend.
    price = h1[-21]["close"]
    for index, candle in enumerate(h1[-20:]):
        opening = price
        price += 0.0002 if index < 15 else -0.0002
        candle["open"] = opening
        candle["high"] = max(opening, price) + 0.00002
        candle["low"] = min(opening, price) - 0.00002
        candle["close"] = price
    result = MarketRegimeClassifier().classify(_identity(stamp), h1, m15, m5)
    assert result.regime is Regime.TRANSITION
    assert result.reason == "trend_momentum_decay_after_prior_directional_efficiency"
    assert result.evidence["trend_momentum_decay"] == 1.0


def test_buy_and_sell_trend_engines_pass_disjoint_direction_constraints(monkeypatch):
    from app.services.regime_strategy_engine import (
        BuyTrendFollowingEngine, SellTrendFollowingEngine, Direction,
        TrendFollowingStrategy,
    )

    observed = []

    def capture(self, identity, regime, market, h1, m15, m5, *, allowed_direction=None):
        observed.append(allowed_direction)
        return None

    monkeypatch.setattr(TrendFollowingStrategy, "evaluate", capture)
    args = (None, None, {}, [], [], [])
    assert BuyTrendFollowingEngine().evaluate(*args) is None
    assert SellTrendFollowingEngine().evaluate(*args) is None
    assert observed == [Direction.BUY, Direction.SELL]


def test_directional_trend_engine_rejects_hold_or_ambiguous_filter():
    from app.services.regime_strategy_engine import (
        Direction, TrendFollowingStrategy,
    )

    with pytest.raises(ValueError, match="allowed_direction"):
        TrendFollowingStrategy().evaluate(
            None, None, {}, [], [], [], allowed_direction=Direction.HOLD
        )
