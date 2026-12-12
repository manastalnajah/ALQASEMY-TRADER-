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


def _spread_is_acceptable(market: Mapping[str, Any]) -> bool:
    point = _finite(market.get("point"))
    if point is None or point <= 0:
        return False
    if "max_spread_pips" in market:
        spread_pips = _finite(market.get("spread_pips"))
        max_spread_pips = _finite(market.get("max_spread_pips"))
        # Presence of the normalized contract makes it authoritative. Invalid
        # or missing pips must fail closed rather than falling back to raw points.
        return (
            spread_pips is not None and max_spread_pips is not None
            and spread_pips >= 0 and max_spread_pips > 0
            and spread_pips <= max_spread_pips
        )
    # Compatibility fallback only; production live and historical paths always
    # populate normalized pips so 4/5-digit broker formats cannot change the gate.
    spread_points = _finite(market.get("spread_points"))
    max_spread_points = _finite(market.get("max_spread_points"))
    return (
        spread_points is not None and max_spread_points is not None
        and spread_points >= 0 and max_spread_points > 0
        and spread_points <= max_spread_points
    )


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


def _timeframes_sync_reason(identity: MarketIdentity, h1: Sequence[Mapping[str, Any]],
                               m15: Sequence[Mapping[str, Any]], m5: Sequence[Mapping[str, Any]]) -> str | None:
    """Return a precise synchronization failure, or None for a valid snapshot."""
    if not m5:
        return "missing_m5_candle"
    t5_open = _parse_timestamp(m5[-1].get("open_time"))
    requested = _parse_timestamp(identity.candle_time)
    if t5_open is None or requested is None:
        return "invalid_m5_identity_timestamp"
    if t5_open != requested:
        return "m5_identity_timestamp_mismatch"

    def closed_at(candle: Mapping[str, Any], minutes: int) -> datetime | None:
        opened = _parse_timestamp(candle.get("open_time"))
        if opened is None:
            return None
        explicit_close = _parse_timestamp(candle.get("close_time"))
        from datetime import timedelta
        return explicit_close or (opened + timedelta(minutes=minutes))

    decision_time = closed_at(m5[-1], 5)
    h1_close = closed_at(h1[-1], 60) if h1 else None
    m15_close = closed_at(m15[-1], 15) if m15 else None
    if decision_time is None:
        return "invalid_m5_close_timestamp"
    if h1_close is None:
        return "missing_or_invalid_h1_close_timestamp"
    if m15_close is None:
        return "missing_or_invalid_m15_close_timestamp"

    age_h1 = (decision_time - h1_close).total_seconds()
    age_m15 = (decision_time - m15_close).total_seconds()
    if age_h1 < 0:
        return "h1_not_closed_by_m5_decision"
    if age_m15 < 0:
        return "m15_not_closed_by_m5_decision"
    if age_h1 > 3600:
        return "h1_stale_over_60_minutes"
    if age_m15 > 900:
        return "m15_stale_over_15_minutes"
    return None


