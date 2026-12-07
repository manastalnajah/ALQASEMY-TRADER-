"""Unanimous voting across explicitly enabled named strategies."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Mapping


@dataclass(frozen=True)
class NamedStrategyConsensus:
    approved: bool
    direction: str
    order_type: str | None
    reason: str
    results: dict[str, dict[str, Any]]


def _result_direction(raw: Any) -> tuple[str, str | None, dict[str, Any]]:
    if isinstance(raw, str):
        payload = {"decision": raw}
    elif isinstance(raw, Mapping):
        payload = dict(raw)
    else:
        return "HOLD", None, {}

    value = str(payload.get("decision") or payload.get("signal") or "HOLD").strip().upper()
    if value in {"BUY", "SELL"}:
        return value, None, payload
    if value in {"BUY_LIMIT", "BUY_STOP"}:
        return "BUY", value, payload
    if value in {"SELL_LIMIT", "SELL_STOP"}:
        return "SELL", value, payload
    return "HOLD", None, payload


def evaluate_named_strategy_consensus(manager: Any, market_data: dict,
                                      enabled_strategies: tuple[str, ...] | list[str]) -> NamedStrategyConsensus:
    """Run every configured strategy; missing, HOLD, or conflicting votes veto."""
    names = tuple(dict.fromkeys(str(name).strip().lower() for name in enabled_strategies if str(name).strip()))
    if not names:
        return NamedStrategyConsensus(False, "HOLD", None, "no_enabled_strategies", {})

    results: dict[str, dict[str, Any]] = {}
    directions: set[str] = set()
    order_types: set[str] = set()
    first_veto: str | None = None

    # Evaluate every explicitly enabled strategy so diagnostics can identify all
    # simultaneous vetoes. Approval remains fail-closed and unanimous.
    for name in names:
        try:
            raw = manager.execute(name, market_data)
            direction, order_type, payload = _result_direction(raw)
        except Exception as exc:
            direction, order_type = "HOLD", None
            payload = {"decision": "HOLD", "error": f"{type(exc).__name__}: {exc}"}
            if first_veto is None:
                first_veto = f"strategy_error:{name}:{type(exc).__name__}"

        results[name] = payload
        if direction == "HOLD":
            if first_veto is None:
                first_veto = f"strategy_veto:{name}"
            continue
        directions.add(direction)
        if order_type:
            order_types.add(order_type)

    if first_veto is not None:
        return NamedStrategyConsensus(False, "HOLD", None, first_veto, results)
    if len(directions) != 1:
        return NamedStrategyConsensus(False, "HOLD", None, "strategy_direction_conflict", results)
    if len(order_types) > 1:
        return NamedStrategyConsensus(False, "HOLD", None, "strategy_order_type_conflict", results)

    direction = next(iter(directions))
    # Validate any strategy-supplied protective geometry before forwarding it.
    for name, payload in results.items():
        for key in ("entry_price", "sl", "tp"):
            if key in payload:
                try:
                    value = float(payload[key])
                except (TypeError, ValueError):
                    return NamedStrategyConsensus(False, "HOLD", None, f"invalid_{key}:{name}", results)
                if not isfinite(value) or value <= 0:
                    return NamedStrategyConsensus(False, "HOLD", None, f"invalid_{key}:{name}", results)

    return NamedStrategyConsensus(True, direction, next(iter(order_types), None),
                                  "unanimous_named_strategies", results)
