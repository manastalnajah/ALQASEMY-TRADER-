#!/usr/bin/env python3
"""Export broker profiles only from account-scoped MT5 evidence.

The exporter never invents missing values. It emits BLOCKED profiles until
contract, financing, commission, spread and execution-slippage evidence meets
the configured minimum sample thresholds.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text


def _finite(value: Any) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def build_profile(account: dict, symbol: str, contract: dict,
                  spread: dict, slippage: dict, *, min_spread_samples: int,
                  min_slippage_samples: int, min_commission_positions: int) -> dict:
    """Build the exact unified-audit profile schema from verified DB evidence."""
    missing: list[str] = []
    if not account.get("currency"):
        missing.append("account.currency")
    contract_fields = {
        "broker_symbol": symbol,
        "digits": contract.get("digits"),
        "point": contract.get("point"),
        "tick_size": contract.get("tick_size"),
        "tick_value_per_lot_account_currency": contract.get("tick_value_loss"),
        "contract_size": contract.get("contract_size"),
        "volume_min": contract.get("volume_min"),
        "volume_max": contract.get("volume_max"),
        "volume_step": contract.get("volume_step"),
        "stops_level_points": contract.get("stops_level_points"),
        "freeze_level_points": contract.get("freeze_level_points"),
    }
    for key, value in contract_fields.items():
        if value is None or (key not in {"broker_symbol"} and not _finite(value)):
            missing.append(f"contract.{key}")
    for key in ("point", "tick_size", "tick_value_per_lot_account_currency",
                "contract_size", "volume_min", "volume_max", "volume_step"):
        value = contract_fields[key]
        if _finite(value) and float(value) <= 0:
            missing.append(f"contract.{key}")

    spread_count = int(spread.get("sample_count") or 0)
    spread_p95 = spread.get("spread_p95")
    if spread_count < min_spread_samples or not _finite(spread_p95) or float(spread_p95 or 0) <= 0:
        missing.append("execution_costs.spread_price")
    if spread_count < min_spread_samples:
        missing.append("execution_costs.spread_sample_count")
    slip_count = int(slippage.get("sample_count") or 0)
    slip_p95 = slippage.get("adverse_slippage_p95")
    if slip_count < min_slippage_samples or not _finite(slip_p95) or float(slip_p95 or 0) < 0:
        missing.append("execution_costs.slippage_price_per_side")
    commission = contract.get("commission_per_lot")
    commission_samples = int(contract.get("commission_sample_positions") or 0)
    if (contract.get("commission_known") is not True
            or contract.get("commission_source") != "MT5_DEAL_HISTORY_ROUND_TURN"
            or contract.get("commission_basis") != "ROUND_TURN_PER_LOT"
            or commission_samples < min_commission_positions
            or not _finite(commission)):
        missing.append("execution_costs.commission_per_lot_round_turn_account_currency")
    if contract.get("margin_known") is not True or not _finite(contract.get("margin_per_lot")) or float(contract.get("margin_per_lot") or 0) <= 0:
        missing.append("contract.margin_per_lot_verified")
    for key in ("swap_long", "swap_short", "swap_mode", "swap_rollover3days", "server_timezone"):
        value = contract.get(key)
        if value is None or value == "":
            missing.append(f"execution_costs.{key}")

    swap_mode = contract.get("swap_mode")
    if swap_mode not in (0, 3):
        missing.append("execution_costs.supported_swap_mode_0_or_3")

    costs = {
        "spread_price": float(spread_p95) if _finite(spread_p95) else None,
        "spread_source": (
            f"MT5_ACCOUNT_QUOTES_P95_{spread_count}_SAMPLES"
            if spread_count >= min_spread_samples else None
        ),
        "spread_sample_count": spread_count,
        "spread_observed_from": spread.get("observed_from"),
        "spread_observed_to": spread.get("observed_to"),
        "slippage_price_per_side": float(slip_p95) if _finite(slip_p95) else None,
        "slippage_source": (
            f"MT5_EXECUTED_COMMANDS_ADVERSE_P95_{slip_count}_SAMPLES"
            if slip_count >= min_slippage_samples else None
        ),
        "slippage_sample_count": slip_count,
        "commission_per_lot_round_turn_account_currency": (
            float(commission) if _finite(commission) else None
        ),
        "commission_source": contract.get("commission_source"),
        "commission_sample_positions": commission_samples,
        "swap_long_per_lot": contract.get("swap_long"),
        "swap_short_per_lot": contract.get("swap_short"),
        "triple_swap_day": contract.get("swap_rollover3days"),
        "swap_mode": swap_mode,
        "server_timezone": contract.get("server_timezone"),
    }
    status = "VERIFIED" if not missing else "BLOCKED"
    return {
        "profile_name": f"{account.get('broker_key')} {account.get('server_key')} {symbol}",
        "broker": account.get("broker_key"),
        "server": account.get("server_key"),
        "account_number": account.get("account_number"),
        "account_currency": account.get("currency"),
        "account_snapshot_date": account.get("snapshot_at"),
        "symbol": symbol,
        "status": status,
        "evidence_policy": {
            "spread_min_samples": min_spread_samples,
            "slippage_min_samples": min_slippage_samples,
            "commission_min_complete_positions": min_commission_positions,
            "spread_statistic": "95th percentile of observed ask-bid price",
            "slippage_statistic": "95th percentile of adverse fill-price deviation from requested entry",
        },
        "contract": contract_fields | {
            "profit_currency": contract.get("profit_currency"),
            "margin_currency": contract.get("margin_currency"),
            "calculation_mode": contract.get("calculation_mode"),
            "margin_per_lot": contract.get("margin_per_lot"),
        },
        "execution_costs": costs,
        "run_policy": {
            "allow_quantitative_pnl_backtest": not missing,
            "reason": (
                "All required account-scoped broker evidence passed sample and validity gates."
                if not missing else "Broker evidence is incomplete; no generic or zero-cost values are substituted."
            ),
            "missing_or_unverified_fields": sorted(set(missing)),
        },
        "limitations": [
            "Spread is measured from sampled live MT5 quotes and summarized at p95; it is not a historical spread series.",
            "Slippage is estimated from matched executed backend commands and MT5 fill reports; unmatched/manual trades are excluded.",
            "Current contract and financing values are snapshots, not historical contract reconstructions.",
            "Swap-aware PnL still requires the simulator to support the recorded MT5 swap mode and timezone.",
        ],
    }


async def export(args) -> int:
    from database import AsyncSessionLocal

    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    _, broker_key, server_key = args.broker, args.server
    async with AsyncSessionLocal() as db:
        account = (await db.execute(text("""
            SELECT id,broker_key,server_key,account_number,currency,NOW() AS snapshot_at
            FROM trading_accounts
            WHERE broker_key=:broker AND server_key=:server AND account_number=:number
            ORDER BY is_active DESC LIMIT 1
        """), {"broker": broker_key, "server": server_key, "number": args.account_number})).mappings().first()
        if not account:
            raise SystemExit("Exact broker/server/account not found; synchronize the MT5 account first.")

        failures = 0
        backtest_costs = {}
        since = datetime.now(timezone.utc) - timedelta(days=args.lookback_days)
        for symbol in args.symbols:
            contract = (await db.execute(text("""
                SELECT ss.symbol,ss.digits,ss.point,ss.tick_size,ss.volume_min,ss.volume_max,
                       ss.volume_step,ss.stops_level_points,ss.freeze_level_points,ss.contract_size,
                       ss.profit_currency,ss.margin_currency,ss.calculation_mode,
                       av.account_currency,av.tick_value_loss,av.commission_per_lot,av.commission_known,
                       av.commission_source,av.commission_basis,av.commission_sample_positions,
                       av.swap_long,av.swap_short,av.swap_mode,av.swap_rollover3days,
                       av.server_timezone,av.margin_per_lot,av.margin_known
                FROM symbol_specs ss
                JOIN account_symbol_valuations av ON av.symbol=ss.symbol
                WHERE ss.broker_key=:broker AND ss.server_key=:server
                  AND ss.symbol=:symbol AND av.account_id=CAST(:account_id AS UUID)
            """), {"broker":broker_key,"server":server_key,"symbol":symbol,
                    "account_id":str(account["id"])})).mappings().first()
            if not contract:
                contract = {}
            elif str(contract.get("account_currency") or "").upper() != str(account.get("currency") or "").upper():
                contract = dict(contract)
                contract["tick_value_loss"] = None
            spread = (await db.execute(text("""
                SELECT COUNT(*) AS sample_count,
                       percentile_cont(0.95) WITHIN GROUP (ORDER BY spread_price) AS spread_p95,
                       MIN(quote_time) AS observed_from,MAX(quote_time) AS observed_to
                FROM broker_spread_samples
                WHERE account_id=CAST(:account_id AS UUID) AND symbol=:symbol
                  AND quote_time >= :since AND quote_time <= NOW()
            """), {"account_id":str(account["id"]),"symbol":symbol,"since":since})).mappings().first() or {}
            slippage = (await db.execute(text("""
                SELECT COUNT(*) AS sample_count,
                       percentile_cont(0.95) WITHIN GROUP (ORDER BY adverse_slippage) AS adverse_slippage_p95
                FROM (
                    SELECT GREATEST(
                        CASE WHEN UPPER(order_type)='BUY'
                             THEN fill_price-entry_price
                             WHEN UPPER(order_type)='SELL'
                             THEN entry_price-fill_price
                             ELSE ABS(fill_price-entry_price) END, 0
                    ) AS adverse_slippage
                    FROM trade_commands
                    WHERE account_id=CAST(:account_id AS UUID) AND symbol=:symbol
                      AND fill_price IS NOT NULL AND fill_price>0
                      AND entry_price IS NOT NULL AND entry_price>0
                      AND executed_volume IS NOT NULL AND executed_volume>0
                      AND UPPER(order_type) IN ('BUY','SELL')
                      AND updated_at >= :since
                ) fills
            """), {"account_id":str(account["id"]),"symbol":symbol,"since":since})).mappings().first() or {}
            profile = build_profile(dict(account),symbol,dict(contract),dict(spread),dict(slippage),
                min_spread_samples=args.min_spread_samples,
                min_slippage_samples=args.min_slippage_samples,
                min_commission_positions=args.min_commission_positions)
            filename = f"historical_broker_profile_{symbol.lower()}.pending.json"
            destination = output / filename
            destination.write_text(json.dumps(profile,ensure_ascii=False,indent=2,default=str)+"\n",encoding="utf-8")
            print(f"{symbol}: {profile['status']} -> {destination}")
            if profile["status"] != "VERIFIED":
                failures += 1
                print("  missing: " + ", ".join(profile["run_policy"]["missing_or_unverified_fields"]))
            else:
                costs = profile["execution_costs"]
                backtest_costs[symbol] = {
                    "spread_price": costs["spread_price"],
                    "slippage_price": costs["slippage_price_per_side"],
                    "commission_per_lot_round_turn": costs["commission_per_lot_round_turn_account_currency"],
                }
        if not failures and len(backtest_costs) == len(args.symbols):
            cost_file = output / f"historical_backtest_costs_{broker_key}_{server_key}_{args.account_number}.json"
            cost_file.write_text(json.dumps(backtest_costs,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
            print(f"Backtest costs: {cost_file}")
        else:
            print("No backtest cost file emitted: at least one requested symbol is still BLOCKED.")
        return 1 if failures else 0


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--broker", required=True, help="normalized broker_key from trading_accounts")
    parser.add_argument("--server", required=True, help="normalized server_key from trading_accounts")
    parser.add_argument("--account-number", required=True, type=int)
    parser.add_argument("--symbols", default="EURUSD,GBPUSD")
    parser.add_argument("--lookback-days", type=int, default=30)
    parser.add_argument("--min-spread-samples", type=int, default=1000)
    parser.add_argument("--min-slippage-samples", type=int, default=10)
    parser.add_argument("--min-commission-positions", type=int, default=3)
    parser.add_argument("--output-dir", default="config")
    args = parser.parse_args()
    if args.account_number <= 0 or args.lookback_days <= 0:
        parser.error("account number and lookback days must be positive")
    args.symbols = tuple(dict.fromkeys(x.strip() for x in args.symbols.split(",") if x.strip()))
    if not args.symbols:
        parser.error("at least one exact broker symbol is required")
    return args


if __name__ == "__main__":
    raise SystemExit(asyncio.run(export(parse_args())))
