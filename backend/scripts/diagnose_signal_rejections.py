"""Diagnostic-only replay of the single trend-following M5 decision path.

This script creates no trading commands, PnL, or live approvals.
It mirrors the shared trend-only production gate and emits per-bar JSON/CSV evidence.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from app.indicators.atr import calculate_atr
from app.services.historical_backtest import (
    _as_candles, build_historical_market_snapshot, validate_closed_bars,
)
from app.services.repository_historical_data import aggregate_m1, load_paired_m1
from app.services.signal_decision import evaluate_signal_decision
from app.services.regime_strategy_engine import _atr as _calculate_h1_wilder_atr
from app.services.quant_analyzer import QuantAnalyzer
from app.services.market_structure_engine import MarketStructureEngine
from app.strategies.strategy_manager import manager as strategy_manager
from app.config import config


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError("timestamp must include UTC offset or Z")
    return parsed.astimezone(timezone.utc)


def _production_closed_windows(m5: pd.DataFrame, m15: pd.DataFrame, h1: pd.DataFrame,
                              index: int, decision_time: pd.Timestamp,
                              m15_close_times=None, h1_close_times=None):
    """Return the same closed-candle windows and limits used by live evaluation.

    Production loads 500 M5 candles and 100 candles for each higher timeframe.
    The decision-time filter prevents an unfinished/future higher-timeframe bar
    from entering the historical snapshot.
    """
    m15_times = m15_close_times if m15_close_times is not None else m15["close_time"].to_numpy(dtype="datetime64[ns]")
    h1_times = h1_close_times if h1_close_times is not None else h1["close_time"].to_numpy(dtype="datetime64[ns]")
    decision_ns = decision_time.to_datetime64()
    m15_end = int(np.searchsorted(m15_times, decision_ns, side="right"))
    h1_end = int(np.searchsorted(h1_times, decision_ns, side="right"))
    closed_m15 = m15.iloc[max(0, m15_end - 100):m15_end]
    closed_h1 = h1.iloc[max(0, h1_end - 100):h1_end]
    window_m5 = m5.iloc[max(0, index - 499):index + 1]
    return window_m5, closed_m15, closed_h1


def _vote_dict(vote) -> dict:
    return {
        "layer": vote.layer, "direction": vote.direction, "ready": vote.ready,
        "reason": vote.reason, "symbol": vote.symbol, "timeframe": vote.timeframe,
        "snapshot_id": vote.snapshot_id, "candle_time": vote.candle_time,
    }


def _h1_atr_input_diagnostics(frame: pd.DataFrame, period: int = 14) -> dict:
    """Report H1 ATR health for every decision, not only ATR-related rejections."""
    fields = ("high", "low", "close")
    missing = {
        field: int((~np.isfinite(pd.to_numeric(frame[field], errors="coerce").to_numpy(dtype=float))).sum())
        if field in frame else len(frame)
        for field in fields
    }
    numeric = {
        field: pd.to_numeric(frame[field], errors="coerce")
        if field in frame else pd.Series(float("nan"), index=frame.index)
        for field in fields
    }
    invalid_range = int((numeric["high"] < numeric["low"]).fillna(False).sum())
    zero_range = int((numeric["high"] == numeric["low"]).fillna(False).sum())
    invalid_rows = int(
        (
            ~np.isfinite(numeric["high"].to_numpy(dtype=float))
            | ~np.isfinite(numeric["low"].to_numpy(dtype=float))
            | ~np.isfinite(numeric["close"].to_numpy(dtype=float))
            | (numeric["high"].to_numpy(dtype=float) <= 0)
            | (numeric["low"].to_numpy(dtype=float) <= 0)
            | (numeric["close"].to_numpy(dtype=float) <= 0)
            | (numeric["high"].to_numpy(dtype=float) < numeric["low"].to_numpy(dtype=float))
            | (numeric["high"].to_numpy(dtype=float) < numeric["close"].to_numpy(dtype=float))
            | (numeric["low"].to_numpy(dtype=float) > numeric["close"].to_numpy(dtype=float))
        ).sum()
    )
    try:
        atr_value = _calculate_h1_wilder_atr(frame.to_dict("records"), period)
    except (TypeError, ValueError, ArithmeticError, OverflowError):
        atr_value = None
    atr_valid = (
        invalid_rows == 0 and atr_value is not None
        and np.isfinite(float(atr_value)) and float(atr_value) > 0
    )
    if invalid_rows > 0:
        status = "INVALID_OR_INCOMPLETE"
    elif atr_valid:
        status = "VALID"
    elif len(frame) < period + 1:
        status = "INSUFFICIENT_BARS"
    else:
        status = "INVALID_OR_INCOMPLETE"
    return {
        "status": status,
        "atr_valid": bool(atr_valid),
        "atr_period": int(period),
        "atr_value": float(atr_value) if atr_valid else None,
        "bars": int(len(frame)),
        "missing_or_nonfinite_ohlc": missing,
        "invalid_high_below_low_rows": invalid_range,
        "zero_range_rows": zero_range,
        "invalid_ohlc_rows": invalid_rows,
        "last_h1_close_time": (
            frame.iloc[-1]["close_time"].isoformat()
            if len(frame) and pd.notna(frame.iloc[-1].get("close_time")) else None
        ),
    }


def _record_h1_atr_diagnostic(status_counts: Counter, input_counts: Counter,
                              details: dict) -> None:
    """Count every H1 ATR input assessment, including valid windows.

    Keep the complete status distribution separate from invalid-input signatures
    so an empty invalid-signature map cannot be mistaken for missing diagnostics.
    """
    status = str(details.get("status") or "UNKNOWN")
    status_counts[status] += 1
    if status == "VALID":
        input_counts["status=VALID"] += 1
        return
    missing = details.get("missing_or_nonfinite_ohlc") or {}
    signature = (
        f"status={status};"
        f"invalid_rows={int(details.get('invalid_ohlc_rows', 0) or 0)};"
        f"missing_high={int(missing.get('high', 0) or 0)};"
        f"missing_low={int(missing.get('low', 0) or 0)};"
        f"missing_close={int(missing.get('close', 0) or 0)};"
        f"zero_range={int(details.get('zero_range_rows', 0) or 0)}"
    )
    input_counts[signature] += 1


def _transition_candidate_blockers(evidence: dict) -> tuple[str, ...]:
    """Explain why a TRANSITION snapshot is not admitted as an emerging trend."""
    def number(key: str, default: float) -> float:
        try:
            value = float(evidence.get(key, default))
            return value if np.isfinite(value) else default
        except (TypeError, ValueError):
            return default

    blockers = []
    if bool(number("trend_momentum_decay", 0.0)):
        blockers.append("trend_momentum_decay")
    if number("volatility_ratio", 1.0) >= 2.5:
        blockers.append("volatility_ratio_at_or_above_2_5")
    if number("efficiency_h1", 0.0) < 0.25:
        blockers.append("h1_efficiency_below_0_25")
    if number("efficiency_m15", 0.0) < 0.22:
        blockers.append("m15_efficiency_below_0_22")
    if number("trend_gap", 0.0) < 0.00020:
        blockers.append("trend_gap_below_0_00020")
    return tuple(blockers)


def _summarize_transition_features(samples: dict[str, list[float]]) -> dict:
    """Return robust distribution summaries without changing any trading gate."""
    summary = {}
    for name, values in samples.items():
        array = np.asarray(values, dtype=float)
        array = array[np.isfinite(array)]
        if not len(array):
            summary[name] = {"count": 0}
            continue
        quantiles = np.percentile(array, [10, 25, 50, 75, 90])
        summary[name] = {
            "count": int(len(array)),
            "min": float(np.min(array)),
            "p10": float(quantiles[0]),
            "p25": float(quantiles[1]),
            "median": float(quantiles[2]),
            "p75": float(quantiles[3]),
            "p90": float(quantiles[4]),
            "max": float(np.max(array)),
        }
    return summary


def _minutes_between(later, earlier) -> float | None:
    if pd.isna(later) or pd.isna(earlier):
        return None
    return (pd.Timestamp(later) - pd.Timestamp(earlier)).total_seconds() / 60.0

def _h1_bucket_m1_coverage(m1_times: pd.DatetimeIndex, bucket_start) -> dict:
    """Measure raw paired-M1 coverage for an omitted H1 bucket using indexed lookup."""
    if bucket_start is None or pd.isna(bucket_start):
        return {"status": "MISSING_H1_REFERENCE", "complete": False}
    start = pd.Timestamp(bucket_start)
    start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
    start = start.floor("h")
    end = start + pd.Timedelta(hours=1)
    expected = pd.date_range(start=start, periods=60, freq="min")
    left = int(m1_times.searchsorted(start, side="left"))
    right = int(m1_times.searchsorted(end, side="left"))
    observed = m1_times[left:right]
    missing = expected.difference(observed)
    return {
        "status": "COMPLETE" if len(missing) == 0 else "INCOMPLETE_M1_COVERAGE",
        "bucket_start_utc": start.isoformat(),
        "bucket_end_utc": end.isoformat(),
        "expected_m1_rows": 60,
        "observed_m1_rows": int(len(observed)),
        "missing_m1_rows": int(len(missing)),
        "missing_m1_samples": [value.isoformat() for value in missing[:12]],
        "complete": len(missing) == 0,
    }


def _h1_bucket_m5_coverage(m5_times: pd.DatetimeIndex, bucket_start) -> dict:
    """Measure the twelve complete M5 bars expected inside the omitted H1 bucket."""
    if bucket_start is None or pd.isna(bucket_start):
        return {"status": "MISSING_H1_REFERENCE", "complete": False}
    start = pd.Timestamp(bucket_start)
    start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
    start = start.floor("h")
    end = start + pd.Timedelta(hours=1)
    expected = pd.date_range(start=start, periods=12, freq="5min")
    left = int(m5_times.searchsorted(start, side="left"))
    right = int(m5_times.searchsorted(end, side="left"))
    observed = m5_times[left:right]
    missing = expected.difference(observed)
    return {
        "status": "COMPLETE" if len(missing) == 0 else "INCOMPLETE_M5_COVERAGE",
        "bucket_start_utc": start.isoformat(),
        "bucket_end_utc": end.isoformat(),
        "expected_m5_bars": 12,
        "observed_m5_bars": int(len(observed)),
        "missing_m5_bars": int(len(missing)),
        "missing_m5_samples": [value.isoformat() for value in missing[:12]],
        "complete": len(missing) == 0,
    }


def _classify_h1_freshness(h1_age_minutes: float | None,
                           m5_gap_minutes: float | None,
                           reopening_context: bool = False,
                           incomplete_h1_bucket: bool = False) -> str:
    """Classify stale H1 causes; explanatory labels never relax the 60-minute gate."""
    if h1_age_minutes is None:
        return "MISSING_H1_REFERENCE"
    if not np.isfinite(float(h1_age_minutes)):
        return "INVALID_H1_AGE"
    if h1_age_minutes < 0:
        return "FUTURE_H1_REFERENCE"
    if h1_age_minutes <= 60.0:
        return "FRESH"
    if m5_gap_minutes is not None and np.isfinite(float(m5_gap_minutes)):
        if m5_gap_minutes < 0:
            return "INVALID_M5_GAP"
        if m5_gap_minutes >= 60.0:
            return "STALE_WITH_M5_GAP"
    # A confirmed contiguous M5 reopening after a long market closure is
    # the primary cause. Do not mislabel the closed-market hour as a missing
    # feed bucket merely because it naturally contains no M1/M5 bars.
    if reopening_context:
        return "STALE_AFTER_M5_REOPEN"
    if incomplete_h1_bucket:
        return "STALE_WITH_INCOMPLETE_H1_BUCKET"
    return "UNEXPLAINED_H1_STALE"


class _H1FreshnessTracker:
    """Carry a confirmed M5 reopening marker only across contiguous bars sharing H1."""

    def __init__(self, max_continuity_minutes: float = 10.0):
        self.max_continuity_minutes = float(max_continuity_minutes)
        self._active = False
        self._last_decision_time = None
        self._last_h1_close = None

    def classify(self, h1_age_minutes, m5_gap_minutes, decision_time, h1_close_time,
                 incomplete_h1_bucket: bool = False) -> str:
        decision = pd.Timestamp(decision_time) if decision_time is not None else None
        h1_close = pd.Timestamp(h1_close_time) if h1_close_time is not None else None

        if h1_age_minutes is None or not np.isfinite(float(h1_age_minutes)) or float(h1_age_minutes) < 0:
            self._active = False
        elif float(h1_age_minutes) <= 60.0:
            self._active = False
        elif m5_gap_minutes is not None and np.isfinite(float(m5_gap_minutes)) and float(m5_gap_minutes) < 0:
            self._active = False
        elif m5_gap_minutes is not None and np.isfinite(float(m5_gap_minutes)) and float(m5_gap_minutes) >= 60.0:
            self._active = True
        elif self._active:
            continuous = False
            if decision is not None and self._last_decision_time is not None:
                delta = (decision - self._last_decision_time).total_seconds() / 60.0
                continuous = 0.0 <= delta <= self.max_continuity_minutes
            same_h1 = h1_close is not None and self._last_h1_close is not None and h1_close == self._last_h1_close
            if not (continuous and same_h1):
                self._active = False

        result = _classify_h1_freshness(
            h1_age_minutes, m5_gap_minutes, self._active, incomplete_h1_bucket
        )
        self._last_decision_time = decision
        self._last_h1_close = h1_close
        return result


def run_symbol(data_dir: Path, symbol: str, start: datetime, end: datetime,
               output_dir: Path, summary_only: bool = False) -> dict:
    warmup = pd.Timestamp(start - timedelta(days=45))
    finish = pd.Timestamp(end)
    m1 = load_paired_m1(data_dir, symbol, start=warmup, end=finish)
    # Build one sorted unique timestamp index; per-bar coverage checks then use
    # binary search instead of rescanning the full multi-year M1 dataframe.
    m1_open_times = pd.DatetimeIndex(
        pd.to_datetime(m1["open_time"], utc=True, errors="coerce").dropna().unique()
    ).sort_values()
    frames = {tf: aggregate_m1(m1, tf) for tf in ("M5", "M15", "H1")}
    quote_point = 0.00001
    fallback_spread_price = float((m1["ask_open"] - m1["bid_open"]).astype(float).median())
    m5 = validate_closed_bars(frames["M5"].to_dict("records"), "M5")
    m15 = validate_closed_bars(frames["M15"].to_dict("records"), "M15")
    h1 = validate_closed_bars(frames["H1"].to_dict("records"), "H1")
    m5_open_times = pd.DatetimeIndex(m5["open_time"]).sort_values().unique()
    mask = (m5["open_time"] >= pd.Timestamp(start)) & (m5["open_time"] < pd.Timestamp(end))
    selected_indices = [i for i, keep in enumerate(mask) if keep]
    m15_close_times = m15["close_time"].to_numpy(dtype="datetime64[ns]")
    h1_close_times = h1["close_time"].to_numpy(dtype="datetime64[ns]")

    rows: list[dict] = []
    skip_counts = Counter()
    strategy_candidate_counts = Counter()
    strategy_candidate_eligible_counts = Counter()
    strategy_candidate_selected_counts = Counter()
    strategy_candidate_directions = {name: Counter() for name in config.enabled_strategies}
    strategy_candidate_rejection_reasons = Counter()
    strategy_vote_directions = {name: Counter() for name in config.enabled_strategies}
    strategy_vote_statuses = {name: Counter() for name in config.enabled_strategies}
    strategy_vote_reasons = {name: Counter() for name in config.enabled_strategies}
    selection_policy_counts = Counter()
    no_candidate_bars = 0
    candidate_generation_bars = 0
    regime_counts = Counter()
    regime_reason_counts = Counter()
    transition_gate_blocker_counts = Counter()
    transition_gate_eligible_count = 0
    transition_feature_samples = {
        "efficiency_h1": [], "efficiency_m15": [],
        "trend_gap": [], "volatility_ratio": [],
    }
    h1_atr_input_diagnostic_counts = Counter()
    h1_atr_status_counts = Counter()
    h1_atr_invalid_input_signature_counts = Counter()
    h1_stale_over_60m = 0
    h1_age_values = []
    h1_stale_samples = []
    h1_staleness_classification_counts = Counter()
    h1_freshness_tracker = _H1FreshnessTracker(max_continuity_minutes=10.0)
    decision_stage_counts = Counter()
    # Count only decisions rejected by the shared trend-following gate.
    # Final approval and post-signal ATR vetoes are reported separately.
    decision_rejection_counts = Counter()
    atr_invalid = 0

    for i in selected_indices:
        current = m5.iloc[i]
        decision_time = current["close_time"]
        window_m5, closed_m15, closed_h1 = _production_closed_windows(
            m5, m15, h1, i, decision_time, m15_close_times, h1_close_times
        )
        candle_time = current["open_time"].isoformat()
        record = {"symbol": symbol, "candle_time": candle_time, "decision_time": decision_time.isoformat()}
        h1_age_minutes = _minutes_between(decision_time, closed_h1.iloc[-1]["close_time"]) if len(closed_h1) else None
        previous_m5_close = m5.iloc[i - 1]["close_time"] if i > 0 else None
        m5_gap_minutes = _minutes_between(current["open_time"], previous_m5_close)
        last_h1_close_time = closed_h1.iloc[-1]["close_time"] if len(closed_h1) else None
        # H1 aggregation drops buckets unless all 60 paired M1 rows exist. Inspect
        # the exact omitted bucket before calling a stale reference unexplained.
        h1_bucket_coverage = _h1_bucket_m1_coverage(m1_open_times, last_h1_close_time)
        h1_bucket_m5_coverage = _h1_bucket_m5_coverage(m5_open_times, last_h1_close_time)
        incomplete_h1_bucket = (
            h1_age_minutes is not None and h1_age_minutes > 60.0
            and h1_bucket_coverage.get("complete") is False
            and h1_bucket_coverage.get("status") == "INCOMPLETE_M1_COVERAGE"
            and decision_time >= pd.Timestamp(h1_bucket_coverage["bucket_end_utc"])
        )
        h1_freshness_class = h1_freshness_tracker.classify(
            h1_age_minutes, m5_gap_minutes, decision_time, last_h1_close_time,
            incomplete_h1_bucket=incomplete_h1_bucket,
        )
        h1_staleness_classification_counts[h1_freshness_class] += 1
        h1_atr_details = _h1_atr_input_diagnostics(closed_h1)
        _record_h1_atr_diagnostic(
            h1_atr_status_counts, h1_atr_input_diagnostic_counts, h1_atr_details
        )
        if h1_atr_details["status"] != "VALID":
            missing = h1_atr_details["missing_or_nonfinite_ohlc"]
            signature = (
                f"status={h1_atr_details['status']};"
                f"invalid_rows={h1_atr_details['invalid_ohlc_rows']};"
                f"missing_high={missing['high']};missing_low={missing['low']};"
                f"missing_close={missing['close']};"
                f"zero_range={h1_atr_details['zero_range_rows']}"
            )
            h1_atr_invalid_input_signature_counts[signature] += 1
        if h1_age_minutes is not None:
            h1_age_values.append(h1_age_minutes)
            if h1_age_minutes > 60.0:
                h1_stale_over_60m += 1
                if len(h1_stale_samples) < 100:
                    h1_stale_samples.append({
                        "candle_time": candle_time,
                        "decision_time": decision_time.isoformat(),
                        "last_h1_close_time": h1_atr_details["last_h1_close_time"],
                        "age_minutes": round(h1_age_minutes, 3),
                        "m5_gap_minutes": round(m5_gap_minutes, 3) if m5_gap_minutes is not None else None,
                        "classification": h1_freshness_class,
                    })
        record.update({
            "h1_age_minutes_at_decision": h1_age_minutes,
            "m5_gap_minutes_before_decision": m5_gap_minutes,
            "h1_freshness_classification": h1_freshness_class,
            "h1_bucket_m1_coverage": h1_bucket_coverage,
            "h1_bucket_m5_coverage": h1_bucket_m5_coverage,
            "h1_atr_status": h1_atr_details["status"],
            "h1_atr_input_diagnostics": h1_atr_details,
        })
        if len(window_m5) < 60 or len(closed_m15) < 60 or len(closed_h1) < 60:
            missing = []
            if len(window_m5) < 60: missing.append("M5")
            if len(closed_m15) < 60: missing.append("M15")
            if len(closed_h1) < 60: missing.append("H1")
            reason = "insufficient_history:" + ",".join(missing)
            record.update({"approved": False, "final_reason": reason, "votes": []})
            skip_counts[reason] += 1
            rows.append(record)
            continue

        candles_m5 = _as_candles(window_m5)
        candles_m15 = _as_candles(closed_m15)
        candles_h1 = _as_candles(closed_h1)
        spread_raw = (
            (float(current["ask_open"]) - float(current["bid_open"])) / quote_point
            if pd.notna(current.get("ask_open")) and pd.notna(current.get("bid_open"))
            else None
        )
        market, snapshot, candle_time = build_historical_market_snapshot(
            symbol, current, candles_m5, candles_m15, candles_h1,
            point=quote_point, max_spread_points=float(config.max_spread_points),
            max_spread_pips=float(config.max_spread_pips),
            broker_key="dukascopy", server_key="repository",
            feed_key=f"dukascopy:repository:{symbol.lower()}",
            spread_fallback_price=fallback_spread_price,
        )
        # Match the live and signal-replay contract: the shared decision gate
        # requires real quantitative and structural evidence. Passing empty
        # dictionaries here silently vetoed every generated alpha candidate and
        # made the rejection report claim zero candidates for the whole year.
        quant_report = QuantAnalyzer().analyze_single_asset(
            [float(value) for value in closed_h1["close"]]
        )
        structure_report = MarketStructureEngine().analyze_structure(
            candles_h1, candles_m15, candles_m5
        )
        decision = evaluate_signal_decision(
            market, structure_report, quant_report, snapshot, candle_time,
            strategy_manager=strategy_manager, settings=config,
        )
        decision_stage_counts[decision["stage"]] += 1
        regime = decision.get("regime", {})
        regime_counts[regime.get("name", "UNKNOWN")] += 1
        regime_reason = str(regime.get("reason") or "unspecified")
        regime_reason_counts[regime_reason] += 1
        if (regime.get("name") == "TRANSITION"
                or regime_reason == "transition_trend_only_eligibility"):
            # Successful emerging-trend candidates are intentionally relabelled
            # TRENDING by the decision layer; retain them in the source TRANSITION
            # population so eligibility counts include both accepted and rejected
            # preconditions rather than only the residual no-signal bars.
            evidence = regime.get("evidence") or {}
            for feature_name in transition_feature_samples:
                try:
                    feature_value = float(evidence.get(feature_name))
                except (TypeError, ValueError):
                    feature_value = float("nan")
                if np.isfinite(feature_value):
                    transition_feature_samples[feature_name].append(feature_value)
            blockers = _transition_candidate_blockers(evidence)
            if blockers:
                transition_gate_blocker_counts.update(blockers)
            else:
                transition_gate_eligible_count += 1
        selection_policy = decision.get("selection_policy") or {}
        candidate_count = int(selection_policy.get("candidate_count", 0) or 0)
        eligible_candidate_count = int(selection_policy.get("eligible_candidate_count", 0) or 0)
        selection_mode = str(selection_policy.get("selection_mode") or "single_strategy")
        if candidate_count:
            candidate_generation_bars += 1
            selection_policy_counts[selection_mode] += 1
        else:
            # Selection-mode attribution is meaningful only when a trend
            # candidate exists; keep no-candidate bars in a separate denominator.
            no_candidate_bars += 1
        for name, strategy_result in decision.get("strategy_votes", {}).items():
            direction = str(strategy_result.get("decision") or strategy_result.get("signal") or "HOLD").upper()
            strategy_vote_directions.setdefault(name, Counter())[direction] += 1
            strategy_vote_statuses.setdefault(name, Counter())[str(strategy_result.get("status") or "unknown")] += 1
            strategy_vote_reasons.setdefault(name, Counter())[str(strategy_result.get("reason") or "unspecified")] += 1

        candidates = decision.get("strategy_candidates") or {}
        for name, candidate in candidates.items():
            strategy_candidate_counts[name] += 1
            direction = str(candidate.get("direction") or "HOLD").upper()
            strategy_candidate_directions.setdefault(name, Counter())[direction] += 1
            if candidate.get("selection_eligible"):
                strategy_candidate_eligible_counts[name] += 1
            if candidate.get("selected_for_portfolio"):
                strategy_candidate_selected_counts[name] += 1
            elif not candidate.get("selection_eligible"):
                strategy_candidate_rejection_reasons[f"{name}:below_minimum_quality_score"] += 1
            elif not decision.get("approved"):
                strategy_candidate_rejection_reasons[
                    f"{name}:decision_gate:{decision.get('reason') or 'rejected'}"
                ] += 1
            else:
                strategy_candidate_rejection_reasons[f"{name}:not_selected_by_single_strategy_gate"] += 1

        if decision["approved"]:
            atr = float(calculate_atr(pd.DataFrame(candles_m5), 14).iloc[-1])
            if pd.isna(atr) or atr <= 0:
                final_reason = "invalid_atr_after_signal_gate"
                atr_invalid += 1
            else:
                final_reason = "approved_full_gate"
        elif candidate_count == 0:
            # Engine-level alpha_candidate_generated is a generation-stage label,
            # not a rejection. A zero-candidate bar must never inherit that label.
            if regime.get("name") == "UNKNOWN":
                final_reason = regime_reason
            elif regime.get("name") == "HIGH_VOLATILITY":
                final_reason = regime_reason
            else:
                final_reason = str(decision.get("reason") or "no_trend_following_signal")
        elif eligible_candidate_count == 0:
            final_reason = "trend_candidate_below_quality_floor"
        else:
            final_reason = str(decision.get("reason") or "eligible_trend_candidate_rejected_by_gate")
        if final_reason != "approved_full_gate":
            decision_rejection_counts[f'{decision["stage"]}:{final_reason}'] += 1

        record.update({
            "approved": final_reason == "approved_full_gate",
            "final_reason": final_reason,
            "spread_points": spread_raw,
            "decision_direction": str(decision.get("direction") or "HOLD"),
            "decision_stage": decision["stage"],
            "regime_reason": regime_reason,
            "strategy_candidate_count": candidate_count,
            "eligible_candidate_count": eligible_candidate_count,
            "selection_mode": selection_mode if candidate_count else None,
            "h1_age_minutes_at_decision": h1_age_minutes,
            "h1_atr_input_diagnostics": h1_atr_details,
            "strategy_votes": decision.get("strategy_votes", {}),
            "strategy_candidates": candidates,
            "selection_policy": selection_policy,
        })
        rows.append(record)

    # A primary rejection is one final decision per candle; supporting evidence can overlap.
    primary = Counter(row["final_reason"] for row in rows)
    total = len(rows)
    approved_strategy_decisions = primary["approved_full_gate"]
    raw_strategy_candidates = sum(strategy_candidate_counts.values())
    report = {
        "mode": "DIAGNOSTIC_ONLY_NO_TRADES_NO_PNL",
        "symbol": symbol,
        "source": "DUKASCOPY_REPOSITORY_BID_ASK_M1",
        "period_start_utc": start.isoformat(),
        "period_end_exclusive_utc": end.isoformat(),
        "tested_m5_bars": total,
        "raw_strategy_candidates": raw_strategy_candidates,
        "approved_strategy_decisions": approved_strategy_decisions,
        "approved_full_gate": primary["approved_full_gate"],
        "rejected_total": total - primary["approved_full_gate"],
        "primary_decision_outcomes": dict(primary),
        "candidate_generation_bars": candidate_generation_bars,
        "no_candidate_bars": no_candidate_bars,
        "selection_policy_counts": dict(selection_policy_counts),
        "h1_atr_input_diagnostic_counts": dict(h1_atr_input_diagnostic_counts),
        "h1_atr_status_counts": dict(h1_atr_status_counts),
        "h1_atr_invalid_input_signature_counts": dict(h1_atr_invalid_input_signature_counts),
        "h1_atr_diagnostics_complete": sum(h1_atr_status_counts.values()) == total,
        "h1_stale_over_60m": h1_stale_over_60m,
        "h1_staleness_classification_counts": dict(h1_staleness_classification_counts),
        "h1_staleness_classification_complete": sum(h1_staleness_classification_counts.values()) == total,
        "h1_age_max_minutes": max(h1_age_values) if h1_age_values else None,
        "h1_stale_samples": h1_stale_samples,
        "strategy_candidate_counts": dict(strategy_candidate_counts),
        "strategy_candidate_eligible_counts": dict(strategy_candidate_eligible_counts),
        "strategy_candidate_selected_counts": dict(strategy_candidate_selected_counts),
        "strategy_candidate_direction_counts": {k: dict(v) for k, v in strategy_candidate_directions.items()},
        "strategy_candidate_rejection_reasons": dict(strategy_candidate_rejection_reasons),
        "strategy_vote_direction_counts": {k: dict(v) for k, v in strategy_vote_directions.items()},
        "strategy_vote_status_counts": {k: dict(v) for k, v in strategy_vote_statuses.items()},
        "strategy_vote_reason_counts": {k: dict(v) for k, v in strategy_vote_reasons.items()},
        "regime_counts": dict(regime_counts),
        "regime_reason_counts": dict(regime_reason_counts),
        "transition_feature_distributions": _summarize_transition_features(transition_feature_samples),
        "transition_candidate_gate": {
            "precondition_eligible_count": transition_gate_eligible_count,
            "blocker_counts": dict(transition_gate_blocker_counts),
            "note": "Blocker counts overlap; eligibility is a precondition diagnostic, not a strategy signal or trade.",
        },
        "decision_stage_counts": dict(decision_stage_counts),
        "decision_rejection_counts": dict(decision_rejection_counts),
        "invalid_atr_after_signal_gate": atr_invalid,
        "max_spread_pips": float(config.max_spread_pips),
        "max_spread_points_legacy_fallback": float(config.max_spread_points),
        "warmup_skips": dict(skip_counts),
        "spread_filter_note": f"Entry layer gates normalized ASK-BID spread in pips; configured MAX_SPREAD_PIPS={config.max_spread_pips}. Dukascopy quote_point={quote_point}; this is normalized independently of broker MT5 SYMBOL_POINT.",
        "scope_note": "Uses the same single trend-following decision gate as production. Execution, broker sizing, fills and PnL are not simulated.",
        "policy": "Only trend_following@3.1.0 is evaluated. One strategy candidate is scored; no cross-strategy voting or arbitration occurs. Closed-candle synchronization, regime, spread, entry geometry and account-risk gates remain independent.",
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{symbol}_REJECTION_DIAGNOSTICS_{start:%Y%m%d}_{end:%Y%m%d}"
    json_payload = {"summary": report, "bars": [] if summary_only else rows}
    (output_dir / f"{stem}.json").write_text(
        json.dumps(json_payload, indent=2), encoding="utf-8"
    )
    flat = []
    for row in rows:
        item = {k: v for k, v in row.items() if k not in {"strategy_votes", "strategy_candidates", "selection_policy"}}
        for name, strategy_result in row.get("strategy_votes", {}).items():
            item[f"strategy_{name}_decision"] = strategy_result.get("decision") or strategy_result.get("signal") or "HOLD"
            item[f"strategy_{name}_status"] = strategy_result.get("status")
            item[f"strategy_{name}_reason"] = strategy_result.get("reason")
        for name, candidate in row.get("strategy_candidates", {}).items():
            item[f"candidate_{name}_direction"] = candidate.get("direction")
            item[f"candidate_{name}_score"] = candidate.get("candidate_score")
            item[f"candidate_{name}_eligible"] = candidate.get("selection_eligible")
            item[f"candidate_{name}_selected"] = candidate.get("selected_for_portfolio")
        flat.append(item)
    pd.DataFrame(flat).to_csv(output_dir / f"{stem}.csv", index=False)
    print(json.dumps(report, indent=2))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[2]
    parser.add_argument("--symbols", default="EURUSD,GBPUSD")
    parser.add_argument("--start", type=_utc, default=_utc("2025-12-01T00:00:00Z"))
    parser.add_argument("--end", type=_utc, default=_utc("2026-01-01T00:00:00Z"))
    parser.add_argument("--data-dir", type=Path, default=root / "data" / "dukascopy")
    parser.add_argument("--output-dir", type=Path, default=root / "reports" / "local_historical_backtests")
    parser.add_argument("--summary-only", action="store_true",
                        help="Write summary JSON and full per-candle CSV, omitting bulky per-candle JSON.")
    args = parser.parse_args()
    if args.start >= args.end:
        parser.error("--start must be earlier than --end")
    failures = []
    for symbol in dict.fromkeys(x.strip().upper() for x in args.symbols.split(",") if x.strip()):
        try:
            run_symbol(args.data_dir, symbol, args.start, args.end, args.output_dir,
                       summary_only=args.summary_only)
        except Exception as exc:
            failures.append({"symbol": symbol, "error": str(exc)})
            print(json.dumps(failures[-1]))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
