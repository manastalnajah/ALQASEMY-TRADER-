"""Leakage-safe empirical calibration for historical strategy candidates.

Calibration is fitted only on trades whose exits are inside the training window.
Sparse buckets are deliberately ineligible; the heuristic candidate score is never
relabelled as a probability without sufficient realized observations.
"""
from __future__ import annotations

from collections import defaultdict
from math import floor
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


def fit_candidate_calibration(
    training_trades: Sequence[Mapping], *, min_samples: int = 8
) -> dict:
    """Fit direction/session/score cohorts from completed training trades only."""
    if min_samples < 1:
        raise ValueError("min_samples must be positive")
    groups = defaultdict(lambda: {"trades": 0, "wins": 0, "net": 0.0})
    for trade in training_trades:
        score = trade.get("candidate_score")
        pnl = trade.get("net_pnl")
        entry_time = trade.get("entry_time")
        direction = str(trade.get("direction") or "").upper()
        if score is None or pnl is None or not entry_time or direction not in {"BUY", "SELL"}:
            continue
        try:
            score, pnl = float(score), float(pnl)
            if not (0 <= score <= 100) or not __import__("math").isfinite(pnl):
                continue
            session = _session(str(entry_time))
        except (TypeError, ValueError, OverflowError):
            continue
        key = (direction, session, _bucket(score))
        groups[key]["trades"] += 1
        groups[key]["wins"] += int(pnl > 0)
        groups[key]["net"] += pnl

    buckets = {}
    for (direction, session, score_bucket), item in groups.items():
        count = item["trades"]
        # Beta(1,1) smoothing prevents tiny samples from reporting 0% or 100%.
        posterior_win_rate = (item["wins"] + 1.0) / (count + 2.0)
        expectancy = item["net"] / count
        eligible = count >= min_samples and posterior_win_rate > 0.50 and expectancy > 0
        buckets["|".join((direction, session, score_bucket))] = {
            "sample_count": count,
            "wins": item["wins"],
            "posterior_win_rate": posterior_win_rate,
            "expectancy": expectancy,
            "eligible": eligible,
        }
    return {
        "method": "beta_binomial_by_direction_utc_session_score_bucket",
        "min_samples": min_samples,
        "training_trade_count": sum(item["trades"] for item in groups.values()),
        "buckets": buckets,
    }


def apply_candidate_calibration(
    signals: Sequence[Mapping | None], calibration: Mapping
) -> tuple[list, dict]:
    """Keep only candidates supported by a profitable, adequately sampled train cohort."""
    buckets = calibration.get("buckets") or {}
    output = []
    rejected = 0
    unseen = 0
    for signal in signals:
        if signal is None:
            output.append(None)
            continue
        try:
            score = float(signal["candidate_score"])
            direction = str(signal["direction"]).upper()
            session = _session(str(signal.get("entry_time") or signal.get("signal_time")))
            key = "|".join((direction, session, _bucket(score)))
        except (KeyError, TypeError, ValueError, OverflowError):
            output.append(None)
            rejected += 1
            continue
        cohort = buckets.get(key)
        if cohort is None:
            output.append(None)
            rejected += 1
            unseen += 1
            continue
        if not cohort.get("eligible"):
            output.append(None)
            rejected += 1
            continue
        output.append({
            **dict(signal),
            "empirical_win_rate": cohort["posterior_win_rate"],
            "empirical_expectancy": cohort["expectancy"],
            "calibration_sample_count": cohort["sample_count"],
            "calibration_eligible": True,
        })
    return output, {
        "accepted_signals": sum(item is not None for item in output),
        "rejected_signals": rejected,
        "unseen_cohort_rejections": unseen,
        "calibrated_cohort_count": sum(bool(v.get("eligible")) for v in buckets.values()),
    }