def _timeframes_synchronized(identity: MarketIdentity, h1: Sequence[Mapping[str, Any]],
                              m15: Sequence[Mapping[str, Any]], m5: Sequence[Mapping[str, Any]]) -> bool:
    """Validate that H1/M15 bars were closed by the M5 decision timestamp."""
    return _timeframes_sync_reason(identity, h1, m15, m5) is None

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
    if len(ranges) < period:
        return None

    # Wilder's ATR carries prior realized volatility through temporary flat
    # candles. A rolling arithmetic mean incorrectly collapses to zero as
    # soon as the latest period bars are flat, even when earlier bars in
    # the same closed history contain valid movement.
    atr = mean(ranges[:period])
    for true_range in ranges[period:]:
        atr = ((period - 1) * atr + true_range) / period
    return atr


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
        sync_reason = _timeframes_sync_reason(identity, candles_h1, candles_m15, candles_m5)
        if sync_reason is not None:
            return self._unknown(identity, f"timeframe_snapshot_mismatch_or_stale:{sync_reason}")
        h1 = _series(candles_h1, "close")
        m15 = _series(candles_m15, "close")
        m5 = _series(candles_m5, "close")
        invalid_series = [
            name for name, values in (("h1_close", h1), ("m15_close", m15), ("m5_close", m5))
            if len(values) != len(candles_h1 if name == "h1_close" else candles_m15 if name == "m15_close" else candles_m5)
            or len(values) < 60
        ]
        if invalid_series:
            return self._unknown(identity, "invalid_or_incomplete_price_series:" + ",".join(invalid_series))
        atr = _atr(candles_h1)
        if atr is None or not math.isfinite(atr) or atr <= 0:
            return self._unknown(identity, "invalid_or_incomplete_price_series:h1_atr")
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
        recent_er = _efficiency_ratio(h1[-21:])
        prior_er = _efficiency_ratio(h1[-41:-20])
        momentum_decay = bool(
            recent_er is not None and prior_er is not None
            and prior_er >= 0.30 and recent_er < prior_er * 0.55
        )
        evidence = {"efficiency_h1": er_h1, "efficiency_m15": er_m15,
                    "volatility_ratio": vol_ratio, "trend_gap": trend_gap,
                    "atr_h1": atr, "recent_efficiency_h1": recent_er or 0.0,
                    "prior_efficiency_h1": prior_er or 0.0,
                    "trend_momentum_decay": float(momentum_decay)}
        if vol_ratio >= 2.5:
            self._regime_state.pop((identity.feed_key, identity.symbol), None)
            return RegimeAssessment(identity, Regime.HIGH_VOLATILITY,
                                    min(0.99, 0.65 + (vol_ratio - 2.5) * 0.1),
                                    evidence, "realized_volatility_expansion", self.VERSION)
        trend_score = (0.45 * er_h1 + 0.30 * er_m15 +
                       0.25 * min(1.0, trend_gap / 0.002))
        if er_h1 >= 0.34 and er_m15 >= 0.28 and trend_gap >= 0.00035:
            if momentum_decay:
                return self._stabilize(RegimeAssessment(
                    identity, Regime.TRANSITION, min(0.55, 0.35 + 0.2 * min(er_h1, er_m15)),
                    evidence, "trend_momentum_decay_after_prior_directional_efficiency", self.VERSION
                ))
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
    """Multi-timeframe trend continuation using structure, pullback and breakout confirmation."""

    spec = StrategySpec("trend_following", "3.1.0", "trend",
                        frozenset({Regime.TRENDING}), ("H1", "M15", "M5"),
                        frozenset({"long", "short", "market_entry", "atr_protection",
                                   "structure_pullback", "breakout_confirmation"}))

    def evaluate(self, identity: MarketIdentity, regime: RegimeAssessment, market: Mapping[str, Any],
                 h1: Sequence[Mapping[str, Any]], m15: Sequence[Mapping[str, Any]],
                 m5: Sequence[Mapping[str, Any]]) -> StrategySignal | None:
        # Regime is a context filter, not a substitute for the strategy's own
        # directional and entry evidence.
        if regime.regime is not Regime.TRENDING or regime.confidence < 0.58:
            return None
        hclose, m15close, m5close = (_series(x, "close") for x in (h1, m15, m5))
        atr = _atr(m5)
        h1_atr = _atr(h1)
        h1_fast, h1_slow = _ema(hclose, 20), _ema(hclose, 50)
        h1_fast_prev = _ema(hclose[:-3], 20) if len(hclose) > 52 else None
        m15_fast = _ema(m15close, 20)
        m15_slow = _ema(m15close, 50)
        m15_fast_prev = _ema(m15close[:-2], 20) if len(m15close) > 52 else None
        m5_fast = _ema(m5close, 20)
        if (min(len(hclose), len(m15close), len(m5close)) < 60
                or None in (atr, h1_atr, h1_fast, h1_slow, h1_fast_prev,
                            m15_fast, m15_slow, m15_fast_prev, m5_fast)
                or atr <= 0 or h1_atr <= 0):
            return None

        point = _finite(market.get("point")) or 0.0
        spread = _finite(market.get("spread_points")) or 0.0
        if point <= 0 or not _spread_is_acceptable(market):
            return None

        last = m5[-1]
        previous = m5[-2]
        close, open_, high, low = (_finite(last.get(k)) for k in ("close", "open", "high", "low"))
        prev_high, prev_low = _finite(previous.get("high")), _finite(previous.get("low"))
        if None in (close, open_, high, low, prev_high, prev_low):
            return None

        # H1 establishes the primary trend. M15 confirms direction and positive
        # slope, but does not demand a fresh M15 breakout on every M5 entry.
        h1_gap = abs(h1_fast - h1_slow)
        h1_slope = h1_fast - h1_fast_prev
        m15_slope = m15_fast - m15_fast_prev
        long_bias = (
            h1_fast > h1_slow and h1_slope > 0
            and hclose[-1] > h1_fast and h1_gap >= 0.08 * h1_atr
            and m15_fast > m15_slow and m15_slope > 0 and m15close[-1] > m15_fast
        )
        short_bias = (
            h1_fast < h1_slow and h1_slope < 0
            and hclose[-1] < h1_fast and h1_gap >= 0.08 * h1_atr
            and m15_fast < m15_slow and m15_slope < 0 and m15close[-1] < m15_fast
        )

        # A pullback must have interacted with the M5 value area during the
        # preceding six closed candles. Entry is a fresh break of the prior
        # candle's extreme, not a wick-shape pattern on the pullback candle.
        recent = m5[-7:-1]
        recent_lows = [_finite(c.get("low")) for c in recent]
        recent_highs = [_finite(c.get("high")) for c in recent]
        if not recent or any(v is None for v in recent_lows + recent_highs):
            return None
        pullback_low, pullback_high = min(recent_lows), max(recent_highs)
        # A valid pullback should return close to value without deeply breaking it.
        touched_long = any(
            (_finite(c.get("low")) is not None)
            and m5_fast - 0.90 * atr <= _finite(c.get("low")) <= m5_fast + 0.12 * atr
            for c in recent
        )
        touched_short = any(
            (_finite(c.get("high")) is not None)
            and m5_fast - 0.12 * atr <= _finite(c.get("high")) <= m5_fast + 0.90 * atr
            for c in recent
        )

        candle_range = max(high - low, 1e-12)
        body_ratio = abs(close - open_) / candle_range
        close_location = (close - low) / candle_range
        bullish_trigger = (
            close > open_ and close > prev_high + 0.03 * atr and close > m5_fast
            and close - m5_fast <= 0.85 * atr
            and body_ratio >= 0.40 and close_location >= 0.70
        )
        bearish_trigger = (
            close < open_ and close < prev_low - 0.03 * atr and close < m5_fast
            and m5_fast - close <= 0.85 * atr
            and body_ratio >= 0.40 and close_location <= 0.30
        )

        if long_bias and touched_long and bullish_trigger:
            entry = _finite(market.get("ask")) or close
            stop = min(pullback_low - 0.10 * atr, entry - 1.0 * atr)
            direction = Direction.BUY
            risk = entry - stop
            target = entry + 2.0 * risk
        elif short_bias and touched_short and bearish_trigger:
            entry = _finite(market.get("bid")) or close
            stop = max(pullback_high + 0.10 * atr, entry + 1.0 * atr)
            direction = Direction.SELL
            risk = stop - entry
            target = entry - 2.0 * risk
        else:
            return None

        # Reject structurally oversized stops and entries whose spread consumes
        # too much of the planned risk. Never silently widen risk to force a trade.
        if (risk <= max(point * 2.0, spread * point)
                or risk > 2.25 * atr
                or (direction is Direction.BUY and (stop >= entry or target <= entry))
                or (direction is Direction.SELL and (stop <= entry or target >= entry))):
            return None

        confidence = 0.68
        confidence += min(0.10, max(0.0, h1_gap / h1_atr) * 0.04)
        confidence += 0.04 if (touched_long if direction is Direction.BUY else touched_short) else 0.0
        confidence += 0.04 if regime.confidence >= 0.75 else 0.0
        confidence = min(0.86, confidence)
        return StrategySignal(
            self.spec.strategy_id, self.spec.version, identity, direction, confidence,
            "H1 directional structure + M15 trend/slope confirmation + M5 value-area pullback and prior-extreme break",
            regime.regime, entry, stop, target, direction.value,
            {
                "atr_m5": atr, "atr_h1": h1_atr,
                "h1_ema20": h1_fast, "h1_ema50": h1_slow,
                "h1_ema20_slope": h1_slope, "m15_ema20": m15_fast,
                "m15_ema50": m15_slow, "m15_ema20_slope": m15_slope,
                "m5_ema20": m5_fast, "pullback_low": pullback_low,
                "pullback_high": pullback_high, "spread_points": spread,
                "entry_trigger": "buffered_prior_extreme_break_with_momentum_close",
                "trigger_body_ratio": body_ratio,
                "trigger_close_location": close_location,
                "max_entry_extension_atr": 0.85,
                "pullback_band_atr": 0.90,
                "risk_atr": risk / atr, "planned_reward_risk": 2.0,
            },
        )




