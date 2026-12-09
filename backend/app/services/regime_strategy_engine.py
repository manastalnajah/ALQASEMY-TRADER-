"""Regime-aware, feed-isolated strategy engine.

Signals are research candidates only. This module never sizes positions, creates
orders, mutates account state, or treats an in-sample result as promotion.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import math
from statistics import mean, pstdev
from typing import Any, Mapping, Sequence


class Regime(str, Enum):
    TRENDING = "TRENDING"
    RANGING = "RANGING"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    TRANSITION = "TRANSITION"
    UNKNOWN = "UNKNOWN"


class Direction(str, Enum):
    BUY = "BUY"
    SELL = "SELL"
    HOLD = "HOLD"


@dataclass(frozen=True)
class MarketIdentity:
    symbol: str
    broker_key: str
    server_key: str
    feed_key: str
    snapshot_id: str
    candle_time: str

    @classmethod
    def from_market(cls, market: Mapping[str, Any], snapshot_id: str, candle_time: str):
        return cls(
            str(market.get("symbol") or "").upper(),
            str(market.get("broker_key") or ""),
            str(market.get("server_key") or ""),
            str(market.get("feed_key") or ""),
            str(snapshot_id or ""),
            str(candle_time or ""),
        )

    def valid(self) -> bool:
        return all((self.symbol, self.broker_key, self.server_key, self.feed_key,
                    self.snapshot_id, self.candle_time))


@dataclass(frozen=True)
class RegimeAssessment:
    identity: MarketIdentity
    regime: Regime
    confidence: float
    evidence: Mapping[str, float]
    reason: str
    classifier_version: str = "regime-classifier/1.0.0"
    classified_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass(frozen=True)
class StrategySpec:
    strategy_id: str
    version: str
    family: str
    supported_regimes: frozenset[Regime]
    required_timeframes: tuple[str, ...]
    capabilities: frozenset[str]
    enabled: bool = True


@dataclass(frozen=True)
class StrategySignal:
    strategy_id: str
    strategy_version: str
    identity: MarketIdentity
    direction: Direction
    confidence: float
    reason: str
    regime: Regime
    entry_reference: float
    stop_reference: float
    target_reference: float
    order_type: str
    evidence: Mapping[str, Any] = field(default_factory=dict)
    candidate_only: bool = True


@dataclass(frozen=True)
class StrategyEvaluation:
    spec: StrategySpec
    signal: StrategySignal | None
    status: str
    reason: str


@dataclass(frozen=True)
class PromotionDecision:
    approved: bool
    reason: str
    artifact_id: str = ""


@dataclass(frozen=True)
class EngineDecision:
    approved: bool
    direction: str
    reason: str
    regime: RegimeAssessment
    selected: StrategySignal | None
    evaluations: tuple[StrategyEvaluation, ...]
    promotion: PromotionDecision
    strategy_id: str = ""
    order_type: str = "HOLD"

    @property
    def results(self) -> dict[str, dict[str, Any]]:
        if not self.selected:
            return {}
        s = self.selected
        return {s.strategy_id: {
            "decision": s.direction.value, "entry_price": s.entry_reference,
            "sl": s.stop_reference, "tp": s.target_reference,
            "reason": s.reason, "strategy_id": s.strategy_id,
            "strategy_version": s.strategy_version,
            "confidence": s.confidence, "candidate_only": s.candidate_only,
        }}


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _series(candles: Sequence[Mapping[str, Any]], key: str) -> list[float]:
    values = [_finite(c.get(key)) for c in candles]
    # Never compress a malformed series: doing so would fabricate adjacency.
    if not values or any(value is None for value in values):
        return []
    return [float(value) for value in values]


def _parse_timestamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _timeframes_synchronized(identity: MarketIdentity, h1: Sequence[Mapping[str, Any]],
                              m15: Sequence[Mapping[str, Any]], m5: Sequence[Mapping[str, Any]]) -> bool:
    t1 = _parse_timestamp(h1[-1].get("open_time")) if h1 else None
    t15 = _parse_timestamp(m15[-1].get("open_time")) if m15 else None
    t5 = _parse_timestamp(m5[-1].get("open_time")) if m5 else None
    requested = _parse_timestamp(identity.candle_time)
    if None in (t1, t15, t5, requested) or t5 != requested:
        return False
    age_h1 = (t5 - t1).total_seconds()
    age_m15 = (t5 - t15).total_seconds()
    return 0 <= age_h1 <= 7200 and 0 <= age_m15 <= 1800


def _ema(values: Sequence[float], period: int) -> float | None:
    if len(values) < period:
        return None
    alpha = 2.0 / (period + 1.0)
    result = mean(values[:period])
    for value in values[period:]:
        result = alpha * value + (1.0 - alpha) * result
    return result


def _atr(candles: Sequence[Mapping[str, Any]], period: int = 14) -> float | None:
    if len(candles) < period + 1:
        return None
    ranges = []
    previous_close = _finite(candles[0].get("close"))
    if previous_close is None:
        return None
    for candle in candles[1:]:
        high, low, close = (_finite(candle.get(k)) for k in ("high", "low", "close"))
        if high is None or low is None or close is None or high < low:
            return None
        ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
        previous_close = close
    return mean(ranges[-period:]) if len(ranges) >= period else None


def _rsi(values: Sequence[float], period: int = 14) -> float | None:
    if len(values) < period + 1:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    avg_gain, avg_loss = mean(gains[:period]), mean(losses[:period])
    for i in range(period, len(changes)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss <= 1e-15:
        return 100.0 if avg_gain > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def _efficiency_ratio(values: Sequence[float], period: int = 20) -> float | None:
    if len(values) < period + 1:
        return None
    window = values[-period - 1:]
    path = sum(abs(window[i] - window[i - 1]) for i in range(1, len(window)))
    return abs(window[-1] - window[0]) / path if path > 1e-15 else 0.0


class MarketRegimeClassifier:
    """Classifies each symbol/feed snapshot independently; no shared global regime."""

    VERSION = "regime-classifier/1.1.0"

    def __init__(self):
        # State is keyed by exact feed + symbol. Repeated worker polls of the
        # same candle do not advance persistence; only a new closed M5 candle does.
        self._regime_state: dict[tuple[str, str], tuple[Regime, int, str]] = {}

    def reset(self, feed_key: str | None = None, symbol: str | None = None) -> None:
        if feed_key is None and symbol is None:
            self._regime_state.clear()
            return
        for key in list(self._regime_state):
            if (feed_key is None or key[0] == feed_key) and (symbol is None or key[1] == symbol):
                self._regime_state.pop(key, None)

    def _stabilize(self, assessment: RegimeAssessment) -> RegimeAssessment:
        if assessment.regime not in {Regime.TRENDING, Regime.RANGING}:
            self._regime_state.pop((assessment.identity.feed_key, assessment.identity.symbol), None)
            return assessment
        key = (assessment.identity.feed_key, assessment.identity.symbol)
        previous = self._regime_state.get(key)
        if previous is None or previous[0] != assessment.regime:
            count = 1
        elif previous[2] == assessment.identity.candle_time:
            count = previous[1]
        else:
            count = previous[1] + 1
        self._regime_state[key] = (assessment.regime, count, assessment.identity.candle_time)
        if count < 2:
            return RegimeAssessment(
                assessment.identity, Regime.TRANSITION,
                min(assessment.confidence, 0.49), assessment.evidence,
                "regime_hysteresis_waiting_for_second_distinct_closed_candle",
                self.VERSION, assessment.classified_at,
            )
        return RegimeAssessment(
            assessment.identity, assessment.regime, assessment.confidence,
            assessment.evidence, assessment.reason, self.VERSION, assessment.classified_at,
        )

    def _unknown(self, identity: MarketIdentity, reason: str) -> RegimeAssessment:
        self._regime_state.pop((identity.feed_key, identity.symbol), None)
        return RegimeAssessment(identity, Regime.UNKNOWN, 0.0, {}, reason, self.VERSION)

    def classify(self, identity: MarketIdentity, candles_h1: Sequence[Mapping[str, Any]],
                 candles_m15: Sequence[Mapping[str, Any]], candles_m5: Sequence[Mapping[str, Any]]) -> RegimeAssessment:
        if not identity.valid():
            return self._unknown(identity, "incomplete_market_identity")
        if min(len(candles_h1), len(candles_m15), len(candles_m5)) < 60:
            return self._unknown(identity, "insufficient_closed_candles")
        if not _timeframes_synchronized(identity, candles_h1, candles_m15, candles_m5):
            return self._unknown(identity, "timeframe_snapshot_mismatch_or_stale")
        h1 = _series(candles_h1, "close")
        m15 = _series(candles_m15, "close")
        m5 = _series(candles_m5, "close")
        atr = _atr(candles_h1)
        if min(len(h1), len(m15), len(m5)) < 60 or not atr or atr <= 0:
            return self._unknown(identity, "invalid_or_incomplete_price_series")
        returns = [abs(h1[i] / h1[i - 1] - 1.0) for i in range(max(1, len(h1) - 20), len(h1))]
        volatility = mean(returns) if returns else 0.0
        base_vol = mean([abs(h1[i] / h1[i - 1] - 1.0)
                         for i in range(1, max(2, len(h1) - 20))]) if len(h1) > 22 else 0.0
        vol_ratio = (
            volatility / base_vol if base_vol > 1e-12
            else (10.0 if volatility > 1e-12 else 1.0)
        )
        er_h1, er_m15 = _efficiency_ratio(h1), _efficiency_ratio(m15)
        ema_fast, ema_slow = _ema(h1, 20), _ema(h1, 50)
        if None in (er_h1, er_m15, ema_fast, ema_slow):
            return self._unknown(identity, "regime_features_unavailable")
        trend_gap = abs(ema_fast - ema_slow) / max(abs(h1[-1]), 1e-12)
        evidence = {"efficiency_h1": er_h1, "efficiency_m15": er_m15,
                    "volatility_ratio": vol_ratio, "trend_gap": trend_gap,
                    "atr_h1": atr}
        if vol_ratio >= 2.5:
            self._regime_state.pop((identity.feed_key, identity.symbol), None)
            return RegimeAssessment(identity, Regime.HIGH_VOLATILITY,
                                    min(0.99, 0.65 + (vol_ratio - 2.5) * 0.1),
                                    evidence, "realized_volatility_expansion", self.VERSION)
        trend_score = (0.45 * er_h1 + 0.30 * er_m15 +
                       0.25 * min(1.0, trend_gap / 0.002))
        if er_h1 >= 0.34 and er_m15 >= 0.28 and trend_gap >= 0.00035:
            confidence = min(0.95, 0.55 + trend_score * 0.4)
            return self._stabilize(RegimeAssessment(identity, Regime.TRENDING, confidence,
                                    evidence, "multi_timeframe_directional_efficiency", self.VERSION))
        if er_h1 <= 0.22 and er_m15 <= 0.24 and trend_gap <= 0.0012:
            confidence = min(0.92, 0.55 + (0.22 - er_h1) + (0.24 - er_m15))
            return self._stabilize(RegimeAssessment(identity, Regime.RANGING, confidence,
                                    evidence, "low_directional_efficiency_and_compressed_trend", self.VERSION))
        return self._stabilize(RegimeAssessment(identity, Regime.TRANSITION, 0.35 + 0.2 * min(er_h1, er_m15),
                                evidence, "mixed_or_changing_market_structure", self.VERSION))


class TrendFollowingStrategy:
    """H1 directional regime + M15 structure break + completed M5 pullback resumption."""

    spec = StrategySpec("trend_following", "2.0.0", "trend",
                        frozenset({Regime.TRENDING}), ("H1", "M15", "M5"),
                        frozenset({"long", "short", "market_entry", "atr_protection"}))

    def evaluate(self, identity: MarketIdentity, regime: RegimeAssessment, market: Mapping[str, Any],
                 h1: Sequence[Mapping[str, Any]], m15: Sequence[Mapping[str, Any]],
                 m5: Sequence[Mapping[str, Any]]) -> StrategySignal | None:
        if regime.regime is not Regime.TRENDING or regime.confidence < 0.60:
            return None
        hclose, m15close, m5close = (_series(x, "close") for x in (h1, m15, m5))
        atr = _atr(m5)
        ema20, ema50 = _ema(hclose, 20), _ema(hclose, 50)
        if min(len(hclose), len(m15close), len(m5close)) < 60 or not atr or atr <= 0 or None in (ema20, ema50):
            return None
        # Use completed candles only. Exclude the trigger candle from swing bounds.
        highs = [_finite(c.get("high")) for c in m15[-21:-1]]
        lows = [_finite(c.get("low")) for c in m15[-21:-1]]
        m5_highs = [_finite(c.get("high")) for c in m5[-8:-1]]
        m5_lows = [_finite(c.get("low")) for c in m5[-8:-1]]
        if any(x is None for x in highs + lows + m5_highs + m5_lows):
            return None
        last, previous = m5[-1], m5[-2]
        close, open_, high, low = (_finite(last.get(k)) for k in ("close", "open", "high", "low"))
        prev_close = _finite(previous.get("close"))
        if None in (close, open_, high, low, prev_close):
            return None
        point = _finite(market.get("point")) or 0.0
        spread = _finite(market.get("spread_points")) or 0.0
        max_spread = _finite(market.get("max_spread_points")) or 0.0
        if point <= 0 or spread <= 0 or max_spread <= 0 or spread > max_spread:
            return None
        up = ema20 > ema50 and hclose[-1] > ema20
        down = ema20 < ema50 and hclose[-1] < ema20
        swing_high, swing_low = max(highs), min(lows)
        pullback_low, pullback_high = min(m5_lows), max(m5_highs)
        bullish_resume = close > open_ and close > prev_close and close > pullback_high
        bearish_resume = close < open_ and close < prev_close and close < pullback_low
        if (up and m15close[-1] > swing_high and bullish_resume
                and ema20 - 0.75 * atr <= low <= ema20 + atr):
            entry = _finite(market.get("ask")) or close
            stop = min(pullback_low, entry - 1.5 * atr)
            target = entry + max(2.0 * (entry - stop), 2.5 * atr)
            direction = Direction.BUY
        elif (down and m15close[-1] < swing_low and bearish_resume
                and ema20 - atr <= high <= ema20 + 0.75 * atr):
            entry = _finite(market.get("bid")) or close
            stop = max(pullback_high, entry + 1.5 * atr)
            target = entry - max(2.0 * (stop - entry), 2.5 * atr)
            direction = Direction.SELL
        else:
            return None
        risk = abs(entry - stop)
        if risk <= max(point * 2, spread * point) or (direction is Direction.BUY and target <= entry) or (direction is Direction.SELL and target >= entry):
            return None
        return StrategySignal(self.spec.strategy_id, self.spec.version, identity, direction, 0.72,
                              "H1 trend + M15 structural continuation + M5 completed resumption",
                              regime.regime, entry, stop, target, direction.value,
                              {"atr_m5": atr, "h1_ema20": ema20, "h1_ema50": ema50,
                               "m15_swing_high": swing_high, "m15_swing_low": swing_low,
                               "spread_points": spread})


class MeanReversionStrategy:
    """Range-only deviation/rejection strategy; never trades trend or transition regimes."""

    spec = StrategySpec("mean_reversion", "2.0.0", "mean_reversion",
                        frozenset({Regime.RANGING}), ("H1", "M15", "M5"),
                        frozenset({"long", "short", "limit_reference", "mean_target", "atr_protection"}))

    def evaluate(self, identity: MarketIdentity, regime: RegimeAssessment, market: Mapping[str, Any],
                 h1: Sequence[Mapping[str, Any]], m15: Sequence[Mapping[str, Any]],
                 m5: Sequence[Mapping[str, Any]]) -> StrategySignal | None:
        if regime.regime is not Regime.RANGING or regime.confidence < 0.62:
            return None
        closes = _series(m15, "close")
        m5_closes = _series(m5, "close")
        atr = _atr(m5)
        rsi = _rsi(m5_closes)
        if len(closes) < 40 or len(m5_closes) < 30 or not atr or atr <= 0 or rsi is None:
            return None
        window = closes[-40:]
        fair = mean(window)
        deviation = pstdev(window)
        if deviation <= 1e-12:
            return None
        close = m5_closes[-1]
        previous = m5_closes[-2]
        z = (close - fair) / deviation
        last = m5[-1]
        open_, high, low = (_finite(last.get(k)) for k in ("open", "high", "low"))
        if None in (open_, high, low):
            return None
        point = _finite(market.get("point")) or 0.0
        spread = _finite(market.get("spread_points")) or 0.0
        max_spread = _finite(market.get("max_spread_points")) or 0.0
        if point <= 0 or spread <= 0 or max_spread <= 0 or spread > max_spread:
            return None
        # Require a rejection candle and a return toward the range, not a blind fade.
        if z <= -1.8 and rsi <= 35 and close > open_ and close > previous and low < fair - deviation:
            entry = _finite(market.get("ask")) or close
            stop = min(low - 0.35 * atr, entry - 1.25 * atr)
            target = fair
            direction = Direction.BUY
        elif z >= 1.8 and rsi >= 65 and close < open_ and close < previous and high > fair + deviation:
            entry = _finite(market.get("bid")) or close
            stop = max(high + 0.35 * atr, entry + 1.25 * atr)
            target = fair
            direction = Direction.SELL
        else:
            return None
        risk = abs(entry - stop)
        reward = abs(target - entry)
        if risk <= max(point * 2, spread * point) or reward / risk < 1.25:
            return None
        return StrategySignal(self.spec.strategy_id, self.spec.version, identity, direction, 0.68,
                              "Range-only statistical stretch with RSI and completed rejection confirmation",
                              regime.regime, entry, stop, target, direction.value,
                              {"z_score": z, "rsi_m5": rsi, "range_mean": fair,
                               "range_std": deviation, "atr_m5": atr, "spread_points": spread})


class StrategyRegistry:
    """Canonical IDs prevent aliases from duplicating a strategy vote."""

    def __init__(self):
        self._strategies = {
            TrendFollowingStrategy.spec.strategy_id: TrendFollowingStrategy(),
            MeanReversionStrategy.spec.strategy_id: MeanReversionStrategy(),
        }

    def specs(self) -> tuple[StrategySpec, ...]:
        return tuple(strategy.spec for strategy in self._strategies.values())

    def all(self) -> tuple[Any, ...]:
        return tuple(self._strategies.values())

    def get(self, strategy_id: str):
        return self._strategies.get(str(strategy_id).strip().lower())

    def for_regime(self, regime: Regime) -> tuple[Any, ...]:
        return tuple(s for s in self._strategies.values() if regime in s.spec.supported_regimes)


class StrategySelector:
    """Selects a family from one feed-specific regime; never mixes families."""

    def select(self, assessment: RegimeAssessment, registry: StrategyRegistry) -> tuple[Any, ...]:
        if assessment.regime in {Regime.HIGH_VOLATILITY, Regime.TRANSITION, Regime.UNKNOWN}:
            return ()
        return registry.for_regime(assessment.regime)


class SignalArbitrator:
    """One selected family may emit one direction; conflict or identity drift vetoes."""

    def choose(self, evaluations: Sequence[StrategyEvaluation]) -> StrategySignal | None:
        signals = [e.signal for e in evaluations if e.signal is not None]
        if not signals:
            return None
        identities = {s.identity for s in signals}
        directions = {s.direction for s in signals}
        if len(identities) != 1 or len(directions) != 1:
            return None
        return max(signals, key=lambda s: s.confidence)


class ResearchPromotionGate:
    """Live promotion requires a versioned, symbol/feed-specific OOS evidence record."""

    REQUIRED_TRUE = ("walk_forward_passed", "out_of_sample_passed",
                     "transaction_costs_included", "drawdown_within_limit",
                     "stability_passed", "portfolio_review_passed", "portfolio_approved")

    def evaluate(self, signal: StrategySignal, market: Mapping[str, Any]) -> PromotionDecision:
        records = market.get("strategy_promotions")
        record = records.get(signal.strategy_id) if isinstance(records, Mapping) else None
        if not isinstance(record, Mapping):
            return PromotionDecision(False, "no_research_promotion_record")
        if record.get("status") != "approved":
            return PromotionDecision(False, "promotion_status_not_approved")
        if record.get("strategy_version") != signal.strategy_version:
            return PromotionDecision(False, "promotion_version_mismatch")
        if str(record.get("symbol", "")).upper() != signal.identity.symbol:
            return PromotionDecision(False, "promotion_symbol_mismatch")
        if record.get("feed_key") != signal.identity.feed_key:
            return PromotionDecision(False, "promotion_feed_mismatch")
        if not record.get("artifact_id"):
            return PromotionDecision(False, "missing_research_artifact")
        if record.get("portfolio_snapshot_id") != signal.identity.snapshot_id:
            return PromotionDecision(False, "portfolio_snapshot_mismatch")
        if not record.get("portfolio_artifact_id"):
            return PromotionDecision(False, "missing_portfolio_research_artifact")
        if any(record.get(key) is not True for key in self.REQUIRED_TRUE):
            return PromotionDecision(False, "research_evidence_incomplete")
        valid_until = record.get("valid_until")
        try:
            expiry = datetime.fromisoformat(str(valid_until).replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry <= datetime.now(timezone.utc):
                return PromotionDecision(False, "promotion_expired")
        except (TypeError, ValueError):
            return PromotionDecision(False, "invalid_promotion_expiry")
        return PromotionDecision(True, "oos_and_walk_forward_promotion_valid", str(record["artifact_id"]))


class PortfolioConstructor:
    """Converts approved independent alpha candidates into net target directions."""

    def construct(self, signals: Sequence[StrategySignal]) -> dict[str, Any]:
        if not signals:
            return {"approved": False, "targets": {}, "reason": "no_approved_alpha"}
        by_symbol: dict[str, list[StrategySignal]] = {}
        for signal in signals:
            by_symbol.setdefault(signal.identity.symbol, []).append(signal)
        targets = {}
        for symbol, items in by_symbol.items():
            if len({s.direction for s in items}) != 1:
                return {"approved": False, "targets": {}, "reason": f"cross_strategy_conflict:{symbol}"}
            targets[symbol] = {"direction": items[0].direction.value,
                               "strategy_ids": tuple(s.strategy_id for s in items),
                               "confidence": sum(s.confidence for s in items) / len(items)}
        return {"approved": True, "targets": targets, "reason": "net_targets_constructed"}


class StrategyEngine:
    """Research-first orchestration; portfolio/risk/execution remain separate."""

    def __init__(self):
        self.registry = StrategyRegistry()
        self.classifier = MarketRegimeClassifier()
        self.selector = StrategySelector()
        self.arbitrator = SignalArbitrator()
        self.promotion_gate = ResearchPromotionGate()
        self.portfolio = PortfolioConstructor()

    def evaluate(self, market: Mapping[str, Any], snapshot_id: str, candle_time: str) -> EngineDecision:
        identity = MarketIdentity.from_market(market, snapshot_id, candle_time)
        h1, m15, m5 = (market.get("candles_h1") or [], market.get("candles_m15") or [],
                       market.get("candles") or [])
        assessment = self.classifier.classify(identity, h1, m15, m5)
        selected_strategies = self.selector.select(assessment, self.registry)
        selected_ids = {strategy.spec.strategy_id for strategy in selected_strategies}
        evaluations = []
        actionable_evaluations = []
        # Evaluate each alpha independently for diagnostics and per-strategy research.
        # Only the family selected by the regime selector may enter arbitration.
        for strategy in self.registry.all():
            try:
                signal = strategy.evaluate(identity, assessment, market, h1, m15, m5)
                if strategy.spec.strategy_id in selected_ids:
                    evaluation = StrategyEvaluation(strategy.spec, signal,
                        "candidate" if signal else "no_signal",
                        signal.reason if signal else "strategy_conditions_not_met")
                    actionable_evaluations.append(evaluation)
                else:
                    evaluation = StrategyEvaluation(strategy.spec, signal,
                        "not_selected_by_regime",
                        "evaluated_independently_but_not_eligible_for_current_regime")
                evaluations.append(evaluation)
            except (TypeError, ValueError, ArithmeticError, KeyError) as exc:
                evaluation = StrategyEvaluation(strategy.spec, None, "error",
                                                f"invalid_strategy_input:{type(exc).__name__}")
                evaluations.append(evaluation)
                if strategy.spec.strategy_id in selected_ids:
                    actionable_evaluations.append(evaluation)
        chosen = self.arbitrator.choose(actionable_evaluations)
        if chosen is None:
            return EngineDecision(False, "HOLD", "no_unambiguous_strategy_signal", assessment,
                                  None, tuple(evaluations), PromotionDecision(False, "no_candidate"))
        # Alpha generation is deliberately independent of live promotion. Historical
        # replay must measure candidates even when no live approval exists. The
        # asynchronous execution boundary performs the persisted research gate.
        promotion = PromotionDecision(False, "persisted_research_approval_required_at_execution")
        return EngineDecision(True, chosen.direction.value, "alpha_candidate_generated",
                              assessment, chosen, tuple(evaluations), promotion,
                              chosen.strategy_id, chosen.order_type)
