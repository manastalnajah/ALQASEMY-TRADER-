from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import logging
import math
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
TRAIN_SIZE = 20_000
TEST_SIZE = 5_000
EXPECTED_BARS = {
    "EURUSD": {"baseline": 530_388, "excluded": 79_920, "filtered": 450_468},
    "GBPUSD": {"baseline": 530_091, "excluded": 79_656, "filtered": 450_435},
}
EXPECTED_FOLDS = {"baseline": 102, "filtered": 86}
EXPECTED_METRICS = {
    ("EURUSD", "low"): (72, 0.5998606755336003, -14.21831651930956, -10.237187893902956, 10.237187893902956),
    ("EURUSD", "base"): (69, 0.5775, -14.8067, -10.2166, 10.2166),
    ("EURUSD", "high"): (44, 0.3796, -23.0426, -10.1388, 10.1388),
    ("GBPUSD", "low"): (121, 0.7553, -8.2036, -9.9264, 10.2360),
    ("GBPUSD", "base"): (117, 0.7471, -8.3368, -9.7541, 10.0067),
    ("GBPUSD", "high"): (68, 0.5912, -14.5039, -9.8627, 10.0112),
}
COSTS = {
    "low": {"slippage_price_per_side": 0.00001, "commission_per_lot_round_turn": 5.0},
    "base": {"slippage_price_per_side": 0.00002, "commission_per_lot_round_turn": 7.0},
    "high": {"slippage_price_per_side": 0.00004, "commission_per_lot_round_turn": 10.0},
}
REFERENCE_FILES = {
    ("EURUSD", "low"): "eurusd_synthetic_low_cost_run866.csv.gz",
    ("EURUSD", "base"): "eurusd_synthetic_base_cost_run866.csv.gz",
    ("EURUSD", "high"): "eurusd_synthetic_high_cost_run866.csv.gz",
    ("GBPUSD", "low"): "gbpusd_synthetic_low_cost_run866.csv.gz",
    ("GBPUSD", "base"): "gbpusd_synthetic_base_cost_run866.csv.gz",
    ("GBPUSD", "high"): "gbpusd_synthetic_high_cost_run866.csv.gz",
}
REFERENCE_DIR = ROOT / "backend" / "research_references" / "run866"
NY = ZoneInfo("America/New_York")
TRADE_FIELDS = ("signal_time", "entry_time", "exit_time", "direction", "volume", "net_profit")


def closure_mask(times: pd.Series) -> pd.Series:
    local = pd.to_datetime(times, utc=True).dt.tz_convert(NY)
    weekday = local.dt.weekday
    minute = local.dt.hour * 60 + local.dt.minute
    return ((weekday == 4) & (minute >= 17 * 60)) | (weekday == 5) | ((weekday == 6) & (minute < 17 * 60))


def _expected_m5(symbol: str, mode: str) -> int:
    return EXPECTED_BARS[symbol]["baseline" if mode == "baseline" else "filtered"]


def _period_m5_count(frame: pd.DataFrame) -> int:
    start, end = pd.Timestamp(START), pd.Timestamp(END)
    selected = frame[(frame["open_time"] >= start) & (frame["open_time"] < end)]
    return int(len(selected))


def _load_raw(symbol: str) -> pd.DataFrame:
    return runner.load_paired_m1(
        ROOT / "data" / "dukascopy", symbol, start=pd.Timestamp(START - pd.Timedelta(days=30)), end=pd.Timestamp(END)
    )