class BreakoutStrategy:
    """Volatility-compression breakout with closed-bar acceptance and retest protection."""
    spec = StrategySpec(
        "breakout", "1.0.0", "breakout",
        frozenset({Regime.TRENDING, Regime.TRANSITION}),
        ("H1", "M15", "M5"),
        frozenset({"long", "short", "compression", "range_break", "atr_protection"}),
    )

    def evaluate(self, identity, regime, market, h1, m15, m5):
        if regime.regime not in self.spec.supported_regimes or regime.confidence < 0.45:
            return None
        closes, highs, lows = (_series(m5, k) for k in ("close", "high", "low"))
        atr = _atr(m5)
        if len(closes) < 35 or None in (atr,) or atr <= 0 or not _spread_is_acceptable(market):
            return None
        # The breakout threshold is built only from bars preceding the trigger.
        window = m5[-22:-2]
        wh = [_finite(c.get("high")) for c in window]
        wl = [_finite(c.get("low")) for c in window]
        if not window or any(v is None for v in wh + wl):
            return None
        ceiling, floor = max(wh), min(wl)
        width = ceiling - floor
        if not (1.4 * atr <= width <= 6.0 * atr):
            return None
        last = m5[-1]
        o, h, l, c = (_finite(last.get(k)) for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c) or h <= l:
            return None
        body = abs(c-o)/(h-l)
        close_pos = (c-l)/(h-l)
        pad = max(0.04*atr, 2*(_finite(market.get("point")) or 0.0))
        side = None
        if c > ceiling + pad and c > o and body >= 0.48 and close_pos >= 0.68:
            side = Direction.BUY
            entry = _finite(market.get("ask")) or c
            stop = min(ceiling - 0.18*atr, l - 0.08*atr)
            risk = entry-stop
            target = entry + 2.0*risk
        elif c < floor-pad and c < o and body >= 0.48 and close_pos <= 0.32:
            side = Direction.SELL
            entry = _finite(market.get("bid")) or c
            stop = max(floor + 0.18*atr, h + 0.08*atr)
            risk = stop-entry
            target = entry - 2.0*risk
        else:
            return None
        if risk <= 0 or risk > 2.5*atr:
            return None
        return StrategySignal(
            self.spec.strategy_id, self.spec.version, identity, side,
            min(0.84, 0.66 + 0.08*body + 0.04*regime.confidence),
            "M5 volatility compression followed by a closed-candle range acceptance breakout",
            regime.regime, entry, stop, target, side.value,
            {"atr_m5": atr, "range_high": ceiling, "range_low": floor,
             "range_width_atr": width/atr, "trigger_body_ratio": body,
             "close_location": close_pos, "planned_reward_risk": 2.0,
             "entry_trigger": "closed_bar_range_break"},
        )


