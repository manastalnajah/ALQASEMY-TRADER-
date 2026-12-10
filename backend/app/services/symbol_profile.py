"""Preserve verified broker cost metadata when a live terminal cannot refresh it."""
from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def merge_symbol_cost_profile(incoming: dict, existing) -> dict:
    existing = existing or ()
    def old(index, default=None):
        try:
            return existing[index]
        except (IndexError, TypeError):
            return default

    if incoming.get("commission_known") is True:
        commission = max(0.0, float(incoming.get("commission_per_lot") or 0.0))
        commission_known = True
        commission_source = str(incoming.get("commission_source") or "MT5_CONFIRMED")
    else:
        commission = max(0.0, float(old(0, 0.0) or 0.0))
        commission_known = bool(old(1, False))
        commission_source = str(old(2, "UNKNOWN") or "UNKNOWN")

    margin = max(0.0, float(incoming.get("margin_per_lot") or 0.0))
    margin_known = incoming.get("margin_known") is True and margin > 0
    if not margin_known and bool(old(5, False)) and float(old(4, 0.0) or 0.0) > 0:
        margin = float(old(4))
        margin_known = True

    if incoming.get("swap_known") is True:
        swap_long = float(incoming.get("swap_long") or 0.0)
        swap_short = float(incoming.get("swap_short") or 0.0)
        swap_mode = incoming.get("swap_mode")
        rollover = incoming.get("swap_rollover3days")
    else:
        swap_long = float(old(6, 0.0) or 0.0)
        swap_short = float(old(7, 0.0) or 0.0)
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
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Invalid IANA broker timezone: {zone}") from exc
    return zone
