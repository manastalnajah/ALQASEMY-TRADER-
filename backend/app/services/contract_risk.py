"""Broker-spec-aware stop and volume calculations; fail closed on missing specs."""
from __future__ import annotations
import math


def calculate_volume_by_risk(
    *, balance: float, risk_pct: float, entry: float, stop_loss: float,
    tick_size: float, tick_value: float, volume_min: float,
    volume_max: float, volume_step: float, max_volume: float,
) -> float:
    values = (balance, risk_pct, entry, stop_loss, tick_size, tick_value,
              volume_min, volume_max, volume_step, max_volume)
    if not all(math.isfinite(float(v)) for v in values):
        return 0.0
    if balance <= 0 or risk_pct <= 0 or entry <= 0 or stop_loss <= 0:
        return 0.0
    if tick_size <= 0 or tick_value <= 0 or volume_min <= 0 or volume_max < volume_min or volume_step <= 0:
        return 0.0
    distance = abs(entry - stop_loss)
    if distance <= 0:
        return 0.0
    risk_cash = balance * risk_pct / 100.0
    loss_per_lot = (distance / tick_size) * tick_value
    if not math.isfinite(loss_per_lot) or loss_per_lot <= 0:
        return 0.0
    raw = min(risk_cash / loss_per_lot, volume_max, max_volume)
    # Never round upward: volume must not exceed the risk budget.
    steps = math.floor((raw + 1e-12) / volume_step)
    volume = steps * volume_step
    if volume + 1e-12 < volume_min:
        return 0.0
    return round(volume, 8)


def build_atr_protection(*, direction: str, entry: float, atr: float,
                         atr_multiplier: float, reward_risk: float,
                         point: float, stops_level_points: int,
                         digits: int) -> tuple[float, float]:
    if direction not in {"BUY", "SELL"}:
        return 0.0, 0.0
    if not all(math.isfinite(float(x)) for x in
               (entry, atr, atr_multiplier, reward_risk, point, stops_level_points, digits)):
        return 0.0, 0.0
    if entry <= 0 or atr <= 0 or atr_multiplier <= 0 or reward_risk <= 0 or point <= 0:
        return 0.0, 0.0
    distance = max(atr * atr_multiplier, point * max(0, stops_level_points))
    if direction == "BUY":
        sl, tp = entry - distance, entry + distance * reward_risk
    else:
        sl, tp = entry + distance, entry - distance * reward_risk
    if sl <= 0 or tp <= 0:
        return 0.0, 0.0
    return round(sl, int(digits)), round(tp, int(digits))
