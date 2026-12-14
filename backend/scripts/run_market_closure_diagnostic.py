from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from scripts import run_repository_historical_backtest as runner

logging.basicConfig(level=logging.WARNING)
logging.getLogger().setLevel(logging.WARNING)

START = datetime(2020, 1, 1, tzinfo=timezone.utc)
END = datetime(2026, 1, 1, tzinfo=timezone.utc)
EXPECTED = {
    ("EURUSD", "low"): (72, 0.5998606755336003, -14.21831651930956, -10.237187893902956, 10.237187893902956),
    ("EURUSD", "base"): (69, 0.5775, -14.8067, -10.2166, 10.2166),
    ("EURUSD", "high"): (44, 0.3796, -23.0426, -10.1388, 10.1388),
    ("GBPUSD", "low"): (121, 0.7553, -8.2036, -9.9264, 10.2360),
    ("GBPUSD", "base"): (117, 0.7471, -8.3368, -9.7541, 10.0067),
    ("GBPUSD", "high"): (68, 0.5912, -14.5039, -9.8627, 10.0112),
}
EXPECTED_BARS = {"EURUSD": (530388, 79920, 450468), "GBPUSD": (530091, 79656, 450435)}
COSTS = {
    "low": (0.00001, 5.0),
    "base": (0.00002, 7.0),
    "high": (0.00004, 10.0),
}
NY = ZoneInfo("America/New_York")


def closure_mask(times: pd.Series) -> pd.Series:
    local = pd.to_datetime(times, utc=True).dt.tz_convert(NY)
    weekday = local.dt.weekday
    minute = local.dt.hour * 60 + local.dt.minute
    return ((weekday == 4) & (minute >= 17 * 60)) | (weekday == 5) | ((weekday == 6) & (minute < 17 * 60))


def signal_row(signal: dict, strategy: str) -> dict:
    return {
        "strategy": strategy,
        "signal_time": str(signal.get("signal_time") or signal.get("timestamp") or signal.get("time") or ""),
        "direction": str(signal.get("direction") or signal.get("side") or ""),
        "score": signal.get("heuristic_score", signal.get("score")),
        "selection_eligible": signal.get("selection_eligible"),
        "selected_for_portfolio": signal.get("selected_for_portfolio"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True, choices=("EURUSD", "GBPUSD"))
    parser.add_argument("--cost", required=True, choices=("low", "base", "high"))
    parser.add_argument("--mode", required=True, choices=("baseline", "filtered"))
    parser.add_argument("--output", default="closure-result")
    args = parser.parse_args()

    symbol, cost = args.symbol, args.cost
    slippage, commission = COSTS[cost]
    spread = 0.00004 if symbol == "EURUSD" else 0.00010
    profile = {
        "symbols": {
            symbol: {
                "point": 0.00001, "tick_size": 0.00001, "tick_value_per_lot": 1.0,
                "volume_min": 0.01, "volume_max": 500.0, "volume_step": 0.01,
                "max_volume": 2.0, "slippage_price_per_side": slippage,
                "commission_per_lot_round_turn": commission, "spread_price": spread,
                "scenario_name": f"synthetic_{cost}_cost",
            }
        }
    }
    with tempfile.TemporaryDirectory() as tmp:
        profile_path = Path(tmp) / "profile.json"
        profile_path.write_text(json.dumps(profile), encoding="utf-8")
        original_loader = runner.load_paired_m1
        original_builder = runner.build_strategy_signals
        captured = {}

        def patched_loader(*a, **kw):
            frame = original_loader(*a, **kw)
            if args.mode == "filtered":
                keep = ~closure_mask(frame["open_time"])
                frame = frame.loc[keep].reset_index(drop=True)
            captured["m1_rows"] = int(len(frame))
            return frame

        def patched_builder(*a, **kw):
            result = original_builder(*a, **kw)
            captured["signals"] = [
                signal_row(signal, strategy)
                for strategy, values in result.items()
                for signal in values if signal is not None
            ]
            return result

        runner.load_paired_m1 = patched_loader
        runner.build_strategy_signals = patched_builder
        report = runner.run_local_symbol_report(
            data_dir=ROOT / "data" / "dukascopy", symbol=symbol,
            start=START, end=END,
            profile=runner._load_profile(profile_path, (symbol,))[symbol],
            initial_balance=10000.0, risk_pct=0.5, train_size=2000, test_size=500,
            daily_loss_limit_pct=3.0, max_drawdown_pct=10.0,
        )
        runner.load_paired_m1 = original_loader
        runner.build_strategy_signals = original_builder

    data = report["data"]
    baseline_bars, excluded_bars, filtered_bars = EXPECTED_BARS[symbol]
    if args.mode == "baseline":
        if data["m5_bars"] != baseline_bars:
            raise SystemExit(f"BASELINE M5 mismatch: expected {baseline_bars}, got {data['m5_bars']}")
        expected = EXPECTED[(symbol, cost)]
        metrics = report["full_period"]["metrics"]
        actual = (
            int(metrics["trade_count"]), float(metrics["profit_factor"]),
            float(metrics["expectancy"]), float(metrics["return_pct"]),
            float(metrics["max_drawdown_pct"]),
        )
        for label, got, want, tol in zip(
            ("trade_count", "profit_factor", "expectancy", "return_pct", "max_drawdown_pct"),
            actual, expected, (0, 0.0002, 0.02, 0.02, 0.02),
        ):
            if abs(got - want) > tol:
                raise SystemExit(f"RUN866 BASELINE MISMATCH {label}: expected {want}, got {got}")
    else:
        if data["m5_bars"] != filtered_bars:
            raise SystemExit(f"FILTERED M5 mismatch: expected {filtered_bars}, got {data['m5_bars']}")
        if baseline_bars - data["m5_bars"] != excluded_bars:
            raise SystemExit("independent excluded-M5 count mismatch")

    result = {
        "schema": "market-closure-counterfactual-v1",
        "symbol": symbol, "cost": cost, "mode": args.mode,
        "closure": "Friday 17:00 inclusive to Sunday 17:00 exclusive, America/New_York; DST via zoneinfo",
        "holiday_exclusion": False,
        "original_m1_files_modified": False,
        "m1_rows_after_mode": captured["m1_rows"],
        "m5_bars": data["m5_bars"], "m15_bars": data["m15_bars"], "h1_bars": data["h1_bars"],
        "metrics": report["full_period"]["metrics"],
        "trades": report["full_period"]["trades"],
        "walk_forward": report["walk_forward"],
        "strategy_reports": report["strategy_reports"],
        "signals": captured.get("signals", []),
        "signal_count": len(captured.get("signals", [])),
        "max_dd_truncated": bool(report["full_period"]["metrics"].get("max_drawdown_halted")),
        "package_freeze": subprocess.check_output([sys.executable, "-m", "pip", "freeze"], text=True),
    }
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / "result.json").write_text(json.dumps(runner._json_safe(result), indent=2), encoding="utf-8")
    (out / "pip-freeze.txt").write_text(result["package_freeze"], encoding="utf-8")
    print(json.dumps({
        "symbol": symbol, "cost": cost, "mode": args.mode,
        "m5": data["m5_bars"], "m15": data["m15_bars"], "h1": data["h1_bars"],
        "trades": result["metrics"]["trade_count"], "baseline_run866_match": args.mode == "baseline",
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