def preflight() -> int:
    reference_check = verify_reference_bundle()
    if TRAIN_SIZE != 20_000 or TEST_SIZE != 5_000:
        raise SystemExit("PRE-FLIGHT FAILED: walk-forward settings are not 20000/5000")
    summary = {"train_size": TRAIN_SIZE, "test_size": TEST_SIZE, "symbols": {}}
    for symbol in ("EURUSD", "GBPUSD"):
        raw = _load_raw(symbol)
        baseline_frames = {
            tf: runner.aggregate_m1(raw, tf, apply_market_filter=False)
            for tf in ("M5", "M15", "H1")
        }
        baseline_m5 = runner.validate_closed_bars(baseline_frames["M5"].to_dict("records"), "M5")
        baseline_count = _period_m5_count(baseline_m5)
        keep = ~closure_mask(raw["open_time"])
        filtered_raw = raw.loc[keep].reset_index(drop=True)
        filtered_frames = {
            tf: runner.aggregate_m1(filtered_raw, tf, apply_market_filter=True)
            for tf in ("M5", "M15", "H1")
        }
        filtered_m5 = runner.validate_closed_bars(filtered_frames["M5"].to_dict("records"), "M5")
        filtered_count = _period_m5_count(filtered_m5)
        expected = EXPECTED_BARS[symbol]
        if baseline_count != expected["baseline"]:
            raise SystemExit(f"PRE-FLIGHT FAILED {symbol}: baseline M5 expected {expected['baseline']}, got {baseline_count}")
        if filtered_count != expected["filtered"]:
            raise SystemExit(f"PRE-FLIGHT FAILED {symbol}: filtered M5 expected {expected['filtered']}, got {filtered_count}")
        excluded = baseline_count - filtered_count
        if excluded != expected["excluded"]:
            raise SystemExit(f"PRE-FLIGHT FAILED {symbol}: excluded M5 expected {expected['excluded']}, got {excluded}")
        baseline_folds = len(runner.walk_forward_splits(baseline_count, TRAIN_SIZE, TEST_SIZE))
        filtered_folds = len(runner.walk_forward_splits(filtered_count, TRAIN_SIZE, TEST_SIZE))
        if baseline_folds != EXPECTED_FOLDS["baseline"]:
            raise SystemExit(f"PRE-FLIGHT FAILED {symbol}: baseline folds expected 102, got {baseline_folds}")
        if filtered_folds != EXPECTED_FOLDS["filtered"]:
            raise SystemExit(f"PRE-FLIGHT FAILED {symbol}: filtered folds expected 86, got {filtered_folds}")
        summary["symbols"][symbol] = {
            "m1_rows_original": int(len(raw)), "m1_rows_filtered": int(len(filtered_raw)),
            "m5_baseline": baseline_count, "m5_excluded": excluded, "m5_filtered": filtered_count,
            "walk_forward_baseline": baseline_folds, "walk_forward_filtered": filtered_folds,
            "m15_baseline": int(len(baseline_frames["M15"])), "m15_filtered": int(len(filtered_frames["M15"])),
            "h1_baseline": int(len(baseline_frames["H1"])), "h1_filtered": int(len(filtered_frames["H1"])),
        }
    print(json.dumps({"preflight": "PASS", "reference_bundle": reference_check, **summary}, indent=2))
    return 0


def signal_row(signal: dict, strategy: str) -> dict:
    score = signal.get("candidate_score")
    if score is None or (isinstance(score, str) and not score.strip()):
        raise SystemExit(
            f"candidate_score missing/empty for {strategy} at "
            f"{signal.get('signal_time') or signal.get('timestamp') or signal.get('time')}"
        )
    try:
        score = float(score)
    except (TypeError, ValueError) as exc:
        raise SystemExit(f"candidate_score is not numeric for {strategy}: {score!r}") from exc
    if not math.isfinite(score):
        raise SystemExit(f"candidate_score is not finite for {strategy}: {score!r}")
    return {
        "strategy": strategy,
        "signal_time": str(signal.get("signal_time") or signal.get("timestamp") or signal.get("time") or ""),
        "direction": str(signal.get("direction") or signal.get("side") or "").upper(),
        "candidate_score": score,
        "selection_eligible": signal.get("selection_eligible"),
        "selected_for_portfolio": signal.get("selected_for_portfolio"),
    }


