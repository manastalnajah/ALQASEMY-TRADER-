"""Run isolated per-symbol historical reports from the configured PostgreSQL DB.

Example:
  python scripts/run_historical_backtest.py \
    --symbols EURUSD,GBPUSD --start 2021-01-01T00:00:00Z \
    --end 2026-01-01T00:00:00Z --costs-json broker_costs.json

broker_costs.json must contain separate spread_price, slippage_price, and
commission_per_lot_round_turn values for each symbol. Price costs are in price
units; commission is account currency per lot. Never reuse one symbol's costs
for another symbol.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
from datetime import datetime
from pathlib import Path

from app.services.historical_backtest import run_symbol_historical_report
from app.services.portfolio_research import build_portfolio_research_report
from app.services.research_artifact_store import (
    persist_symbol_research_reports, persist_portfolio_research_report,
)


def _utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError("timestamps must include a UTC offset or Z")
    return parsed


def _json_safe(value):
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def parse_args():
    parser = argparse.ArgumentParser(description="Generate per-symbol M5 historical backtest reports")
    parser.add_argument("--symbols", required=True, help="Comma-separated broker symbol names")
    parser.add_argument("--broker-key", required=True)
    parser.add_argument("--server-key", required=True)
    parser.add_argument("--feed-key", required=True)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--start", required=True, type=_utc_datetime, help="Inclusive ISO-8601 start timestamp")
    parser.add_argument("--end", required=True, type=_utc_datetime, help="Exclusive ISO-8601 end timestamp")
    parser.add_argument("--costs-json", required=True, type=Path,
                        help="JSON mapping each broker symbol to its own spread/slippage/commission")
    parser.add_argument("--initial-balance", type=float, default=10000.0)
    parser.add_argument("--risk-pct", type=float, default=0.5)
    parser.add_argument("--train-size", type=int, default=2000)
    parser.add_argument("--test-size", type=int, default=500)
    parser.add_argument("--output-dir", default="reports/historical_backtests")
    args = parser.parse_args()
    if args.start >= args.end:
        parser.error("--start must be earlier than --end")
    if args.initial_balance <= 0 or args.risk_pct <= 0:
        parser.error("initial balance and risk percentage must be positive")
    if args.train_size <= 0 or args.test_size <= 0:
        parser.error("walk-forward train/test sizes must be positive")
    args.symbols = tuple(dict.fromkeys(s.strip().upper() for s in args.symbols.split(",") if s.strip()))
    if not args.symbols:
        parser.error("at least one symbol is required")
    return args


async def main():
    args = parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        costs_by_symbol = json.loads(args.costs_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Cannot read --costs-json: {exc}")
    if not isinstance(costs_by_symbol, dict):
        raise SystemExit("--costs-json must contain a JSON object keyed by symbol")
    required_costs = {"spread_price", "slippage_price", "commission_per_lot_round_turn"}
    normalized_costs = {str(k).upper(): v for k, v in costs_by_symbol.items()}
    for symbol in args.symbols:
        symbol_costs = normalized_costs.get(symbol)
        if not isinstance(symbol_costs, dict) or not required_costs.issubset(symbol_costs):
            raise SystemExit(f"Missing per-symbol costs for {symbol}: {sorted(required_costs)}")
        for key in required_costs:
            try:
                value = float(symbol_costs[key])
            except (TypeError, ValueError):
                raise SystemExit(f"Invalid {key} for {symbol}")
            if not math.isfinite(value) or value < 0:
                raise SystemExit(f"{key} for {symbol} must be finite and non-negative")
            symbol_costs[key] = value
    from database import AsyncSessionLocal
    failures = []
    symbol_reports = {}
    async with AsyncSessionLocal() as db:
        for symbol in args.symbols:
            try:
                report = await run_symbol_historical_report(
                    db,
                    symbol=symbol,
                    broker_key=args.broker_key, server_key=args.server_key, feed_key=args.feed_key,
                    account_id=args.account_id,
                    start=args.start,
                    end=args.end,
                    costs=normalized_costs[symbol],
                    initial_balance=args.initial_balance,
                    risk_pct=args.risk_pct,
                    train_size=args.train_size,
                    test_size=args.test_size,
                )
                destination = output_dir / f"{args.broker_key}_{args.server_key}_{args.feed_key}_{symbol}_M5_{args.start:%Y%m%d}_{args.end:%Y%m%d}.json"
                destination.write_text(
                    json.dumps(_json_safe(report), ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8",
                )
                symbol_reports[symbol] = report
                research_ids = await persist_symbol_research_reports(
                    db, account_id=args.account_id, broker_key=args.broker_key,
                    server_key=args.server_key, feed_key=args.feed_key, report=report,
                )
                await db.commit()
                print(f"[OK] {symbol}: {destination} | strategy research artifacts={len(research_ids)}")
                print(json.dumps(_json_safe(report["full_period"]["metrics"]), ensure_ascii=False))
            except Exception as exc:
                await db.rollback()
                failures.append((symbol, str(exc)))
                print(f"[FAILED] {symbol}: {exc}")

        if symbol_reports and not failures:
            portfolio = build_portfolio_research_report(symbol_reports, args.initial_balance)
            portfolio_id = await persist_portfolio_research_report(
                db, account_id=args.account_id, broker_key=args.broker_key,
                server_key=args.server_key, feed_key=args.feed_key, report=portfolio,
                period_start=args.start.isoformat(), period_end=args.end.isoformat(),
            )
            portfolio_path = output_dir / (
                f"{args.broker_key}_{args.server_key}_{args.feed_key}_PORTFOLIO_M5_"
                f"{args.start:%Y%m%d}_{args.end:%Y%m%d}.json"
            )
            portfolio_path.write_text(
                json.dumps(_json_safe({**portfolio, "research_artifact_id": portfolio_id}),
                           ensure_ascii=False, indent=2, default=str),
                encoding="utf-8",
            )
            print(f"[OK] PORTFOLIO: {portfolio_path} | artifact={portfolio_id}")
        await db.commit()
    if failures:
        for symbol, reason in failures:
            print(f"[REPORT ERROR] {symbol}: {reason}")
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
