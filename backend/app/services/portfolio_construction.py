"""Account-wide candidate selection before per-symbol execution."""
from __future__ import annotations

from collections import defaultdict
from math import isfinite
import re
from typing import Any, Mapping, Sequence

from app.services.contract_risk import calculate_volume_by_risk


def _currency_pair(symbol: str) -> tuple[str, str] | None:
    # Accept common broker suffix/prefix variants such as EURUSD.a or mEURUSD.
    currency_codes = {
        "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZ", "NZD",
        "NOK", "SEK", "DKK", "PLN", "CZK", "HUF", "TRY", "MXN", "ZAR",
        "SGD", "HKD", "CNH", "CNY", "XAU", "XAG",
    }
    runs = re.findall(r"[A-Z]+", str(symbol).upper())
    for run in runs:
        for index in range(max(0, len(run) - 5)):
            code = run[index:index + 6]
            if code[:3] in currency_codes and code[3:] in currency_codes:
                return code[:3], code[3:]
    return None


def construct_account_portfolio(
    candidates: Sequence[Mapping[str, Any]], *,
    risk_per_trade_pct: float,
    max_portfolio_risk_pct: float,
    max_currency_exposure_pct: float,
    max_new_positions: int = 1,
    existing_positions: Sequence[Mapping[str, Any]] = (),
    existing_risk_unknown: bool = False,
) -> dict[str, Any]:
    """Admit a deterministic, risk-bounded set of distinct-symbol candidates.

    FX base/quote exposure is accumulated by currency. Non-FX symbols still
    consume total account risk but do not receive fabricated currency labels.
    """
    if not candidates:
        return {"approved": False, "accepted": [], "rejected": [], "reason": "no_candidates"}
    limits = (risk_per_trade_pct, max_portfolio_risk_pct, max_currency_exposure_pct)
    if (not all(isfinite(float(value)) for value in limits)
            or min(limits) <= 0 or max_new_positions < 0):
        return {"approved": False, "accepted": [], "rejected": list(candidates),
                "reason": "invalid_portfolio_risk_limits"}

    unique: dict[str, Mapping[str, Any]] = {}
    rejected = []
    for candidate in candidates:
        market = candidate.get("market_data") or {}
        symbol = str(market.get("symbol") or "").upper()
        if not symbol or symbol in unique:
            rejected.append({"symbol": symbol, "reason": "duplicate_or_missing_symbol"})
            continue
        unique[symbol] = candidate

    def _candidate_rank(item):
        try:
            score = float(item.get("candidate_score", 0.0) or 0.0)
            confidence = float(item.get("confidence", 0.0) or 0.0)
        except (TypeError, ValueError, OverflowError):
            score, confidence = float("-inf"), float("-inf")
        if not isfinite(score):
            score = float("-inf")
        if not isfinite(confidence):
            confidence = float("-inf")
        symbol = str((item.get("market_data") or {}).get("symbol") or "").upper()
        return (-score, -confidence, symbol)

    # Rank candidates by the shared decision-layer quality score. If capacity
    # is smaller than the candidate set, admit the strongest candidate rather
    # than rejecting every symbol in the account cycle.
    ranked = sorted(unique.values(), key=_candidate_rank)
    accepted = []
    currency_risk: dict[str, float] = defaultdict(float)
    total_risk_pct = 0.0
    for position in existing_positions:
        symbol = str(position.get("symbol") or "").upper()
        direction = str(position.get("direction") or "").upper()
        raw_risk_pct = position.get("risk_pct")
        try:
            risk_pct = float(raw_risk_pct)
        except (TypeError, ValueError, OverflowError):
            existing_risk_unknown = True
            continue
        if (not isfinite(risk_pct) or risk_pct < 0
                or direction not in {"BUY", "SELL"}):
            existing_risk_unknown = True
            continue
        total_risk_pct += risk_pct
        pair = _currency_pair(symbol)
        if pair:
            base, quote = pair
            sign = 1.0 if direction == "BUY" else -1.0
            currency_risk[base] += sign * risk_pct
            currency_risk[quote] -= sign * risk_pct
    if existing_risk_unknown:
        return {
            "approved": False, "accepted": [],
            "rejected": [{"reason": "existing_position_risk_unknown"}],
            "total_planned_risk_pct": total_risk_pct,
            "currency_exposure_pct": dict(currency_risk),
            "reason": "existing_position_risk_unknown",
        }
    if total_risk_pct >= max_portfolio_risk_pct:
        return {
            "approved": False, "accepted": [],
            "rejected": [{"reason": "existing_portfolio_risk_budget_exhausted"}],
            "total_planned_risk_pct": total_risk_pct,
            "currency_exposure_pct": dict(currency_risk),
            "reason": "existing_portfolio_risk_budget_exhausted",
        }

    for candidate in ranked:
        if len(accepted) >= max_new_positions:
            market = candidate.get("market_data") or {}
            rejected.append({"symbol": str(market.get("symbol") or "").upper(),
                             "reason": "account_position_capacity_exhausted"})
            continue
        market = candidate.get("market_data") or {}
        symbol = str(market.get("symbol") or "").upper()
        direction = str(candidate.get("direction") or "").upper()
        try:
            entry = float(candidate.get("entry_reference") or 0.0)
            stop = float(candidate.get("risk_stop_reference") or candidate.get("invalidation_reference") or 0.0)
            equity = float(market.get("equity") or market.get("balance") or 0.0)
            tick_size = float(market.get("tick_size") or 0.0)
            tick_value = float(market.get("tick_value_loss") or market.get("tick_value") or 0.0)
        except (TypeError, ValueError, OverflowError):
            rejected.append({"symbol": symbol, "reason": "candidate_contract_or_risk_sizing_invalid"})
            continue
        if (direction not in {"BUY", "SELL"}
                or not all(isfinite(value) for value in (entry, stop, equity, tick_size, tick_value))
                or equity <= 0 or entry <= 0 or stop <= 0 or tick_size <= 0 or tick_value <= 0
                or (direction == "BUY" and stop >= entry)
                or (direction == "SELL" and stop <= entry)):
            rejected.append({"symbol": symbol, "reason": "candidate_contract_or_risk_sizing_invalid"})
            continue
        volume = calculate_volume_by_risk(
            balance=equity, risk_pct=risk_per_trade_pct, entry=entry,
            stop_loss=stop, tick_size=tick_size, tick_value=tick_value,
            volume_min=float(market.get("volume_min") or 0.0),
            volume_max=float(market.get("volume_max") or 0.0),
            volume_step=float(market.get("volume_step") or 0.0),
            max_volume=float(market.get("max_symbol_exposure_lots") or market.get("volume_max") or 0.0),
        )
        if volume <= 0:
            rejected.append({"symbol": symbol, "reason": "candidate_contract_or_risk_sizing_invalid"})
            continue
        if market.get("commission_known") is not True:
            rejected.append({"symbol": symbol, "reason": "candidate_commission_profile_missing"})
            continue
        commission = float(market.get("commission_per_lot") or 0.0)
        if not isfinite(commission) or commission < 0:
            rejected.append({"symbol": symbol, "reason": "candidate_commission_invalid"})
            continue
        volume_step = float(market.get("volume_step") or 0.0)
        volume_min = float(market.get("volume_min") or 0.0)
        loss_per_lot = abs(entry - stop) / tick_size * tick_value + commission
        risk_budget = equity * risk_per_trade_pct / 100.0
        while volume > 0 and loss_per_lot * volume > risk_budget + 1e-9:
            volume = round(volume - volume_step, 8)
        if volume < volume_min:
            rejected.append({"symbol": symbol, "reason": "commission_adjusted_risk_below_minimum_lot"})
            continue
        cash_risk = round(loss_per_lot * volume, 8)
        risk_pct = min(risk_per_trade_pct, cash_risk / equity * 100.0)
        if total_risk_pct + risk_pct > max_portfolio_risk_pct + 1e-9:
            return {
                "approved": False, "accepted": [],
                "rejected": rejected + [{
                    "symbol": symbol, "reason": "account_portfolio_risk_budget_exceeded",
                    "planned_risk_pct": risk_pct,
                }],
                "total_planned_risk_pct": total_risk_pct + risk_pct,
                "currency_exposure_pct": dict(currency_risk),
                "reason": "account_portfolio_risk_budget_exceeded",
            }

        pair = _currency_pair(symbol)
        proposed = {}
        if pair:
            base, quote = pair
            sign = 1.0 if direction == "BUY" else -1.0
            proposed[base] = sign * risk_pct
            proposed[quote] = -sign * risk_pct
        breached = next((currency for currency, amount in proposed.items()
                         if abs(currency_risk[currency] + amount) > max_currency_exposure_pct + 1e-9), None)
        if breached:
            return {
                "approved": False, "accepted": [],
                "rejected": rejected + [{
                    "symbol": symbol, "reason": "currency_concentration_limit",
                    "currency": breached,
                }],
                "total_planned_risk_pct": total_risk_pct + risk_pct,
                "currency_exposure_pct": dict(currency_risk),
                "reason": "currency_concentration_limit",
            }

        total_risk_pct += risk_pct
        for currency, amount in proposed.items():
            currency_risk[currency] += amount
        accepted.append({
            **dict(candidate),
            "estimated_lot": volume,
            "estimated_risk_cash": cash_risk,
            "estimated_risk_pct": risk_pct,
            "currency_exposure_after": dict(currency_risk),
        })

    return {
        "approved": bool(accepted),
        "accepted": accepted,
        "rejected": rejected,
        "total_planned_risk_pct": total_risk_pct,
        "currency_exposure_pct": dict(currency_risk),
        "reason": "account_portfolio_candidates_selected" if accepted else "all_candidates_rejected",
    }
