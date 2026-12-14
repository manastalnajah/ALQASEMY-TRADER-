"""Run a local-only historical replay from the repository's Dukascopy CSV.GZ files.

Run from backend/:
  python scripts/run_repository_historical_backtest.py \
    --symbols EURUSD,GBPUSD --start 2025-01-01T00:00:00Z \
    --end 2026-01-01T00:00:00Z --profile-json config/historical_broker_profile.json

This runner does not import the database module, open network connections, call
Supabase/Render, connect to MT5, or create/dispatch trade commands.
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from app.config import config as live_settings
from app.strategies.strategy_manager import manager as live_strategy_manager
from app.services.signal_decision import enabled_strategy_names
from app.services.backtesting import BacktestConfig, run_backtest, walk_forward_splits
from app.services.candidate_calibration import fit_candidate_calibration, apply_candidate_calibration
from app.services.historical_backtest import (
    _as_candles,
    build_strategy_signals,
    validate_closed_bars,
)
from app.services.portfolio_research import build_portfolio_research_report
from app.services.regime_strategy_engine import StrategyRegistry
from app.services.repository_historical_data import aggregate_m1, load_paired_m1
from app.services.market_sessions import filter_open_m1


_REQUIRED_PROFILE = (
    "point", "tick_size", "tick_value_per_lot", "volume_min", "volume_max",
    "volume_step", "slippage_price_per_side",
    "commission_per_lot_round_turn",
)
_POSITIVE_PROFILE = (
    "point", "tick_size", "tick_value_per_lot", "volume_min", "volume_max", "volume_step",
)
_NON_NEGATIVE_PROFILE = (
    "slippage_price_per_side", "commission_per_lot_round_turn",
)


def _utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError("timestamps must include a UTC offset or Z")
    return parsed.astimezone(timezone.utc)


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    return value


def _load_profile(path: Path, symbols: tuple[str, ...]) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Cannot read --profile-json: {exc}") from exc
    profiles = document.get("symbols") if isinstance(document, dict) else None
    if not isinstance(profiles, dict):
        raise SystemExit("profile JSON must contain a symbols object")
    normalized = {str(key).upper(): value for key, value in profiles.items()}
    selected = {}
    for symbol in symbols:
        item = normalized.get(symbol)
        if not isinstance(item, dict):
            raise SystemExit(f"Missing broker profile for {symbol}")
        missing = [key for key in _REQUIRED_PROFILE if key not in item or item[key] is None]
        if missing:
            raise SystemExit(f"{symbol} broker profile is incomplete: {', '.join(missing)}")
        values = {}
        for key in _REQUIRED_PROFILE:
            try:
                value = float(item[key])
            except (TypeError, ValueError) as exc:
                raise SystemExit(f"{symbol}.{key} must be numeric") from exc
            if not math.isfinite(value):
                raise SystemExit(f"{symbol}.{key} must be finite")
            if key in _POSITIVE_PROFILE and value <= 0:
                raise SystemExit(f"{symbol}.{key} must be greater than zero")
            if key in _NON_NEGATIVE_PROFILE and value < 0:
                raise SystemExit(f"{symbol}.{key} cannot be negative")
            values[key] = value
        for optional in ("spread_price", "max_volume"):
            if item.get(optional) is not None:
                try:
                    optional_value = float(item[optional])
                except (TypeError, ValueError) as exc:
                    raise SystemExit(f"{symbol}.{optional} must be numeric") from exc
                if not math.isfinite(optional_value) or optional_value < 0:
                    raise SystemExit(f"{symbol}.{optional} must be finite and non-negative")
                if optional == "max_volume" and optional_value <= 0:
                    raise SystemExit(f"{symbol}.max_volume must be greater than zero")
                values[optional] = optional_value
        if values["volume_max"] < values["volume_min"]:
            raise SystemExit(f"{symbol} volume_max is below volume_min")
        values["scenario_name"] = str(item.get("scenario_name") or "unspecified")
        selected[symbol] = values
    return selected


def _spread_statistics(frame: pd.DataFrame, point: float) -> dict:
    spread = (frame["ask_open"] - frame["bid_open"]).astype(float)
    if spread.empty or (spread < 0).any():
        raise ValueError("paired BID/ASK data has no valid spread observations")
    points = spread / point
    return {
        "observations": int(len(spread)),
        "mean_price": float(spread.mean()),
        "median_price": float(spread.median()),
        "p90_price": float(spread.quantile(0.90)),
        "p95_price": float(spread.quantile(0.95)),
        "p99_price": float(spread.quantile(0.99)),
        "max_price": float(spread.max()),
        "mean_points": float(points.mean()),
        "median_points": float(points.median()),
        "p95_points": float(points.quantile(0.95)),
        "p99_points": float(points.quantile(0.99)),
        "max_points": float(points.max()),
    }




def _spread_window_comparison(m1: pd.DataFrame, start, end, point: float) -> tuple[dict, dict]:
    """Measure identical-period M1 spread before and after the weekly closure filter."""
    window = m1[(m1["open_time"] >= pd.Timestamp(start)) & (m1["open_time"] < pd.Timestamp(end))]
    before = _spread_statistics(window, point)
    after = _spread_statistics(filter_open_m1(window), point)
    return before, after


def _signal_eligibility_counts(signals: list) -> dict:
    emitted = [signal for signal in signals if signal is not None]
    eligible = sum(signal.get("selection_eligible") is True for signal in emitted)
    ineligible = sum(signal.get("selection_eligible") is False for signal in emitted)
    missing = len(emitted) - eligible - ineligible
    return {
        "emitted_candidate_signals": len(emitted),
        "selection_eligible_true": eligible,
        "selection_eligible_false": ineligible,
        "selection_eligibility_missing": missing,
        "selection_eligible_false_pct": (ineligible / len(emitted) * 100.0) if emitted else 0.0,
        "selected_for_portfolio_true": sum(signal.get("selected_for_portfolio") is True for signal in emitted),
        "selected_for_portfolio_false": sum(signal.get("selected_for_portfolio") is False for signal in emitted),
    }


def _trade_eligibility_counts(trades: list, source_signals: list) -> dict:
    # Backtest trade serialization omits selection flags. Reconcile completed
    # trades to their source signal by signal_time to count actual training inputs.
    source_by_time = {
        str(signal.get("signal_time")): signal
        for signal in source_signals if signal is not None and signal.get("signal_time")
    }
    eligible = ineligible = unmatched = 0
    for trade in trades:
        source = source_by_time.get(str(trade.get("signal_time")))
        if source is None or source.get("selection_eligible") not in (True, False):
            unmatched += 1
        elif source.get("selection_eligible") is True:
            eligible += 1
        else:
            ineligible += 1
    total = len(trades)
    return {
        "completed_training_trades": total,
        "selection_eligible_true": eligible,
        "selection_eligible_false": ineligible,
        "selection_eligibility_unmatched": unmatched,
        "selection_eligible_false_pct": (ineligible / total * 100.0) if total else 0.0,
    }


def _calibration_fold_summary(folds: list, *, eligible_only: bool = False) -> dict:
    rows = [
        fold["eligible_only_training_calibration"] if eligible_only else fold
        for fold in folds
    ]
    gross_profit = sum(float(row.get("metrics", {}).get("gross_profit", 0.0) or 0.0) for row in rows)
    gross_loss = sum(float(row.get("metrics", {}).get("gross_loss", 0.0) or 0.0) for row in rows)
    return {
        "fold_count": len(rows),
        "accepted_signals": sum(int(row.get("accepted_signals", 0) or 0) for row in rows),
        "rejected_signals": sum(int(row.get("rejected_signals", 0) or 0) for row in rows),
        "oos_trade_count": sum(int(row.get("trade_count", 0) or 0) for row in rows),
        "oos_net_profit_sum": sum(float(row.get("net_profit", 0.0) or 0.0) for row in rows),
        "oos_gross_profit_sum": gross_profit,
        "oos_gross_loss_sum": gross_loss,
        "oos_profit_factor": (gross_profit / gross_loss) if gross_loss > 0 else (None if gross_profit == 0 else "inf"),
        "oos_universe": "same portfolio-selected test signals for both calibration models",
        "training_scope": (
            "selection_eligible_true_completed_trades_only" if eligible_only
            else "all_completed_candidate_trades_including_selection_eligible_false"
        ),
    }

def run_local_symbol_report(
    *, data_dir: Path, symbol: str, start: datetime, end: datetime,
    profile: dict, initial_balance: float = 10000.0, risk_pct: float = 0.5,
    train_size: int = 2000, test_size: int = 500,
    daily_loss_limit_pct: float = live_settings.max_daily_loss_pct,
    max_drawdown_pct: float = live_settings.max_drawdown_pct,
    max_spread_points: float = live_settings.max_spread_points,
) -> dict:
    """Replay one symbol using the production trend-only gate and shared OHLC simulator."""
    symbol = symbol.strip().upper()
    if not symbol or start >= end:
        raise ValueError("symbol and valid UTC date range are required")
    # Keep a month of local pre-roll so H1/M15/M5 layers have closed-bar context.
    warmup_start = pd.Timestamp(start - timedelta(days=30))
    end_stamp = pd.Timestamp(end)
    m1 = load_paired_m1(data_dir, symbol, start=warmup_start, end=end_stamp)
    frames = {tf: aggregate_m1(m1, tf) for tf in ("M5", "M15", "H1")}
    profile = dict(profile)
    spread_before_stats, spread_stats = _spread_window_comparison(
        m1, start, end, profile["point"]
    )
    if profile.get("spread_price") is None:
        profile["spread_price"] = spread_stats["median_price"]
    if profile["spread_price"] < 0:
        raise ValueError("spread_price cannot be negative")

    m5_all = validate_closed_bars(frames["M5"].to_dict("records"), "M5")
    if len(m5_all) < 2:
        raise ValueError(f"not enough complete M5 bars for {symbol}")
    broker_key, server_key = "dukascopy", "repository"
    feed_key = f"dukascopy:repository:{symbol.lower()}"
    strategy_signals_all = build_strategy_signals(
        frames["M5"].to_dict("records"),
        frames["M15"].to_dict("records"),
        frames["H1"].to_dict("records"),
        symbol,
        spread_price=profile["spread_price"],
        point=profile["point"],
        max_spread_points=max_spread_points,
        strategy_manager=live_strategy_manager,
        settings=live_settings,
        feed_key=feed_key, broker_key=broker_key, server_key=server_key,
        return_strategy_signals=True,
    )
    signals_all = [None] * len(frames["M5"])
    for index in range(len(signals_all)):
        candidates = [
            values[index] for values in strategy_signals_all.values()
            if index < len(values) and values[index] is not None
            and values[index].get("selected_for_portfolio") is True
        ]
        # The shared decision layer is the sole portfolio arbitrator. Do not
        # silently drop an approved trade merely because both playbooks emitted
        # independent research candidates on the same transition candle.
        if len(candidates) > 1:
            raise ValueError(f"multiple portfolio-selected signals at M5 index {index}")
        signals_all[index] = candidates[0] if candidates else None

    start_stamp = pd.Timestamp(start)
    selected_mask = (m5_all["open_time"] >= start_stamp) & (m5_all["open_time"] < end_stamp)
    selected_indices = [index for index, selected in enumerate(selected_mask) if selected]
    m5 = m5_all.loc[selected_mask].reset_index(drop=True)
    if len(m5) < train_size + test_size + 2:
        raise ValueError(
            f"{symbol} has {len(m5)} M5 bars in the requested period; "
            f"at least {train_size + test_size + 2} are required for walk-forward"
        )
    signals = [signals_all[index] for index in selected_indices]
    bars = _as_candles(m5)
    for bar in bars:
        # The shared simulator uses this key for deterministic ledger timestamps.
        bar["time"] = bar["open_time"]

    cfg = BacktestConfig(
        initial_balance=initial_balance,
        risk_pct=risk_pct,
        tick_size=profile["tick_size"],
        tick_value=profile["tick_value_per_lot"],
        volume_min=profile["volume_min"],
        volume_max=profile["volume_max"],
        volume_step=profile["volume_step"],
        max_volume=profile.get("max_volume", profile["volume_max"]),
        spread=profile["spread_price"],
        slippage=profile["slippage_price_per_side"],
        commission_per_lot_round_turn=profile["commission_per_lot_round_turn"],
        daily_loss_limit_pct=daily_loss_limit_pct,
        max_drawdown_pct=max_drawdown_pct,
        symbol=symbol,
        broker_key=broker_key,
        server_key=server_key,
        feed_key=feed_key,
    )
    full = run_backtest(bars, signals, cfg)
    strategy_reports = {}
    registry = StrategyRegistry()
    fold_plan = walk_forward_splits(len(bars), train_size, test_size)
    calibrations_by_fold = [{} for _ in fold_plan]
    eligible_calibrations_by_fold = [{} for _ in fold_plan]
    for strategy_id, all_strategy_signals in strategy_signals_all.items():
        strategy_signals = [all_strategy_signals[index] for index in selected_indices]
        strategy_full = run_backtest(bars, strategy_signals, cfg)
        strategy_folds = []
        calibrated_strategy_folds = []
        eligibility_diagnostic_folds = []
        strategy_candidate_eligibility = _signal_eligibility_counts(strategy_signals)
        for fold_index, fold in enumerate(fold_plan):
            train_lo, train_hi = fold["train_start"], fold["train_end"]
            lo, hi = fold["test_start"], fold["test_end"]
            fold_cfg = BacktestConfig(**{**asdict(cfg), "initial_balance": initial_balance})
            # Only trades completed inside the expanding training prefix may fit
            # empirical direction/session/score cohorts for the later test fold.
            training_signals = strategy_signals[train_lo:train_hi]
            train_result = run_backtest(bars[train_lo:train_hi], training_signals, fold_cfg)
            training_trade_eligibility = _trade_eligibility_counts(train_result.trades, training_signals)
            calibration = fit_candidate_calibration(train_result.trades, min_samples=8)
            calibrations_by_fold[fold_index][strategy_id] = calibration

            # Diagnostic counterfactual: same training bars/costs, eligible candidates only.
            eligible_training_signals = [
                signal if signal is not None and signal.get("selection_eligible") is True else None
                for signal in training_signals
            ]
            eligible_train_result = run_backtest(
                bars[train_lo:train_hi], eligible_training_signals, fold_cfg
            )
            eligible_calibration = fit_candidate_calibration(eligible_train_result.trades, min_samples=8)
            eligible_calibrations_by_fold[fold_index][strategy_id] = eligible_calibration
            eligibility_diagnostic_folds.append({
                "fold_index": fold_index,
                "train_start": train_lo,
                "train_end": train_hi,
                "training_candidate_signals": _signal_eligibility_counts(training_signals),
                "training_completed_trades_from_all_candidates": training_trade_eligibility,
                "eligible_only_training_completed_trade_count": len(eligible_train_result.trades),
                "all_candidate_calibration_training_trade_count": calibration["training_trade_count"],
                "eligible_only_calibration_training_trade_count": eligible_calibration["training_trade_count"],
            })
            test_signals = strategy_signals[lo:hi]
            baseline_result = run_backtest(bars[lo:hi], test_signals, fold_cfg)
            calibrated_signals, calibration_stats = apply_candidate_calibration(
                test_signals, calibration
            )
            calibrated_result = run_backtest(bars[lo:hi], calibrated_signals, fold_cfg)
            fold_times = {
                **fold, "test_start_time": bars[lo]["time"],
                "test_end_time": bars[hi - 1]["time"],
            }
            strategy_folds.append({
                **fold_times, "metrics": baseline_result.metrics,
                "trade_count": len(baseline_result.trades),
            })
            calibrated_strategy_folds.append({
                **fold_times, "metrics": calibrated_result.metrics,
                "trade_count": len(calibrated_result.trades),
                "training_trade_count": calibration["training_trade_count"],
                "calibration": calibration_stats,
                "calibration_method": calibration["method"],
                "calibration_cohorts": calibration["buckets"],
            })
        strategy_reports[strategy_id] = {
            "strategy_version": (
                registry.get(strategy_id).spec.version if registry.get(strategy_id) else "unknown"
            ),
            "full_period": {"metrics": strategy_full.metrics,
                            "trades": list(strategy_full.trades),
                            "equity_curve": list(strategy_full.equity_curve)},
            "walk_forward": {
                "fold_count": len(strategy_folds), "folds": strategy_folds,
                "empirically_calibrated_oos": {
                    "fold_count": len(calibrated_strategy_folds),
                    "folds": calibrated_strategy_folds,
                    "training_scope": "expanding_past_only_completed_trades",
                    "cohort_dimensions": ["direction", "utc_session", "heuristic_score_bucket"],
                    "minimum_training_samples_per_cohort": 8,
                    "unknown_or_sparse_cohorts": "rejected",
                },
            },
            "selection_eligibility_diagnostic": {
                "candidate_signals_full_period": strategy_candidate_eligibility,
                "training_fold_trade_observations": {
                    "fold_count": len(eligibility_diagnostic_folds),
                    "completed_training_trades": sum(x["training_completed_trades_from_all_candidates"]["completed_training_trades"] for x in eligibility_diagnostic_folds),
                    "selection_eligible_true": sum(x["training_completed_trades_from_all_candidates"]["selection_eligible_true"] for x in eligibility_diagnostic_folds),
                    "selection_eligible_false": sum(x["training_completed_trades_from_all_candidates"]["selection_eligible_false"] for x in eligibility_diagnostic_folds),
                    "selection_eligibility_unmatched": sum(x["training_completed_trades_from_all_candidates"]["selection_eligibility_unmatched"] for x in eligibility_diagnostic_folds),
                    "selection_eligible_false_pct": (
                        sum(x["training_completed_trades_from_all_candidates"]["selection_eligible_false"] for x in eligibility_diagnostic_folds)
                        / max(1, sum(x["training_completed_trades_from_all_candidates"]["completed_training_trades"] for x in eligibility_diagnostic_folds)) * 100.0
                    ),
                    "note": "Expanding training folds overlap by design; these are fold-training observations, not unique trades.",
                },
                "folds": eligibility_diagnostic_folds,
            },
        }
    folds = []
    calibrated_portfolio_folds = []
    for fold_index, fold in enumerate(fold_plan):
        lo, hi = fold["test_start"], fold["test_end"]
        test_bars = bars[lo:hi]
        test_signals = signals[lo:hi]
        fold_cfg = BacktestConfig(**{**asdict(cfg), "initial_balance": initial_balance})
        result = run_backtest(test_bars, test_signals, fold_cfg)
        calibrated_signals = []
        calibration_rejections = 0
        calibration_acceptances = 0
        for signal in test_signals:
            if signal is None:
                calibrated_signals.append(None)
                continue
            strategy_id = str(signal.get("strategy_id") or "")
            calibration = calibrations_by_fold[fold_index].get(strategy_id)
            if calibration is None:
                calibrated_signals.append(None)
                calibration_rejections += 1
                continue
            filtered, stats = apply_candidate_calibration([signal], calibration)
            calibrated_signals.append(filtered[0])
            calibration_acceptances += stats["accepted_signals"]
            calibration_rejections += stats["rejected_signals"]
        calibrated_result = run_backtest(test_bars, calibrated_signals, fold_cfg)

        # Same portfolio-selected OOS test stream; compare only the training scope.
        eligible_only_calibrated_signals = []
        eligible_only_acceptances = 0
        eligible_only_rejections = 0
        for signal in test_signals:
            if signal is None:
                eligible_only_calibrated_signals.append(None)
                continue
            if signal.get("selection_eligible") is not True:
                eligible_only_calibrated_signals.append(None)
                eligible_only_rejections += 1
                continue
            strategy_id = str(signal.get("strategy_id") or "")
            eligible_calibration = eligible_calibrations_by_fold[fold_index].get(strategy_id)
            if eligible_calibration is None:
                eligible_only_calibrated_signals.append(None)
                eligible_only_rejections += 1
                continue
            filtered, stats = apply_candidate_calibration([signal], eligible_calibration)
            eligible_only_calibrated_signals.append(filtered[0])
            eligible_only_acceptances += stats["accepted_signals"]
            eligible_only_rejections += stats["rejected_signals"]
        eligible_only_calibrated_result = run_backtest(test_bars, eligible_only_calibrated_signals, fold_cfg)
        fold_times = {
            **fold,
            "test_start_time": test_bars[0]["time"],
            "test_end_time": test_bars[-1]["time"],
        }
        folds.append({
            **fold_times, "metrics": result.metrics,
            "trade_count": len(result.trades),
        })
        calibrated_portfolio_folds.append({
            **fold_times,
            "metrics": calibrated_result.metrics,
            "trade_count": len(calibrated_result.trades),
            "net_profit": calibrated_result.net_profit,
            "accepted_signals": calibration_acceptances,
            "rejected_signals": calibration_rejections,
            "training_scope": "expanding_past_only_completed_trades",
            "eligible_only_training_calibration": {
                "metrics": eligible_only_calibrated_result.metrics,
                "trade_count": len(eligible_only_calibrated_result.trades),
                "net_profit": eligible_only_calibrated_result.net_profit,
                "accepted_signals": eligible_only_acceptances,
                "rejected_signals": eligible_only_rejections,
                "training_scope": "selection_eligible_true_completed_trades_only",
            },
            "cohort_dimensions": ["strategy", "direction", "utc_session", "heuristic_score_bucket"],
        })

    return {
        "mode": "LOCAL_REPOSITORY_HISTORICAL_SIMULATION",
        "symbol": symbol,
        "decision_timeframe": "M5",
        "strategy_gate": {
            "implementation": "single_trend_following_decision_gate",
            "enabled_strategies": list(enabled_strategy_names(live_settings)),
            "selection_policy": "trend_following_only; H1/M15/M5 continuation; no cross-strategy consensus; transition candidates require trend evidence; UNKNOWN and HIGH_VOLATILITY vetoed",
            "portfolio_identity": {"broker_key": broker_key, "server_key": server_key, "feed_key": feed_key},
        },
        "period": {
            "start": m5.iloc[0]["open_time"].isoformat(),
            "end_exclusive": end.isoformat(),
            "last_bar_open": m5.iloc[-1]["open_time"].isoformat(),
        },
        "data": {
            "source": "DUKASCOPY_REPOSITORY_FILES",
            "m1_rows": len(m1),
            "m5_bars": len(frames["M5"]),
            "m15_bars": len(frames["M15"]),
            "h1_bars": len(frames["H1"]),
            "tested_m5_bars": len(m5),
            "warmup_days": 30,
            "bid_ask_coverage": "paired BID/ASK OHLC",
        },
        "spread_analysis": {
            **spread_stats,
            "weekly_market_closure_comparison": {
                "before_filter": {
                    "observations": spread_before_stats["observations"],
                    "median_price": spread_before_stats["median_price"],
                    "p95_price": spread_before_stats["p95_price"],
                    "median_points": spread_before_stats["median_points"],
                    "p95_points": spread_before_stats["p95_points"],
                },
                "after_filter": {
                    "observations": spread_stats["observations"],
                    "median_price": spread_stats["median_price"],
                    "p95_price": spread_stats["p95_price"],
                    "median_points": spread_stats["median_points"],
                    "p95_points": spread_stats["p95_points"],
                },
            },
            "strategy_entry_filter_max_spread_points": max_spread_points,
            "spread_execution_model": "per-bar observed BID/ASK OHLC; no fixed spread charged twice",
            "fallback_spread_price": profile["spread_price"],
        },
        "broker_profile": {
            **{key: profile[key] for key in _REQUIRED_PROFILE},
            "spread_price": profile["spread_price"],
            "max_volume": profile.get("max_volume", profile["volume_max"]),
            "scenario_name": profile.get("scenario_name", "unspecified"),
            "broker_profile_verified": False,
        },
        "execution_cost_model": {
            "spread": "observed paired BID/ASK OHLC per bar",
            "slippage_price_per_side": profile["slippage_price_per_side"],
            "commission_per_lot_round_turn": profile["commission_per_lot_round_turn"],
            "commission_verified_with_target_broker": False,
            "slippage_verified_with_target_broker": False,
            "swap_financing_modelled": False,
            "margin_modelled": False,
            "classification": "illustrative_cost_scenario_not_broker_verified_financial_backtest",
        },
        "risk": {
            "initial_balance": initial_balance,
            "risk_pct_per_trade": risk_pct,
            "daily_loss_limit_pct": daily_loss_limit_pct,
            "max_drawdown_pct": max_drawdown_pct,
        },
        "strategy_reports": strategy_reports,
        "selection_eligibility_diagnostic": {
            "symbol": symbol,
            "cost_scenario": profile.get("scenario_name", "unspecified"),
            "candidate_universe": "all non-null per-strategy candidate signals before portfolio arbitration",
            "candidate_signals": {
                "emitted_candidate_signals": sum(x["selection_eligibility_diagnostic"]["candidate_signals_full_period"]["emitted_candidate_signals"] for x in strategy_reports.values()),
                "selection_eligible_true": sum(x["selection_eligibility_diagnostic"]["candidate_signals_full_period"]["selection_eligible_true"] for x in strategy_reports.values()),
                "selection_eligible_false": sum(x["selection_eligibility_diagnostic"]["candidate_signals_full_period"]["selection_eligible_false"] for x in strategy_reports.values()),
                "selection_eligibility_missing": sum(x["selection_eligibility_diagnostic"]["candidate_signals_full_period"]["selection_eligibility_missing"] for x in strategy_reports.values()),
                "selection_eligible_false_pct": (
                    sum(x["selection_eligibility_diagnostic"]["candidate_signals_full_period"]["selection_eligible_false"] for x in strategy_reports.values())
                    / max(1, sum(x["selection_eligibility_diagnostic"]["candidate_signals_full_period"]["emitted_candidate_signals"] for x in strategy_reports.values())) * 100.0
                ),
            },
            "calibration_comparison": {
                "oos_universe": "portfolio-selected signals; identical test universe for both models",
                "all_candidate_training": _calibration_fold_summary(calibrated_portfolio_folds),
                "selection_eligible_only_training": _calibration_fold_summary(calibrated_portfolio_folds, eligible_only=True),
                "training_fold_counts_are_overlapping_expanding_prefix_observations": True,
            },
        },
        "full_period": {
            "metrics": full.metrics,
            "trades": list(full.trades),
            "equity_curve": list(full.equity_curve),
        },
        "walk_forward": {
            "fold_count": len(folds), "folds": folds,
            "empirically_calibrated_portfolio": {
                "fold_count": len(calibrated_portfolio_folds),
                "folds": calibrated_portfolio_folds,
                "training_scope": "expanding_past_only_completed_trades",
                "cohort_dimensions": ["strategy", "direction", "utc_session", "heuristic_score_bucket"],
                "minimum_training_samples_per_cohort": 8,
                "unknown_or_sparse_cohorts": "rejected",
            },
        },
        "limitations": [
            "Dukascopy quotes are not the target MT5 broker's tick stream.",
            "BID/ASK OHLC is bar-level data; intrabar tick ordering and exact fills are unknown.",
            "The supplied scenario contract specifications are illustrative and are not verified against the target MT5 broker.",
            "Commission and slippage are scenario assumptions, not broker evidence.",
            "Swap/financing is not modeled; overnight results may therefore be materially overstated or understated.",
            "Margin constraints are not modeled because verified broker margin-per-lot evidence is unavailable.",
            "Walk-forward folds are chronological out-of-sample slices; this runner does not optimize parameters.",
            "This local runner uses the same shared decision gate, strategy manager, and runtime strategy flags as live evaluation, plus the shared OHLC simulator; it does not execute trade commands or connect to MT5.",
        ],
    }


def parse_args():
    repository_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", required=True, help="Comma-separated symbols, e.g. EURUSD,GBPUSD")
    parser.add_argument("--start", required=True, type=_utc_datetime, help="Inclusive UTC ISO-8601 timestamp")
    parser.add_argument("--end", required=True, type=_utc_datetime, help="Exclusive UTC ISO-8601 timestamp")
    parser.add_argument("--profile-json", required=True, type=Path,
                        help="Broker-specific symbol specs and execution-cost assumptions")
    parser.add_argument("--data-dir", type=Path, default=repository_root / "data" / "dukascopy")
    parser.add_argument("--initial-balance", type=float, default=10000.0)
    parser.add_argument("--risk-pct", type=float, default=live_settings.risk_per_trade_pct)
    parser.add_argument("--daily-loss-limit-pct", type=float, default=live_settings.max_daily_loss_pct,
                        help="Daily realized-equity loss cutoff; defaults to live backend config")
    parser.add_argument("--max-drawdown-pct", type=float, default=live_settings.max_drawdown_pct,
                        help="Peak-to-trough realized-equity halt; defaults to live backend config")
    parser.add_argument("--max-spread-points", type=float, default=live_settings.max_spread_points,
                        help="Maximum spread in broker points; defaults to live backend config")
    parser.add_argument("--train-size", type=int, default=2000)
    parser.add_argument("--test-size", type=int, default=500)
    parser.add_argument("--output-dir", type=Path, default=Path("reports/local_historical_backtests"))
    args = parser.parse_args()
    if args.start >= args.end:
        parser.error("--start must be earlier than --end")
    if args.initial_balance <= 0 or args.risk_pct <= 0:
        parser.error("initial balance and risk percentage must be positive")
    if args.train_size <= 0 or args.test_size <= 0:
        parser.error("walk-forward train/test sizes must be positive")
    if not (0 < args.daily_loss_limit_pct <= 100 and 0 < args.max_drawdown_pct <= 100):
        parser.error("daily loss and maximum drawdown limits must be in (0, 100]")
    args.symbols = tuple(dict.fromkeys(
        symbol.strip().upper() for symbol in args.symbols.split(",") if symbol.strip()
    ))
    if not args.symbols:
        parser.error("at least one symbol is required")
    return args


def main() -> int:
    args = parse_args()
    if not args.data_dir.is_dir():
        raise SystemExit(f"Local data directory not found: {args.data_dir}")
    profiles = _load_profile(args.profile_json, args.symbols)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    failures = []
    symbol_reports = {}
    for symbol in args.symbols:
        try:
            report = run_local_symbol_report(
                data_dir=args.data_dir,
                symbol=symbol,
                start=args.start,
                end=args.end,
                profile=profiles[symbol],
                initial_balance=args.initial_balance,
                risk_pct=args.risk_pct,
                train_size=args.train_size,
                test_size=args.test_size,
                daily_loss_limit_pct=args.daily_loss_limit_pct,
                max_drawdown_pct=args.max_drawdown_pct,
                max_spread_points=args.max_spread_points,
            )
            destination = args.output_dir / (
                f"{symbol}_M5_LOCAL_{args.start:%Y%m%d}_{args.end:%Y%m%d}.json"
            )
            destination.write_text(
                json.dumps(_json_safe(report), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            symbol_reports[symbol] = report
            print(f"[OK] {symbol}: {destination}")
            print(json.dumps(_json_safe(report["full_period"]["metrics"]), ensure_ascii=False))
        except Exception as exc:
            failures.append((symbol, str(exc)))
            print(f"[FAILED] {symbol}: {exc}")
    if failures:
        for symbol, reason in failures:
            print(f"[REPORT ERROR] {symbol}: {reason}")
        return 1
    if len(symbol_reports) > 1:
        portfolio = build_portfolio_research_report(symbol_reports, args.initial_balance)
        portfolio_path = args.output_dir / (
            f"PORTFOLIO_M5_LOCAL_{args.start:%Y%m%d}_{args.end:%Y%m%d}.json"
        )
        portfolio_path.write_text(
            json.dumps(_json_safe(portfolio), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"[OK] PORTFOLIO: {portfolio_path}")
        print(json.dumps(_json_safe(portfolio["portfolio_metrics"]), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