class PullbackContinuationStrategy:
    """Trend continuation after a measured retracement and renewed impulse."""
    spec = StrategySpec(
        "pullback_continuation", "1.0.0", "pullback_continuation",
        frozenset({Regime.TRENDING}), ("H1", "M15", "M5"),
        frozenset({"long", "short", "trend_alignment", "pullback_reclaim", "atr_protection"}),
    )

    def evaluate(self, identity, regime, market, h1, m15, m5):
        if regime.regime is not Regime.TRENDING or regime.confidence < 0.52:
            return None
        hc, mc, c5 = (_series(x, "close") for x in (h1, m15, m5))
        atr = _atr(m5)
        hfast, hslow = _ema(hc, 20), _ema(hc, 50)
        mfast, mslow = _ema(mc, 20), _ema(mc, 50)
        fast5 = _ema(c5, 20)
        if min(len(hc),len(mc),len(c5)) < 55 or None in (atr,hfast,hslow,mfast,mslow,fast5) or atr <= 0:
            return None
        if not _spread_is_acceptable(market):
            return None
        recent=m5[-9:-2]
        if len(recent)<5:
            return None
        last,prev=m5[-1],m5[-2]
        o,h,l,c=(_finite(last.get(k)) for k in ("open","high","low","close"))
        ph,pl=(_finite(prev.get(k)) for k in ("high","low"))
        if None in (o,h,l,c,ph,pl) or h<=l:
            return None
        long_bias=hfast>hslow and mfast>mslow
        short_bias=hfast<hslow and mfast<mslow
        lows_r=[_finite(x.get("low")) for x in recent]
        highs_r=[_finite(x.get("high")) for x in recent]
        if any(x is None for x in lows_r+highs_r):
            return None
        touch_long=min(lows_r)<=fast5+0.18*atr and min(lows_r)>=fast5-1.15*atr
        touch_short=max(highs_r)>=fast5-0.18*atr and max(highs_r)<=fast5+1.15*atr
        body=abs(c-o)/(h-l)
        if long_bias and touch_long and c>o and c>ph+0.02*atr and c>fast5 and body>=0.34:
            side=Direction.BUY; entry=_finite(market.get("ask")) or c
            stop=min(min(lows_r)-0.10*atr,entry-0.85*atr); risk=entry-stop
            target=entry+2.0*risk
        elif short_bias and touch_short and c<o and c<pl-0.02*atr and c<fast5 and body>=0.34:
            side=Direction.SELL; entry=_finite(market.get("bid")) or c
            stop=max(max(highs_r)+0.10*atr,entry+0.85*atr); risk=stop-entry
            target=entry-2.0*risk
        else:
            return None
        if risk<=0 or risk>2.4*atr:
            return None
        return StrategySignal(
            self.spec.strategy_id,self.spec.version,identity,side,
            min(0.85,0.67+0.08*regime.confidence+0.05*body),
            "H1/M15 directional alignment with M5 retracement and renewed impulse",
            regime.regime,entry,stop,target,side.value,
            {"atr_m5":atr,"h1_ema20":hfast,"h1_ema50":hslow,
             "m15_ema20":mfast,"m15_ema50":mslow,"m5_ema20":fast5,
             "pullback_low":min(lows_r),"pullback_high":max(highs_r),
             "trigger_body_ratio":body,"planned_reward_risk":2.0,
             "entry_trigger":"pullback_reclaim_and_prior_bar_break"},
        )


