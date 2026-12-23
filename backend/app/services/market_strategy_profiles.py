"""Explicit market-and-direction engine registry.

This is the isolation boundary for the staged strategy decomposition. It does
not alter live signal generation until a market has an explicitly registered
profile and directional engine. There is deliberately no symbol or side
fallback: missing configuration fails closed instead of borrowing another
market's rules.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


SUPPORTED_DIRECTIONS = frozenset({"BUY", "SELL"})


@dataclass(frozen=True)
class DirectionEngineBinding:
    symbol: str
    direction: str
    engine_id: str
    strategy_id: str
    strategy_version: str
    enabled: bool = True
    parameters: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        symbol = str(self.symbol or "").strip().upper()
        direction = str(self.direction or "").strip().upper()
        if not symbol:
            raise ValueError("market symbol is required")
        if direction not in SUPPORTED_DIRECTIONS:
            raise ValueError("direction must be BUY or SELL")
        if not str(self.engine_id or "").strip():
            raise ValueError("direction engine_id is required")
        if not str(self.strategy_id or "").strip():
            raise ValueError("strategy_id is required")
        if not str(self.strategy_version or "").strip():
            raise ValueError("strategy_version is required")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "direction", direction)
        object.__setattr__(self, "parameters", dict(self.parameters))


@dataclass(frozen=True)
class MarketStrategyProfile:
    """Versioned settings container belonging to exactly one market."""

    symbol: str
    version: str
    enabled: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        symbol = str(self.symbol or "").strip().upper()
        if not symbol:
            raise ValueError("market profile symbol is required")
        if not str(self.version or "").strip():
            raise ValueError("market profile version is required")
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(self, "metadata", dict(self.metadata))


class MarketStrategyRegistry:
    """Resolve exact (symbol, direction) bindings without cross-market fallback."""

    def __init__(self) -> None:
        self._profiles: dict[str, MarketStrategyProfile] = {}
        self._bindings: dict[tuple[str, str], DirectionEngineBinding] = {}

    def register_profile(self, profile: MarketStrategyProfile) -> None:
        if profile.symbol in self._profiles:
            raise ValueError(f"market profile already registered: {profile.symbol}")
        self._profiles[profile.symbol] = profile

    def register_engine(self, binding: DirectionEngineBinding) -> None:
        if binding.symbol not in self._profiles:
            raise ValueError(f"market profile missing: {binding.symbol}")
        key = (binding.symbol, binding.direction)
        if key in self._bindings:
            raise ValueError(f"direction engine already registered: {key}")
        self._bindings[key] = binding

    def resolve(self, symbol: str, direction: str) -> DirectionEngineBinding | None:
        key = (str(symbol or "").strip().upper(),
               str(direction or "").strip().upper())
        profile = self._profiles.get(key[0])
        binding = self._bindings.get(key)
        if profile is None or not profile.enabled or binding is None or not binding.enabled:
            return None
        return binding

    def profile(self, symbol: str) -> MarketStrategyProfile | None:
        profile = self._profiles.get(str(symbol or "").strip().upper())
        return profile if profile is not None and profile.enabled else None

    def disable_engine(self, symbol: str, direction: str) -> None:
        key = (str(symbol or "").strip().upper(),
               str(direction or "").strip().upper())
        binding = self._bindings.get(key)
        if binding is None:
            raise KeyError(f"direction engine not registered: {key}")
        self._bindings[key] = DirectionEngineBinding(
            symbol=binding.symbol,
            direction=binding.direction,
            engine_id=binding.engine_id,
            strategy_id=binding.strategy_id,
            strategy_version=binding.strategy_version,
            enabled=False,
            parameters=binding.parameters,
        )

    def bindings(self) -> tuple[DirectionEngineBinding, ...]:
        return tuple(self._bindings[key] for key in sorted(self._bindings))


def build_default_market_strategy_registry() -> MarketStrategyRegistry:
    """Build four explicit, independently switchable EURUSD/GBPUSD side engines."""
    registry = MarketStrategyRegistry()
    for symbol in ("EURUSD", "GBPUSD"):
        registry.register_profile(MarketStrategyProfile(
            symbol=symbol, version=f"{symbol.lower()}-profile/1.0.0",
        ))
        for direction in ("BUY", "SELL"):
            registry.register_engine(DirectionEngineBinding(
                symbol=symbol,
                direction=direction,
                engine_id=f"{symbol.lower()}_{direction.lower()}_open_intraday",
                strategy_id="open_intraday",
                strategy_version="1.0.0",
                parameters={
                    "entry_rule": "closed_m5_close_vs_open",
                    "atr_period": 14,
                    "stop_atr": 1.0,
                    "reward_risk": 2.0,
                },
            ))
    return registry


DEFAULT_MARKET_STRATEGY_REGISTRY = build_default_market_strategy_registry()
