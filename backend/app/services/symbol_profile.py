"""Preserve verified broker cost metadata when a live terminal cannot refresh it."""
from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import math


def _finite_number(value, field: str, default: float = 0.0, nonnegative: bool = False) -> float:
    try:
        number = default if value is None else float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid broker profile value: {field}") from exc
    if not math.isfinite(number) or (nonnegative and number < 0):
        raise ValueError(f"Invalid broker profile value: {field}")
    return number


def merge_symbol_cost_profile(incoming: dict, existing) -> dict:
    existing = existing or ()
    def old(index, default=None):
        try:
            return existing[index]
        except (IndexError, TypeError):
            return default

    if incoming.get("commission_known") is True:
        commission = _finite_number(incoming.get("commission_per_lot"), "commission_per_lot", nonnegative=True)
        commission_known = True
        commission_source = str(incoming.get("commission_source") or "MT5_CONFIRMED")
    else:
        commission = _finite_number(old(0, 0.0), "existing commission_per_lot", nonnegative=True)
        commission_known = bool(old(1, False))
        commission_source = str(old(2, "UNKNOWN") or "UNKNOWN")

    margin = _finite_number(incoming.get("margin_per_lot"), "margin_per_lot", nonnegative=True)
    margin_known = incoming.get("margin_known") is True and margin > 0
    if not margin_known and bool(old(5, False)) and _finite_number(
        old(4, 0.0), "existing margin_per_lot", nonnegative=True
    ) > 0:
        margin = _finite_number(old(4), "existing margin_per_lot", nonnegative=True)
        margin_known = True

    if incoming.get("swap_known") is True:
        swap_long = _finite_number(incoming.get("swap_long"), "swap_long")
        swap_short = _finite_number(incoming.get("swap_short"), "swap_short")
        swap_mode = incoming.get("swap_mode")
        rollover = incoming.get("swap_rollover3days")
    else:
        swap_long = _finite_number(old(6, 0.0), "existing swap_long")
        swap_short = _finite_number(old(7, 0.0), "existing swap_short")
        swap_mode = old(8)
        rollover = old(9)

    server_timezone = str(incoming.get("server_timezone") or "").strip()
    if not server_timezone:
        server_timezone = str(old(3, "") or "").strip()

    return {
        "commission_per_lot": commission,
        "commission_known": commission_known,
        "commission_source": commission_source,
        "margin_per_lot": margin,
        "margin_known": margin_known,
        "swap_long": swap_long,
        "swap_short": swap_short,
        "swap_mode": swap_mode,
        "swap_rollover3days": rollover,
        "server_timezone": server_timezone,
    }



def validate_iana_timezone(value: str | None) -> str:
    """Validate an optional IANA timezone identifier before persisting broker metadata."""
    zone = str(value or "").strip()
    if not zone:
        return ""
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Invalid IANA broker timezone: {zone}") from exc
    return zone
