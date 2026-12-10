"""Broker-digit-normalized FX pip/point conversions."""
from __future__ import annotations

import math


def pip_points_for_symbol(point: float, digits: int | None = None, symbol: str = "") -> int:
    try:
        point_value = float(point)
        digit_count = int(digits) if digits is not None else 0
    except (TypeError, ValueError, OverflowError):
        raise ValueError("valid symbol point and digits are required")
    if not math.isfinite(point_value) or point_value <= 0:
        raise ValueError("symbol point must be positive and finite")
    if digit_count in (3, 5):
        return 10
    if digit_count in (2, 4):
        return 1
    if str(symbol or "").upper().endswith("JPY"):
        return 10 if point_value < 0.01 else 1
    if math.isclose(point_value, 0.001, rel_tol=0.0, abs_tol=1e-12) or point_value <= 0.00001:
        return 10
    return 1


def spread_points_to_pips(
    spread_points: float, point: float, digits: int | None = None, symbol: str = ""
) -> float:
    try:
        spread = float(spread_points)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("spread_points must be numeric")
    if not math.isfinite(spread) or spread < 0:
        raise ValueError("spread_points must be non-negative and finite")
    return spread / pip_points_for_symbol(point, digits, symbol)


def pips_to_points(pips: float, point: float, digits: int | None = None, symbol: str = "") -> int:
    try:
        value = float(pips)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("pips must be numeric")
    if not math.isfinite(value) or value < 0:
        raise ValueError("pips must be non-negative and finite")
    return int(round(value * pip_points_for_symbol(point, digits, symbol)))