def verify_reference_bundle() -> dict:
    sums_path = REFERENCE_DIR / "SHA256SUMS"
    if not sums_path.is_file():
        raise SystemExit(f"Run 866 SHA256SUMS is missing: {sums_path}")
    verified = []
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, filename = line.split(None, 1)
        filename = filename.strip().lstrip("*")
        target = REFERENCE_DIR / filename
        if not target.is_file():
            raise SystemExit(f"Run 866 reference bundle file is missing: {filename}")
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual != expected:
            raise SystemExit(f"Run 866 SHA256 mismatch for {filename}: expected {expected}, got {actual}")
        verified.append(filename)
    required = set(REFERENCE_FILES.values()) | {"manifest.json"}
    if not required.issubset(set(verified)):
        raise SystemExit(f"Run 866 SHA256SUMS missing entries: {sorted(required - set(verified))}")
    return {"verified_files": sorted(verified), "count": len(verified)}


def _read_reference(symbol: str, cost: str) -> list[dict]:
    path = REFERENCE_DIR / REFERENCE_FILES[(symbol, cost)]
    if not path.is_file():
        raise SystemExit(f"Run 866 trade reference is missing: {path}")
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != TRADE_FIELDS:
            raise SystemExit(f"Invalid Run 866 reference columns in {path}: {reader.fieldnames}")
        rows = list(reader)
    return rows


def _trade_value(trade: dict, field: str):
    if field == "net_profit":
        return trade.get("net_pnl", trade.get("net_profit"))
    return trade.get(field)


def verify_run866_trades(symbol: str, cost: str, actual_trades: list[dict]) -> dict:
    expected = _read_reference(symbol, cost)
    if len(actual_trades) != len(expected):
        raise SystemExit(f"RUN866 TRADE COUNT MISMATCH {symbol}/{cost}: expected {len(expected)}, got {len(actual_trades)}")
    for index, (want, got) in enumerate(zip(expected, actual_trades), start=1):
        differences = {}
        for field in TRADE_FIELDS:
            expected_value = want[field]
            actual_value = _trade_value(got, field)
            if field in ("volume", "net_profit"):
                try:
                    tolerance = 1e-6 if field == "net_profit" else 1e-9
                    same = math.isclose(float(expected_value), float(actual_value), rel_tol=0.0, abs_tol=tolerance)
                except (TypeError, ValueError):
                    same = False
            elif field == "direction":
                same = str(expected_value).upper() == str(actual_value).upper()
            else:
                same = str(expected_value) == str(actual_value)
            if not same:
                differences[field] = {"expected": expected_value, "actual": actual_value}
        if differences:
            offending = {"trade_number": index, "expected": want, "actual": {f: _trade_value(got, f) for f in TRADE_FIELDS}, "differences": differences}
            print(json.dumps({"first_trade_mismatch": offending}, indent=2, default=str), file=sys.stderr)
            raise SystemExit(f"RUN866 FIRST TRADE MISMATCH {symbol}/{cost} at trade {index}")
    return {"matched": True, "trade_count": len(expected), "reference_file": REFERENCE_FILES[(symbol, cost)]}


def _signal_index(rows: list[dict]) -> dict[tuple[str, str], dict]:
    result = {}
    for row in rows:
        key = (row["signal_time"], row["direction"])
        if key in result:
            raise SystemExit(f"duplicate timestamp+direction signal key: {key}")
        result[key] = row
    return result


def compare_signals(baseline: list[dict], filtered: list[dict]) -> dict:
    left, right = _signal_index(baseline), _signal_index(filtered)
    common = sorted(set(left) & set(right))
    changes = []
    for key in common:
        before, after = left[key], right[key]
        if (
            before["candidate_score"] != after["candidate_score"]
            or before["selection_eligible"] != after["selection_eligible"]
            or before.get("selected_for_portfolio") != after.get("selected_for_portfolio")
        ):
            changes.append({
                "signal_time": key[0], "direction": key[1],
                "baseline_candidate_score": before["candidate_score"],
                "filtered_candidate_score": after["candidate_score"],
                "baseline_selection_eligible": before["selection_eligible"],
                "filtered_selection_eligible": after["selection_eligible"],
                "baseline_selected_for_portfolio": before.get("selected_for_portfolio"),
                "filtered_selected_for_portfolio": after.get("selected_for_portfolio"),
            })
    return {
        "baseline_signal_count": len(left), "filtered_signal_count": len(right),
        "common_count": len(common), "disappeared_count": len(set(left) - set(right)),
        "new_count": len(set(right) - set(left)),
        "common_score_or_eligibility_changes": changes,
    }


