"""Leakage-safe hierarchical calibration for historical strategy candidates.

The 0-100 candidate score is a heuristic, never a probability. Calibration uses
only completed trades from the expanding training prefix and realized net PnL
(after the simulator's modeled costs). Fine cohorts are preferred; sparse
cohorts may back off to progressively broader cohorts, but a sufficiently
sampled losing cohort is never rescued by a broader profitable average.
"""
from __future__ import annotations

from collections import defaultdict
from math import floor, isfinite
from typing import Mapping, Sequence


def _session(timestamp: str) -> str:
    from datetime import datetime, timezone

    value = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("calibration timestamps must be timezone-aware")
    hour = value.astimezone(timezone.utc).hour
    if 7 <= hour < 12:
        return "london"
    if 12 <= hour < 17:
        return "overlap"
    if 17 <= hour < 22:
        return "new_york"
    return "other"


def _bucket(score: float) -> str:
    lower = max(0, min(95, int(floor(float(score) / 5.0) * 5)))
    return f"{lower:02d}-{lower + 4:02d}" if lower < 95 else "95-100"


def _new_stats() -> dict:
    return {"trades": 0, "wins": 0, "net": 0.0}


def _record(groups: dict, key: tuple, pnl: float) -> None:
    item = groups[key]
    item["trades"] += 1
    item["wins"] += int(pnl > 0)
    item["net"] += pnl


def _summarize(item: Mapping, minimum: int) -> dict:
    count = int(item["trades"])
    # Jeffreys-style smoothing reduces the impact of small-sample extremes.
    posterior = (float(item["wins"]) + 1.0) / (count + 2.0)
    expectancy = float(item["net"]) / count if count else 0.0
    return {
        "sample_count": count,
        "wins": int(item["wins"]),
        "posterior_win_rate": posterior,
        "expectancy": expectancy,
        "minimum_samples": minimum,
        "eligible": count >= minimum and posterior > 0.50 and expectancy > 0.0,
    }


def fit_candidate_calibration(
    training_trades: Sequence[Mapping], *, min_samples: int = 8
) -> dict:
    """Fit exact and fallback cohorts from completed training trades only."""
    if min_samples < 1:
        raise ValueError("min_samples must be positive")

    exact = defaultdict(_new_stats)
    direction_session = defaultdict(_new_stats)
    direction_only = defaultdict(_new_stats)
    global_stats = _new_stats()
    valid_trade_count = 0

    for trade in training_trades:
        score = trade.get("candidate_score")
        pnl = trade.get("net_pnl")
        entry_time = trade.get("entry_time")
        direction = str(trade.get("direction") or "").upper()
        if score is None or pnl is None or not entry_time or direction not in {"BUY", "SELL"}:
            continue
        try:
            score_value, pnl_value = float(score), float(pnl)
            if not (0.0 <= score_value <= 100.0) or not isfinite(pnl_value):
                continue
            session = _session(str(entry_time))
        except (TypeError, ValueError, OverflowError):
            continue

        valid_trade_count += 1
        _record(exact, (direction, session, _bucket(score_value)), pnl_value)
        _record(direction_session, (direction, session), pnl_value)
        _record(direction_only, (direction,), pnl_value)
        global_stats["trades"] += 1
        global_stats["wins"] += int(pnl_value > 0)
        global_stats["net"] += pnl_value

    exact_buckets = {
        "|".join(key): _summarize(value, min_samples)
        for key, value in exact.items()
    }
    session_buckets = {
        "|".join(key): _summarize(value, max(min_samples, 12))
        for key, value in direction_session.items()
    }
    direction_buckets = {
        key[0]: _summarize(value, max(min_samples, 20))
        for key, value in direction_only.items()
    }
    global_bucket = _summarize(global_stats, max(min_samples, 30)) if valid_trade_count else None

    return {
        "method": "hierarchical_beta_smoothed_net_expectancy",
        "training_trade_count": valid_trade_count,
        "min_samples": min_samples,
        "buckets": exact_buckets,
        "fallback_buckets": {
            "direction_session": session_buckets,
            "direction": direction_buckets,
            "global": global_bucket,
        },
        "eligible_cohort_counts": {
            "exact": sum(v["eligible"] for v in exact_buckets.values()),
            "direction_session": sum(v["eligible"] for v in session_buckets.values()),
            "direction": sum(v["eligible"] for v in direction_buckets.values()),
            "global": int(bool(global_bucket and global_bucket["eligible"])),
        },
    }


