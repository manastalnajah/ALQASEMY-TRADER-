"""Offline signal-only historical replay using repository Dukascopy data.

This diagnostic needs no broker contract profile because it does not calculate PnL,
position size, fills, commissions, or equity. It evaluates the shared weighted,
regime-aware strategy selector against historical paired BID/ASK bars.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from app.config import config as live_settings
from app.strategies.strategy_manager import manager as live_strategy_manager
from app.services.signal_decision import enabled_strategy_names
from app.services.historical_backtest import build_consensus_signals, validate_closed_bars
from app.services.repository_historical_data import aggregate_m1, load_paired_m1


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError("timestamp must include UTC offset or Z")
    return parsed.astimezone(timezone.utc)


def run_symbol(data_dir: Path, symbol: str, start: datetime, end: datetime) -> dict:
    warmup = pd.Timestamp(start - timedelta(days=45))
    finish = pd.Timestamp(end)
    m1 = load_paired_m1(data_dir, symbol, start=warmup, end=finish)
    frames = {tf: aggregate_m1(m1, tf) for tf in ("M5", "M15", "H1")}
    # Dukascopy's EURUSD/GBPUSD quote precision is used only to express observed
    # spread in quote points. This is not an MT5 contract/tick-value assumption.
    quote_point = 0.00001
    observed_spread = (m1["ask_open"] - m1["bid_open"]).astype(float)
    fallback_spread_price = float(observed_spread.median())
    signals = build_consensus_signals(
        frames["M5"].to_dict("records"),
        frames["M15"].to_dict("records"),
        frames["H1"].to_dict("records"),
        symbol,
        spread_price=fallback_spread_price,
        point=quote_point,
        max_spread_points=live_settings.max_spread_points,
        strategy_manager=live_strategy_manager,
        settings=live_settings,
        feed_key=f"dukascopy:repository:{symbol.lower()}",
        broker_key="dukascopy",
        server_key="repository",
    )
    m5 = validate_closed_bars(frames["M5"].to_dict("records"), "M5")
    mask = (m5["open_time"] >= pd.Timestamp(start)) & (m5["open_time"] < pd.Timestamp(end))
    indices = [i for i, keep in enumerate(mask) if keep]
    selected = [signals[i] for i in indices]
    spread_price = (m1["ask_open"] - m1["bid_open"]).astype(float)
    spread_points = spread_price / quote_point
    buy = sum(1 for item in selected if item and item.get("direction") == "BUY")
    sell = sum(1 for item in selected if item and item.get("direction") == "SELL")
    no_signal = len(selected) - buy - sell
    return {
        "mode": "SIGNAL_ONLY_NO_PNL",
        "symbol": symbol,
        "source": "DUKASCOPY_REPOSITORY_BID_ASK_M1",
        "period_start_utc": start.isoformat(),
        "period_end_exclusive_utc": end.isoformat(),
        "timeframes": ["M5", "M15", "H1"],
        "decision_timeframe": "M5",
        "data_counts": {
            "m1_rows": len(m1),
            "m5_bars_all": len(frames["M5"]),
            "m15_bars_all": len(frames["M15"]),
            "h1_bars_all": len(frames["H1"]),
            "m5_bars_tested": len(selected),
        },
        "consensus": {
            "buy_signals": buy,
            "sell_signals": sell,
            "no_signal_or_veto": no_signal,
            "signal_rate_pct": (buy + sell) / len(selected) * 100 if selected else 0.0,
            "policy": "regime-selected strategy playbook emits an independent candidate; strategy disagreement is not a veto; hard data, volatility and risk controls remain separate",
            "strategy_gate": {
                "implementation": "shared_live_evaluate_signal_decision",
                "enabled_strategies": list(enabled_strategy_names(live_settings)),
                "max_spread_points": live_settings.max_spread_points,
            },
        },
        "quote_point_used_for_spread_filter_only": quote_point,
        "spread_analysis": {
            "observations_m1": int(len(spread_price)),
            "mean_points": float(spread_points.mean()),
            "median_points": float(spread_points.median()),
            "p90_points": float(spread_points.quantile(0.90)),
            "p95_points": float(spread_points.quantile(0.95)),
            "p99_points": float(spread_points.quantile(0.99)),
            "max_points": float(spread_points.max()),
            "strategy_max_spread_points": live_settings.max_spread_points,
            "entry_spread_source": "observed per-bar ASK minus BID",
        },
        "limitations": [
            "No PnL, position sizing, fills, spread cost, slippage, commission, swap or equity simulation is calculated.",
            "The quote point is the Dukascopy EURUSD/GBPUSD price precision, not a target broker's MT5 SYMBOL_POINT.",
            "This diagnostic does not establish profitability; broker-specific financial replay remains blocked until verified symbol specifications and costs are available.",
            "Uses the shared live signal gate, named-strategy manager, runtime feature flags, and closed-candle strategy context."
            "Signals are evaluated using only M5/M15/H1 bars closed by each M5 decision close.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[2]
    parser.add_argument("--symbols", default="EURUSD,GBPUSD")
    parser.add_argument("--start", type=_utc, default=_utc("2025-12-01T00:00:00Z"))
    parser.add_argument("--end", type=_utc, default=_utc("2026-01-01T00:00:00Z"))
    parser.add_argument("--data-dir", type=Path, default=root / "data" / "dukascopy")
    parser.add_argument("--output-dir", type=Path, default=root / "reports" / "local_historical_backtests")
    args = parser.parse_args()
    if args.start >= args.end:
        parser.error("--start must be earlier than --end")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    errors = []
    for symbol in dict.fromkeys(x.strip().upper() for x in args.symbols.split(",") if x.strip()):
        try:
            report = run_symbol(args.data_dir, symbol, args.start, args.end)
            destination = args.output_dir / f"{symbol}_SIGNAL_ONLY_{args.start:%Y%m%d}_{args.end:%Y%m%d}.json"
            destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps({"symbol": symbol, "report": str(destination), **report["consensus"]}))
        except Exception as exc:
            errors.append((symbol, str(exc)))
            print(json.dumps({"symbol": symbol, "error": str(exc)}))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