def compare_artifact_directory(directory: Path, output: Path) -> dict:
    summaries, missing = [], []
    for symbol in ("EURUSD", "GBPUSD"):
        for cost in ("low", "base", "high"):
            pair = {}
            for mode in ("baseline", "filtered"):
                result_path = directory / f"market-closure-{symbol}-{cost}-{mode}" / "result.json"
                if not result_path.is_file():
                    missing.append(str(result_path))
                    continue
                result = json.loads(result_path.read_text(encoding="utf-8"))
                identity = (result.get("symbol"), result.get("cost"), result.get("mode"))
                expected_identity = (symbol, cost, mode)
                if identity != expected_identity:
                    raise SystemExit(
                        f"artifact identity mismatch at {result_path}: "
                        f"expected {expected_identity}, got {identity}"
                    )
                pair[mode] = result
            if len(pair) != 2:
                continue
            summaries.append({
                "symbol": symbol, "cost": cost,
                "signals": compare_signals(pair["baseline"].get("signals", []), pair["filtered"].get("signals", [])),
                "metrics": {"baseline": pair["baseline"].get("metrics"), "filtered": pair["filtered"].get("metrics")},
                "walk_forward": {"baseline": pair["baseline"].get("walk_forward_fold_count"),
                                 "filtered": pair["filtered"].get("walk_forward_fold_count")},
                "m5_bars": {"baseline": pair["baseline"].get("tested_m5_bars"),
                            "filtered": pair["filtered"].get("tested_m5_bars")},
            })
    if missing or len(summaries) != 6:
        raise SystemExit(json.dumps({"comparison_status": "INCOMPLETE", "expected_pairs": 6,
                                     "completed_pairs": len(summaries), "missing_result_files": missing}, indent=2))
    report = {"schema": "market-closure-signal-comparison-v1",
              "source_run_id": __import__("os").environ.get("GITHUB_RUN_ID"), "pairs": summaries}
    output.mkdir(parents=True, exist_ok=True)
    (output / "signal-comparison-summary.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    lines = ["# Market Closure Counterfactual — Signal Comparison", ""]
    for item in summaries:
        sig = item["signals"]
        lines += [
            f"## {item['symbol']} / {item['cost']}",
            f"- Signals: baseline {sig['baseline_signal_count']}; filtered {sig['filtered_signal_count']}; common {sig['common_count']}; disappeared {sig['disappeared_count']}; new {sig['new_count']}.",
            f"- Common signals with score/eligibility/portfolio-selection changes: {len(sig['common_score_or_eligibility_changes'])}.",
            f"- Metrics baseline: `{json.dumps(item['metrics']['baseline'], sort_keys=True)}`",
            f"- Metrics filtered: `{json.dumps(item['metrics']['filtered'], sort_keys=True)}`",
            f"- M5 bars baseline/filtered: {item['m5_bars']['baseline']} / {item['m5_bars']['filtered']}; walk-forward folds: {item['walk_forward']['baseline']} / {item['walk_forward']['filtered']}.", ""
        ]
    (output / "signal-comparison-summary.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"comparison_status": "PASS", "source_run_id": report["source_run_id"],
                      "completed_pairs": 6, "summary_json": str(output / "signal-comparison-summary.json"),
                      "summary_markdown": str(output / "signal-comparison-summary.md")}, indent=2))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight", action="store_true", help="validate settings, M5 counts and walk-forward windows only")
    parser.add_argument("--symbol", choices=("EURUSD", "GBPUSD"))
    parser.add_argument("--cost", choices=("low", "base", "high"))
    parser.add_argument("--mode", choices=("baseline", "filtered"))
    parser.add_argument("--output", default="closure-result")
    parser.add_argument("--compare-artifacts-dir", type=Path)
    args = parser.parse_args()
    if args.compare_artifacts_dir is not None:
        if any((args.preflight, args.symbol, args.cost, args.mode)):
            parser.error("--compare-artifacts-dir cannot be combined with other modes")
        compare_artifact_directory(args.compare_artifacts_dir, Path(args.output))
        return 0
    if args.preflight:
        if any((args.symbol, args.cost, args.mode)):
            parser.error("--preflight cannot be combined with --symbol/--cost/--mode")
        return preflight()
    if not all((args.symbol, args.cost, args.mode)):
        parser.error("--symbol, --cost and --mode are required unless --preflight is used")
    reference_check = verify_reference_bundle()

    symbol, cost = args.symbol, args.cost
    cost_profile = COSTS[cost]
    profile = {
        "symbols": {
            symbol: {
                "point": 0.00001, "tick_size": 0.00001, "tick_value_per_lot": 1.0,
                "volume_min": 0.01, "volume_max": 500.0, "volume_step": 0.01,
                "max_volume": 2.0, **cost_profile,
                # Baseline intentionally omits spread_price: runner derives it from original paired BID/ASK.
                "scenario_name": f"synthetic_{cost}_cost",
            }
        }
    }
    with tempfile.TemporaryDirectory() as tmp:
        profile_path = Path(tmp) / "profile.json"
        profile_path.write_text(json.dumps(profile), encoding="utf-8")
        loaded_profile = runner._load_profile(profile_path, (symbol,))[symbol]
        original_loader = runner.load_paired_m1
        original_aggregator = runner.aggregate_m1
        original_builder = runner.build_strategy_signals
        captured: dict[str, list] = {"signals": []}
        # Both modes use the same spread fallback from untouched original M1.
        # This prevents a changed spread assumption from confounding the comparison.
        original_m1 = _load_raw(symbol)
        spread_window = original_m1[(original_m1["open_time"] >= pd.Timestamp(START)) & (original_m1["open_time"] < pd.Timestamp(END))]
        baseline_spread = runner._spread_statistics(spread_window, loaded_profile["point"])["median_price"]
        loaded_profile["spread_price"] = baseline_spread

        def patched_loader(*a, **kw):
            frame = original_loader(*a, **kw)
            if args.mode == "filtered":
                frame = frame.loc[~closure_mask(frame["open_time"])].reset_index(drop=True)
            captured["m1_rows"] = int(len(frame))
            return frame

        def patched_aggregator(frame, timeframe):
            return original_aggregator(
                frame, timeframe, apply_market_filter=(args.mode == "filtered")
            )

        def patched_builder(*a, **kw):
            result = original_builder(*a, **kw)
            rows = []
            for strategy, values in result.items():
                for signal in values:
                    if signal is not None:
                        rows.append(signal_row(signal, strategy))
            captured["signals"] = rows
            return result

        runner.load_paired_m1 = patched_loader
        runner.aggregate_m1 = patched_aggregator
        runner.build_strategy_signals = patched_builder
        try:
            report = runner.run_local_symbol_report(
                data_dir=ROOT / "data" / "dukascopy", symbol=symbol,
                start=START, end=END, profile=loaded_profile,
                initial_balance=10000.0, risk_pct=0.5,
                train_size=TRAIN_SIZE, test_size=TEST_SIZE,
                daily_loss_limit_pct=3.0, max_drawdown_pct=10.0,
            )
        finally:
            runner.load_paired_m1 = original_loader
            runner.aggregate_m1 = original_aggregator
            runner.build_strategy_signals = original_builder

    data = report["data"]
    expected_bars = EXPECTED_BARS[symbol]
    expected_count = _expected_m5(symbol, args.mode)
    if int(data["tested_m5_bars"]) != expected_count:
        raise SystemExit(f"{args.mode.upper()} M5 mismatch {symbol}: expected {expected_count}, got {data['tested_m5_bars']}")
    expected_folds = EXPECTED_FOLDS[args.mode]
    actual_folds = int(report["walk_forward"]["fold_count"])
    if actual_folds != expected_folds:
        raise SystemExit(f"{args.mode.upper()} WALK-FORWARD WINDOW MISMATCH {symbol}: expected {expected_folds}, got {actual_folds}")
    if args.mode == "filtered":
        excluded = expected_bars["baseline"] - int(data["tested_m5_bars"])
        if excluded != expected_bars["excluded"]:
            raise SystemExit(f"FILTERED excluded-M5 mismatch {symbol}: expected {expected_bars['excluded']}, got {excluded}")

    trade_check = None
    if args.mode == "baseline":
        trade_check = verify_run866_trades(symbol, cost, report["full_period"]["trades"])
        metrics = report["full_period"]["metrics"]
        expected_metrics = EXPECTED_METRICS[(symbol, cost)]
        actual_metrics = (
            int(metrics["trade_count"]), float(metrics["profit_factor"]),
            float(metrics["expectancy"]), float(metrics["return_pct"]),
            float(metrics["max_drawdown_pct"]),
        )
        tolerances = (0, 0.0002, 0.02, 0.02, 0.02)
        for label, actual, expected, tolerance in zip(
            ("trade_count", "profit_factor", "expectancy", "return_pct", "max_drawdown_pct"),
            actual_metrics, expected_metrics, tolerances,
        ):
            if abs(actual - expected) > tolerance:
                raise SystemExit(f"RUN866 BASELINE METRIC MISMATCH {symbol}/{cost} {label}: expected {expected}, got {actual}")

    result = {
        "schema": "market-closure-counterfactual-v2",
        "symbol": symbol, "cost": cost, "mode": args.mode,
        "train_size": TRAIN_SIZE, "test_size": TEST_SIZE,
        "walk_forward_fold_count": actual_folds,
        "closure": "Friday 17:00 inclusive to Sunday 17:00 exclusive, America/New_York; DST via zoneinfo",
        "holiday_exclusion": False, "original_m1_files_modified": False,
        "m1_rows_after_mode": captured["m1_rows"],
        "m5_bars": data["m5_bars"], "tested_m5_bars": data["tested_m5_bars"],
        "m15_bars": data["m15_bars"], "h1_bars": data["h1_bars"],
        "spread_analysis": report["spread_analysis"],
        "baseline_spread_price_fixed_for_filtered": baseline_spread,
        "metrics": report["full_period"]["metrics"],
        "trades": report["full_period"]["trades"],
        "run866_trade_reference_check": trade_check,
        "reference_bundle_check": reference_check,
        "walk_forward": report["walk_forward"],
        "strategy_reports": report["strategy_reports"],
        "signals": captured["signals"], "signal_count": len(captured["signals"]),
        "max_dd_truncated": bool(report["full_period"]["metrics"].get("max_drawdown_halted")),
        "package_freeze": subprocess.check_output([sys.executable, "-m", "pip", "freeze"], text=True),
    }
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / "result.json").write_text(json.dumps(runner._json_safe(result), indent=2), encoding="utf-8")
    (out / "pip-freeze.txt").write_text(result["package_freeze"], encoding="utf-8")
    print(json.dumps({
        "symbol": symbol, "cost": cost, "mode": args.mode,
        "m5_tested": data["tested_m5_bars"], "walk_forward_windows": actual_folds,
        "trades": result["metrics"]["trade_count"],
        "run866_trade_reference_check": trade_check,
        "candidate_signal_count": len(captured["signals"]),
        "baseline_spread_fixed": baseline_spread,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())