class RangeTradingStrategy:
    """Mean-reversion only at statistically quiet, well-defined range boundaries."""
    spec = StrategySpec(
        "range_trading", "1.0.0", "range",
        frozenset({Regime.RANGING}), ("H1", "M15", "M5"),
        frozenset({"long", "short", "range_boundary", "rejection_candle", "mean_reversion"}),
    )

    def evaluate(self, identity, regime, market, h1, m15, m5):
        if regime.regime is not Regime.RANGING or regime.confidence < 0.55:
            return None
        closes, highs, lows=(_series(m5,k) for k in ("close","high","low"))
        atr=_atr(m5)
        if len(closes)<35 or atr is None or atr<=0 or not _spread_is_acceptable(market):
            return None
        prior=m5[-25:-1]
        ph=[_finite(x.get("high")) for x in prior]
        pl=[_finite(x.get("low")) for x in prior]
        if any(x is None for x in ph+pl):
            return None
        ceiling,floor=max(ph),min(pl)
        width=ceiling-floor
        if not 2.0*atr<=width<=7.0*atr:
            return None
        last=m5[-1]
        o,h,l,c=(_finite(last.get(k)) for k in ("open","high","low","close"))
        if None in (o,h,l,c) or h<=l:
            return None
        body=abs(c-o)/(h-l)
        close_pos=(c-l)/(h-l)
        # Require a sweep/rejection and a close back inside the range.
        if l<floor+0.12*width and c>floor+0.12*width and c>o and close_pos>=0.58:
            side=Direction.BUY; entry=_finite(market.get("ask")) or c
            stop=min(l-0.12*atr,floor-0.08*atr)
            target=floor+0.52*width
            risk=entry-stop; reward=target-entry
        elif h>ceiling-0.12*width and c<ceiling-0.12*width and c<o and close_pos<=0.42:
            side=Direction.SELL; entry=_finite(market.get("bid")) or c
            stop=max(h+0.12*atr,ceiling+0.08*atr)
            target=ceiling-0.52*width
            risk=stop-entry; reward=entry-target
        else:
            return None
        if risk<=0 or reward/risk<1.5 or risk>1.8*atr:
            return None
        return StrategySignal(
            self.spec.strategy_id,self.spec.version,identity,side,
            min(0.82,0.65+0.10*regime.confidence+0.05*(1-body)),
            "Quiet range boundary sweep rejected back inside; target is range interior",
            regime.regime,entry,stop,target,side.value,
            {"atr_m5":atr,"range_high":ceiling,"range_low":floor,
             "range_width_atr":width/atr,"trigger_body_ratio":body,
             "planned_reward_risk":reward/risk,"entry_trigger":"boundary_sweep_rejection"},
        )


