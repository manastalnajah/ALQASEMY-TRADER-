from dataclasses import dataclass

from app.services.daily_intraday_engine import (
    DailyIntradayEngine, ENGINE_ID, ENGINE_VERSION,
)
from app.services.regime_strategy_engine import (
    Direction, MarketIdentity, Regime, RegimeAssessment,
    StrategySignal, StrategySpec,
)


def _market():
    return {
        "symbol": "EURUSD", "timeframe": "M5",
        "broker_key": "broker", "server_key": "demo", "feed_key": "feed",
        "candles_h1": [], "candles_m15": [], "candles": [],
        "max_spread_points": 30,
    }


class _Classifier:
    def classify(self, identity, h1, m15, m5):
        return RegimeAssessment(identity, Regime.TRENDING, 0.9, {}, "test")


@dataclass
class _Setup:
    spec: StrategySpec
    signal: StrategySignal | None

    def evaluate(self, *args):
        return self.signal


class _Registry:
    def __init__(self, setups):
        self.setups = setups

    def for_regime(self, regime):
        return tuple(self.setups)


def _signal(identity, setup_id, direction, confidence, entry, stop, target):
    return StrategySignal(
        setup_id, "1.0", identity, direction, confidence, "fixture",
        Regime.TRENDING, entry, stop, target, direction.value,
        {"spread_points": 5},
    )


def _setup(identity, setup_id, direction, confidence, target):
    spec = StrategySpec(
        setup_id, "1.0", "fixture", frozenset({Regime.TRENDING}),
        ("H1", "M15", "M5"), frozenset({"long", "short"}),
    )
    return _Setup(spec, _signal(identity, setup_id, direction, confidence,
                                 1.1000, 1.0990 if direction is Direction.BUY else 1.1010,
                                 target))


def test_daily_engine_emits_one_unified_candidate_from_multiple_internal_setups():
    market = _market()
    identity = MarketIdentity.from_market(market, "snapshot", "2026-12-11T10:00:00+00:00")
    setups = [
        _setup(identity, "trend_following", Direction.BUY, 0.90, 1.1020),
        _setup(identity, "orb_breakout", Direction.BUY, 0.80, 1.1020),
    ]
    engine = DailyIntradayEngine(_Registry(setups), _Classifier())

    result = engine.evaluate(market, "snapshot", "2026-12-11T10:00:00+00:00")

    assert result.approved is True
    assert result.direction == "BUY"
    assert result.selected.strategy_id == ENGINE_ID
    assert result.selected.strategy_version == ENGINE_VERSION
    assert len(result.evaluations) == 1
    assert "selected_internal_setup=" in result.evaluations[0].reason
    assert result.promotion.approved is False


def test_daily_engine_rejects_near_tied_opposing_setups():
    market = _market()
    identity = MarketIdentity.from_market(market, "snapshot", "2026-12-11T10:00:00+00:00")
    setups = [
        _setup(identity, "trend_following", Direction.BUY, 0.90, 1.1020),
        _setup(identity, "mean_reversion", Direction.SELL, 0.89, 1.0980),
    ]
    result = DailyIntradayEngine(_Registry(setups), _Classifier()).evaluate(
        market, "snapshot", "2026-12-11T10:00:00+00:00"
    )

    assert result.approved is False
    assert result.direction == "HOLD"
    assert result.reason == "opposing_intraday_setups_too_close_to_rank_safely"


def test_daily_engine_requires_m5_entry_contract():
    market = _market()
    market["timeframe"] = "M15"
    result = DailyIntradayEngine(_Registry([]), _Classifier()).evaluate(
        market, "snapshot", "2026-12-11T10:00:00+00:00"
    )

    assert result.approved is False
    assert result.reason == "intraday_entry_timeframe_must_be_m5"


def test_daily_engine_does_not_require_all_setups_to_agree_or_apply_daily_profit_cap():
    source = open("app/services/daily_intraday_engine.py", encoding="utf-8").read()
    assert "all(" not in source
    assert "daily_profit_target" not in source
    assert "max_trades_per_day" not in source
