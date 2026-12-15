"""Pure, portfolio-independent Triple-Barrier outcomes for research candidates.

This module deliberately has no imports from the portfolio backtester, database,
runner, broker, or execution layers. It consumes immutable candidate/bar mappings
and returns one deterministic outcome record.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from typing import Mapping, Sequence

SCHEMA_VERSION = "shadow-outcome-v1"
LABELER_VERSION = "triple-barrier-m5-288-v1"
TIMEFRAME_MINUTES = 5
PRIMARY_HORIZON_BARS = 288
SENSITIVITY_HORIZONS = (144, 576)


@dataclass(frozen=True)
class ShadowCostProfile:
    profile_id: str
    profile_version: str
    tick_size: float
    tick_value_per_lot: float
    commission_per_lot_round_turn: float
    slippage_price_per_side: float

    def validate(self) -> None:
        values = (self.tick_size, self.tick_value_per_lot,
                  self.commission_per_lot_round_turn, self.slippage_price_per_side)
        if not self.profile_id or not self.profile_version:
            raise ValueError("cost profile identity is required")
        if not all(math.isfinite(float(x)) for x in values):
            raise ValueError("cost profile values must be finite")
        if self.tick_size <= 0 or self.tick_value_per_lot <= 0:
            raise ValueError("tick size and tick value must be positive")
        if self.commission_per_lot_round_turn < 0 or self.slippage_price_per_side < 0:
            raise ValueError("commission and slippage cannot be negative")


def _utc(value: object) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _candidate_id(candidate: Mapping) -> str:
    identity = {
        key: candidate.get(key) for key in (
            "feed_key", "symbol", "timeframe", "strategy_id", "strategy_version",
            "signal_time", "direction", "candidate_payload_version",
        )
    }
    if any(value is None for value in identity.values()):
        raise ValueError("candidate identity fields are required")
    raw = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(raw.encode("utf-8")).hexdigest()


def _quote(bar: Mapping, side: str, part: str, mid_fallback: bool = False) -> float:
    key = f"{side}_{part}"
    value = bar.get(key)
    if value is None and mid_fallback:
        raise ValueError("paired BID/ASK OHLC is required for shadow outcomes")
    if value is None:
        raise ValueError(f"missing {key}")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"invalid {key}")
    return result


def _pnl(direction: str, entry: float, exit_price: float, costs: ShadowCostProfile) -> tuple[float, float, float]:
    move = exit_price - entry if direction == "BUY" else entry - exit_price
    gross = move / costs.tick_size * costs.tick_value_per_lot
    commission = costs.commission_per_lot_round_turn
    net = gross - commission
    return gross, commission, net


def _evaluate_shadow_outcome(
    candidate: Mapping,
    bars: Sequence[Mapping],
    costs: ShadowCostProfile,
    *,
    horizon_bars: int = PRIMARY_HORIZON_BARS,
) -> dict:
    """Evaluate one candidate independently; bars begin with the signal bar.

    signal_time is the signal candle open_time (as recorded by
    historical_backtest.py). A valid entry is the open of the immediately
    following M5 candle. A later first candle is classified as
    ENTRY_DELAYED_BY_CLOSURE and is not simulated.
    """
    costs.validate()
    if horizon_bars < 1:
        raise ValueError("horizon_bars must be positive")
    direction = str(candidate.get("direction") or "").upper()
    if direction not in {"BUY", "SELL"}:
        raise ValueError("candidate direction must be BUY or SELL")
    signal_time = _utc(candidate["signal_time"])
    signal_open = float(candidate.get("entry_reference") or 0.0)
    stop = float(candidate.get("stop_price") or 0.0)
    target = float(candidate.get("target_price") or 0.0)
    if not all(math.isfinite(x) and x > 0 for x in (signal_open, stop, target)):
        raise ValueError("candidate entry reference, stop and target must be positive")
    if direction == "BUY" and not stop < signal_open < target:
        raise ValueError("invalid BUY barrier geometry")
    if direction == "SELL" and not target < signal_open < stop:
        raise ValueError("invalid SELL barrier geometry")

    cid = _candidate_id(candidate)
    base = {
        "schema_version": SCHEMA_VERSION, "labeler_version": LABELER_VERSION,
        "candidate_id": cid, "signal_time": signal_time.isoformat(),
        "symbol": str(candidate["symbol"]).upper(), "direction": direction,
        "selection_eligible": bool(candidate.get("selection_eligible", False)),
        "selected_for_portfolio": bool(candidate.get("selected_for_portfolio", False)),
        "executed_by_portfolio": bool(candidate.get("executed_by_portfolio", False)),
        "portfolio_not_executed_reason": candidate.get("portfolio_not_executed_reason"),
        "cost_profile_id": costs.profile_id, "cost_profile_version": costs.profile_version,
        "horizon_bars": horizon_bars, "stop_price": stop, "target_price": target,
    }

    if len(bars) < 2:
        return {**base, "status": "CENSORED_END_OF_DATA", "exit_time": None,
                "label_available_at": None, "exit_reason": "end_of_data_before_entry"}

    first = bars[1]
    first_time = _utc(first["time"])
    # historical_backtest.py supplies signal_time as the signal candle open_time.
    # Entry is the open of the immediately following M5 candle.
    signal_bar_time = _utc(bars[0]["time"])
    if signal_time != signal_bar_time:
        return {**base, "status": "INVALID", "invalid_reason": "candidate_invalid_signal_time_mismatch",
                "exit_time": None, "label_available_at": None, "exit_reason": "invalid_signal_time_mismatch"}
    expected = signal_bar_time + timedelta(minutes=TIMEFRAME_MINUTES)
    if first_time != expected:
        return {**base, "status": "ENTRY_DELAYED_BY_CLOSURE", "exit_time": None,
                "label_available_at": None, "exit_reason": "entry_not_next_m5_bar",
                "entry_delay_minutes": (first_time - expected).total_seconds() / 60.0}

    entry_side = "ask" if direction == "BUY" else "bid"
    exit_side = "bid" if direction == "BUY" else "ask"
    base["entry_time"] = first_time.isoformat()
    entry = _quote(first, entry_side, "open")
    entry += costs.slippage_price_per_side if direction == "BUY" else -costs.slippage_price_per_side
    # Preserve structural levels; a gap beyond either barrier invalidates entry.
    if (direction == "BUY" and (entry >= target or entry <= stop)) or (
        direction == "SELL" and (entry <= target or entry >= stop)
    ):
        return {**base, "status": "ENTRY_GAP_INVALIDATED", "entry_time": first_time.isoformat(),
                "entry_price": entry, "exit_time": None, "label_available_at": None,
                "exit_reason": "entry_gap_invalidated"}

    stop_hit = target_hit = False
    last_index = min(len(bars) - 1, 1 + horizon_bars - 1)
    for index in range(1, last_index + 1):
        bar = bars[index]
        stamp = _utc(bar["time"])
        # Require contiguous M5 candles after entry; a later gap is represented by
        # the next open and evaluated conservatively, not filled with synthetic bars.
        if index > 1:
            previous = _utc(bars[index - 1]["time"])
            if stamp - previous > timedelta(minutes=TIMEFRAME_MINUTES):
                open_price = _quote(bar, exit_side, "open")
                if direction == "BUY" and open_price <= stop:
                    stop_hit = True
                    exit_price = open_price - costs.slippage_price_per_side
                elif direction == "SELL" and open_price >= stop:
                    stop_hit = True
                    exit_price = open_price + costs.slippage_price_per_side
                elif direction == "BUY" and open_price >= target:
                    target_hit = True
                    exit_price = target - costs.slippage_price_per_side
                elif direction == "SELL" and open_price <= target:
                    target_hit = True
                    exit_price = target + costs.slippage_price_per_side
                else:
                    # Gap with no barrier crossing: continue from the observed bar.
                    exit_price = None
                if stop_hit or target_hit:
                    reason = "stop_loss" if stop_hit else "take_profit"
                    return _completed(base, direction, entry, exit_price, reason, stamp, costs, index)

        low = _quote(bar, exit_side, "low")
        high = _quote(bar, exit_side, "high")
        stop_hit = low <= stop if direction == "BUY" else high >= stop
        target_hit = high >= target if direction == "BUY" else low <= target
        if stop_hit or target_hit:
            # Conservative OHLC ambiguity rule: stop wins when both are touched.
            reason = "stop_loss" if stop_hit else "take_profit"
            fill = stop if stop_hit else target
            if stop_hit:
                open_price = _quote(bar, exit_side, "open")
                if (direction == "BUY" and open_price <= stop) or (direction == "SELL" and open_price >= stop):
                    fill = open_price
            fill += -costs.slippage_price_per_side if direction == "BUY" else costs.slippage_price_per_side
            result = _completed(base, direction, entry, fill, reason, stamp, costs, index)
            result["intrabar_ambiguous"] = bool(stop_hit and target_hit)
            return result

    if len(bars) <= horizon_bars:
        return {**base, "status": "CENSORED_END_OF_DATA", "entry_time": first_time.isoformat(),
                "entry_price": entry, "exit_time": None, "label_available_at": None,
                "exit_reason": "end_of_data_before_barrier"}

    exit_bar = bars[last_index]
    stamp = _utc(exit_bar["time"])
    close = _quote(exit_bar, exit_side, "close")
    close += -costs.slippage_price_per_side if direction == "BUY" else costs.slippage_price_per_side
    return _completed(base, direction, entry, close, "time", stamp, costs, horizon_bars)


def _completed(base: Mapping, direction: str, entry: float, exit_price: float,
               reason: str, stamp: datetime, costs: ShadowCostProfile, bars_held: int) -> dict:
    gross, commission, net = _pnl(direction, entry, exit_price, costs)
    risk_currency_per_lot = abs(entry - float(base.get("stop_price", entry))) / costs.tick_size * costs.tick_value_per_lot
    return {**base, "status": reason.upper(), "entry_time": base.get("entry_time"),
            "entry_price": entry, "exit_time": stamp.isoformat(),
            "label_available_at": stamp.isoformat(), "exit_price": exit_price,
            "exit_reason": reason, "bars_held": bars_held,
            "target_price": base.get("target_price"), "intrabar_ambiguous": False,
            "gross_pnl_per_lot": gross, "commission_per_lot": commission,
            "slippage_price_per_side": costs.slippage_price_per_side,
            "net_pnl_per_lot": net,
            "risk_currency_per_lot": risk_currency_per_lot,
            "net_r": net / risk_currency_per_lot if risk_currency_per_lot > 0 else None}



def _invalid_candidate_id(candidate: Mapping) -> str | None:
    try:
        return _candidate_id(candidate)
    except Exception:
        available = {key: candidate.get(key) for key in (
            "feed_key", "symbol", "timeframe", "strategy_id", "strategy_version",
            "signal_time", "direction", "candidate_payload_version",
        ) if candidate.get(key) is not None}
        if not available:
            return None
        raw = json.dumps(available, sort_keys=True, separators=(",", ":"), default=str)
        return sha256(raw.encode("utf-8")).hexdigest()


def evaluate_shadow_outcome(
    candidate: Mapping,
    bars: Sequence[Mapping],
    costs: ShadowCostProfile,
    *,
    horizon_bars: int = PRIMARY_HORIZON_BARS,
) -> dict:
    """Return a deterministic outcome; malformed candidate/data becomes INVALID."""
    try:
        return _evaluate_shadow_outcome(candidate, bars, costs, horizon_bars=horizon_bars)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        reason = str(exc).strip().replace(" ", "_") or "unknown"
        try:
            signal_time = _utc(candidate.get("signal_time")).isoformat()
        except Exception:
            signal_time = None
        return {
            "schema_version": SCHEMA_VERSION,
            "labeler_version": LABELER_VERSION,
            "candidate_id": _invalid_candidate_id(candidate),
            "signal_time": signal_time,
            "symbol": str(candidate.get("symbol") or "").upper() or None,
            "direction": str(candidate.get("direction") or "").upper() or None,
            "status": "INVALID",
            "invalid_reason": f"candidate_invalid_{reason}",
            "exit_reason": f"candidate_invalid_{reason}",
            "exit_time": None,
            "label_available_at": None,
            "target_price": candidate.get("target_price"),
            "intrabar_ambiguous": False,
            "selection_eligible": bool(candidate.get("selection_eligible", False)),
            "selected_for_portfolio": bool(candidate.get("selected_for_portfolio", False)),
            "executed_by_portfolio": bool(candidate.get("executed_by_portfolio", False)),
            "portfolio_not_executed_reason": candidate.get("portfolio_not_executed_reason"),
        }