def _resolve_cohort(signal: Mapping, calibration: Mapping) -> tuple[dict | None, str, str]:
    """Return cohort, level and rejection reason.

    Backoff is allowed only while a more-specific cohort is under-sampled or
    absent. A sufficiently sampled cohort with non-positive net expectancy is
    a hard rejection and cannot be overridden by a broader cohort.
    """
    try:
        score = float(signal["candidate_score"])
        direction = str(signal["direction"]).upper()
        session = _session(str(signal.get("entry_time") or signal.get("signal_time")))
        if direction not in {"BUY", "SELL"} or not (0.0 <= score <= 100.0):
            return None, "", "invalid_candidate_metadata"
        exact_key = "|".join((direction, session, _bucket(score)))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, "", "invalid_candidate_metadata"

    exact = (calibration.get("buckets") or {}).get(exact_key)
    if exact is not None:
        if exact["sample_count"] >= exact["minimum_samples"]:
            return (exact, "exact", "") if exact["eligible"] else (None, "exact", "observed_cohort_not_profitable")
    fallbacks = calibration.get("fallback_buckets") or {}

    session_key = "|".join((direction, session))
    session_cohort = (fallbacks.get("direction_session") or {}).get(session_key)
    if session_cohort is not None:
        if session_cohort["sample_count"] >= session_cohort["minimum_samples"]:
            return (
                (session_cohort, "direction_session", "")
                if session_cohort["eligible"]
                else (None, "direction_session", "observed_cohort_not_profitable")
            )

    direction_cohort = (fallbacks.get("direction") or {}).get(direction)
    if direction_cohort is not None:
        if direction_cohort["sample_count"] >= direction_cohort["minimum_samples"]:
            return (
                (direction_cohort, "direction", "")
                if direction_cohort["eligible"]
                else (None, "direction", "observed_cohort_not_profitable")
            )

    global_cohort = fallbacks.get("global")
    if global_cohort is not None and global_cohort["sample_count"] >= global_cohort["minimum_samples"]:
        return (
            (global_cohort, "global", "")
            if global_cohort["eligible"]
            else (None, "global", "observed_cohort_not_profitable")
        )

    return None, "", "insufficient_training_evidence"


def apply_candidate_calibration(
    signals: Sequence[Mapping | None], calibration: Mapping
) -> tuple[list, dict]:
    """Retain only candidates with sufficiently sampled positive training expectancy."""
    output = []
    rejection_reasons = defaultdict(int)
    accepted_levels = defaultdict(int)
    rejected = 0
    unseen = 0

    for signal in signals:
        if signal is None:
            output.append(None)
            continue
        cohort, level, reason = _resolve_cohort(signal, calibration)
        if cohort is None:
            output.append(None)
            rejected += 1
            rejection_reasons[reason] += 1
            if reason == "insufficient_training_evidence":
                unseen += 1
            continue
        accepted_levels[level] += 1
        output.append({
            **dict(signal),
            "empirical_win_rate": cohort["posterior_win_rate"],
            "empirical_expectancy": cohort["expectancy"],
            "calibration_sample_count": cohort["sample_count"],
            "calibration_level": level,
            "calibration_eligible": True,
        })

    return output, {
        "accepted_signals": sum(item is not None for item in output),
        "rejected_signals": rejected,
        "unseen_cohort_rejections": unseen,
        "rejection_reasons": dict(rejection_reasons),
        "accepted_by_calibration_level": dict(accepted_levels),
        "calibrated_cohort_count": (
            sum(bool(v.get("eligible")) for v in (calibration.get("buckets") or {}).values())
            + sum(
                bool(v.get("eligible"))
                for v in (calibration.get("fallback_buckets") or {}).get("direction_session", {}).values()
            )
            + sum(
                bool(v.get("eligible"))
                for v in (calibration.get("fallback_buckets") or {}).get("direction", {}).values()
            )
            + int(bool(
                (calibration.get("fallback_buckets") or {}).get("global", {})
                and (calibration.get("fallback_buckets") or {})["global"].get("eligible")
            ))
        ),
    }
}