class ReversalStrategy:
    """Confirmed failed-auction reversal; never trades an unconfirmed extreme."""
    spec = StrategySpec(
        "reversal", "1.0.0", "reversal",
        frozenset({Regime.TRANSITION}), ("H1", "M15", "M5"),
        frozenset({"long", "short", "liquidity_sweep", "failed_breakout", "reversal_confirmation"}),
    )

    def evaluate(self, identity, regime, market, h1, m15, m5):
        if regime.regime is not Regime.TRANSITION or regime.confidence < 0.38:
            return None
        closes,highs,lows=(_series(m5,k) for k in ("close","high","low"))
        atr=_atr(m5)
        if len(closes)<35 or atr is None or atr<=0 or not _spread_is_acceptable(market):
            return None
        prior=m5[-22:-2]
        ph=[_finite(x.get("high")) for x in prior]
        pl=[_finite(x.get("low")) for x in prior]
        if any(x is None for x in ph+pl):
            return None
        swing_high,swing_low=max(ph),min(pl)
        last=m5[-1]
        o,h,l,c=(_finite(last.get(k)) for k in ("open","high","low","close"))
        if None in (o,h,l,c) or h<=l:
            return None
        candle_range=h-l
        lower_wick=min(o,c)-l
        upper_wick=h-max(o,c)
        body=abs(c-o)/candle_range
        close_pos=(c-l)/candle_range
        # Price must pierce the prior extreme by a meaningful amount, then close
        # back through it with directional candle confirmation.
        if l<swing_low-0.08*atr and c>swing_low and c>o and lower_wick/candle_range>=0.30 and close_pos>=0.62:
            side=Direction.BUY; entry=_finite(market.get("ask")) or c
            stop=l-0.12*atr; risk=entry-stop; target=entry+1.8*risk
        elif h>swing_high+0.08*atr and c<swing_high and c<o and upper_wick/candle_range>=0.30 and close_pos<=0.38:
            side=Direction.SELL; entry=_finite(market.get("bid")) or c
            stop=h+0.12*atr; risk=stop-entry; target=entry-1.8*risk
        else:
            return None
        if risk<=0 or risk>2.0*atr:
            return None
        return StrategySignal(
            self.spec.strategy_id,self.spec.version,identity,side,
            min(0.80,0.62+0.12*regime.confidence+0.08*max(0.0,0.5-body)),
            "Failed auction beyond a recent swing followed by a confirmed close back through the level",
            regime.regime,entry,stop,target,side.value,
            {"atr_m5":atr,"swept_level":swing_low if side is Direction.BUY else swing_high,
             "sweep_depth_atr":((swing_low-l)/atr if side is Direction.BUY else (h-swing_high)/atr),
             "lower_wick_ratio":lower_wick/candle_range,
             "upper_wick_ratio":upper_wick/candle_range,
             "trigger_body_ratio":body,"planned_reward_risk":1.8,
             "entry_trigger":"sweep_and_close_back_inside"},
        )


class StrategyRegistry:
    """Canonical IDs prevent aliases from duplicating a strategy vote."""

    def __init__(self):
        # Each playbook owns one market condition and is independently evaluated.
        strategies = (
            TrendFollowingStrategy(),
            BreakoutStrategy(),
            PullbackContinuationStrategy(),
            RangeTradingStrategy(),
            ReversalStrategy(),
        )
        self._strategies = {strategy.spec.strategy_id: strategy for strategy in strategies}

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
        if assessment.regime in {Regime.HIGH_VOLATILITY, Regime.UNKNOWN}:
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
    """Never authorize live trading from caller-supplied market data."""

    def evaluate(self, signal: StrategySignal, market: Mapping[str, Any]) -> PromotionDecision:
        return PromotionDecision(
            False,
            "database_backed_research_approval_required_at_execution_boundary",
        )




class StrategyEngine:
    """Research-first orchestration; portfolio/risk/execution remain separate."""

    def __init__(self):
        self.registry = StrategyRegistry()
        self.classifier = MarketRegimeClassifier()
        self.selector = StrategySelector()
        self.arbitrator = SignalArbitrator()
        self.promotion_gate = ResearchPromotionGate()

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
