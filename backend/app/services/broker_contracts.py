"""Broker-neutral contract specifications and risk calculations.

All monetary sizing is based on broker-reported tick values. The service refuses
to guess a contract when tick value or currency conversion is unavailable.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import floor, isfinite
from typing import Mapping, Any


@dataclass(frozen=True)
class BrokerIdentity:
    broker_key: str
    server_key: str
    account_number: int

    @classmethod
    def build(cls, broker: str | None, server: str | None, account_number: int):
        if int(account_number) <= 0:
            raise ValueError("account_number must be positive")
        server_key = _key(server or "unknown")
        broker_key = _key(broker or server or "legacy")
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
    calculation_mode: str = ""
    tick_value_profit: float | None = None
    tick_value_loss: float | None = None
    spread_points: int = 0
    commission_per_lot: float = 0.0
    swap_long: float = 0.0
    swap_short: float = 0.0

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
        if self.volume_max < self.volume_min or self.digits < 0 or self.spread_points < 0:
            raise ValueError("invalid contract limits")
        if self.commission_per_lot < 0:
            raise ValueError("commission_per_lot cannot be negative")

    def loss_per_lot(self, stop_distance: float, *, account_currency_rate: float = 1.0) -> float:
        """Convert stop movement to account-currency loss for one lot.

        tick_value must already be expressed in account currency, or caller must
        provide a validated profit-currency -> account-currency conversion rate.
        """
        if stop_distance <= 0 or account_currency_rate <= 0:
            raise ValueError("positive stop distance and conversion rate required")
        tick_value = self.tick_value_loss or self.tick_value
        if tick_value <= 0:
            raise ValueError("broker tick value is unavailable")
        return (float(stop_distance) / self.tick_size) * float(tick_value) * account_currency_rate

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


def _key(value: str) -> str:
    import re
    normalized = re.sub(r"[^a-z0-9]+", "-", str(value).strip().lower()).strip("-")
    if not normalized:
        raise ValueError("broker/server identity cannot be empty")
    return normalized
