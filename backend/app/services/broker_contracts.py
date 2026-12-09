"""Broker-neutral contract specifications and account-scoped contract loading.

All consumers should use this normalized interface rather than querying
symbol_specs independently. Tick values are normalized to the account
currency by the broker adapter/source before being persisted.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import floor, isfinite
from typing import Mapping, Any

from sqlalchemy import text


@dataclass(frozen=True)
class BrokerIdentity:
    broker_key: str
    server_key: str
    account_number: int

    @classmethod
    def build(cls, broker: str | None, server: str | None, account_number: int):
        if int(account_number) <= 0:
            raise ValueError("account_number must be positive")
        server_key = _key(server)
        broker_key = _key(broker or server)
        return cls(broker_key, server_key, int(account_number))


@dataclass(frozen=True)
class ContractSpec:
    broker_key: str
    server_key: str
    symbol: str
    base_symbol: str
    digits: int
    point: float
    tick_size: float
    tick_value: float
    volume_min: float
    volume_max: float
    volume_step: float
    contract_size: float
    profit_currency: str = ""
    margin_currency: str = ""
    account_currency: str = ""
    calculation_mode: str = ""
    tick_value_profit: float | None = None
    tick_value_loss: float | None = None
    spread_points: int = 0
    commission_per_lot: float = 0.0
    commission_known: bool = False
    swap_long: float = 0.0
    swap_short: float = 0.0
    swap_mode: int | None = None
    swap_rollover3days: int | None = None
    server_timezone: str = ""
    margin_per_lot: float = 0.0
    margin_known: bool = False
    commission_source: str = ""
    commission_basis: str = "UNKNOWN"
    commission_sample_positions: int = 0
    commission_observed_from: Any = None
    commission_observed_to: Any = None
    stops_level_points: int = 0
    freeze_level_points: int = 0

    @classmethod
    def from_mapping(cls, row: Mapping[str, Any]) -> "ContractSpec":
        spec = cls(**{k: row[k] for k in cls.__dataclass_fields__ if k in row})
        spec.validate()
        return spec

    def validate(self) -> None:
        if not self.broker_key or not self.server_key or not self.symbol:
            raise ValueError("broker, server and exact symbol identity are required")
        for name in ("point", "tick_size", "tick_value", "volume_min", "volume_max", "volume_step", "contract_size"):
            value = float(getattr(self, name))
            if not isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be positive and finite")
        if self.volume_max < self.volume_min or self.digits < 0:
            raise ValueError("invalid contract limits")
        if self.spread_points < 0 or self.stops_level_points < 0 or self.freeze_level_points < 0:
            raise ValueError("invalid broker price limits")
        if self.commission_per_lot < 0:
            raise ValueError("commission_per_lot cannot be negative")
        if self.swap_mode is not None and not 0 <= int(self.swap_mode) <= 7:
            raise ValueError("invalid MT5 swap mode")
        if self.swap_rollover3days is not None and not 0 <= int(self.swap_rollover3days) <= 6:
            raise ValueError("invalid MT5 triple-swap weekday")
        if self.margin_known and (not isfinite(float(self.margin_per_lot)) or self.margin_per_lot <= 0):
            raise ValueError("known margin profile requires positive margin_per_lot")

    def loss_per_lot(self, stop_distance: float, *, account_currency_rate: float = 1.0) -> float:
        """Return stop loss in account currency, including round-turn commission."""
        if stop_distance <= 0 or account_currency_rate <= 0:
            raise ValueError("positive stop distance and conversion rate required")
        tick_value = self.tick_value_loss or self.tick_value
        if tick_value <= 0:
            raise ValueError("broker tick value is unavailable")
        return (float(stop_distance) / self.tick_size) * float(tick_value) * account_currency_rate + self.commission_per_lot

    def size_for_risk(
        self, equity: float, risk_pct: float, stop_distance: float,
        *, account_currency_rate: float = 1.0,
    ) -> float:
        if equity <= 0 or risk_pct <= 0:
            return 0.0
        loss = self.loss_per_lot(stop_distance, account_currency_rate=account_currency_rate)
        raw = (equity * risk_pct / 100.0) / loss
        bounded = min(raw, self.volume_max)
        steps = floor((bounded + 1e-12) / self.volume_step)
        volume = round(steps * self.volume_step, 8)
        return volume if volume + 1e-12 >= self.volume_min else 0.0

    def price_distance_for_money(self, money: float, volume: float) -> float:
        """Convert account-currency risk/profit lock into price distance."""
        tick_value = self.tick_value_loss or self.tick_value
        if money <= 0 or volume <= 0 or tick_value <= 0:
            raise ValueError("positive money, volume and tick value required")
        return money * self.tick_size / (volume * tick_value)


async def load_contract_spec(db, symbol: str, *, account_id: str) -> ContractSpec:
    """Load structural broker rules plus account-specific valuation for one symbol."""
    if not account_id:
        raise ValueError("canonical account_id is required for contract valuation")
    query = text("""
        SELECT ta.broker_key, ta.server_key, ss.symbol,
               COALESCE(NULLIF(ss.base_symbol,''),ss.symbol) AS base_symbol,
               ss.digits, ss.point, ss.tick_size,
               COALESCE(av.tick_value_loss,av.tick_value) AS tick_value,
               ss.volume_min, ss.volume_max, ss.volume_step, ss.contract_size,
               ss.profit_currency, ss.margin_currency, av.account_currency,
               ss.calculation_mode, av.tick_value_profit, av.tick_value_loss,
               ss.spread_points, av.commission_per_lot, av.commission_known,
               av.swap_long, av.swap_short, av.swap_mode, av.swap_rollover3days,
               av.server_timezone, av.margin_per_lot, av.margin_known, av.commission_source,
               av.commission_basis, av.commission_sample_positions,
               av.commission_observed_from, av.commission_observed_to,
               ss.stops_level_points, ss.freeze_level_points
        FROM trading_accounts ta
        JOIN symbol_specs ss
          ON ss.broker_key=ta.broker_key AND ss.server_key=ta.server_key
        JOIN account_symbol_valuations av
          ON av.account_id=ta.id AND av.symbol=ss.symbol
        WHERE ta.id=CAST(:account_id AS UUID) AND ss.symbol=:symbol
        LIMIT 1
    """)
    row=(await db.execute(query,{"account_id":str(account_id),"symbol":symbol})).mappings().first()
    if not row:
        raise ValueError(f"account-specific broker contract valuation not found for {account_id}/{symbol}")
    valuation_currency=str(row["account_currency"] or "").upper()
    account_currency=str((await db.execute(
        text("SELECT currency FROM trading_accounts WHERE id=CAST(:account_id AS UUID)"),
        {"account_id":str(account_id)},
    )).scalar_one_or_none() or "").upper()
    if not valuation_currency or not account_currency:
        raise ValueError("account currency has not been synchronized")
    if valuation_currency != account_currency:
        raise ValueError("contract valuation currency does not match account currency")
    return ContractSpec.from_mapping(row)


def _key(value: str | None) -> str:
    import re
    normalized = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    if not normalized:
        raise ValueError("broker/server identity cannot be empty")
    return normalized


def build_feed_key(source: str, broker_key: str, server_key: str) -> str:
    """Build a market-feed identity independently from account identity."""
    return f"{_key(source)}:{_key(broker_key)}:{_key(server_key)}"
