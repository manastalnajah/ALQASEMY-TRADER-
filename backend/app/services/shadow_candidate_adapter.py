"""Adapters and research-dataset construction for shadow outcomes."""
from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_left
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping, Sequence

from app.services.shadow_outcome_engine import (
    PRIMARY_HORIZON_BARS,
    ShadowCostProfile,
    evaluate_shadow_outcome,
)

FINAL_STATES = (
    "TAKE_PROFIT",
    "STOP_LOSS",
    "TIME",
    "ENTRY_DELAYED_BY_CLOSURE",
    "ENTRY_GAP_INVALIDATED",
    "CENSORED_END_OF_DATA",
    "INVALID",
)
MATCH_FIELDS = ("symbol", "strategy_id", "signal_time", "direction")

_REQUIRED_PROFILE = (
    "point", "tick_size", "tick_value_per_lot", "volume_min",
    "volume_max", "volume_step", "slippage_price_per_side",
    "commission_per_lot_round_turn",
)
_POSITIVE_PROFILE = (
    "point", "tick_size", "tick_value_per_lot", "volume_min",
    "volume_max", "volume_step",
)
_NON_NEGATIVE_PROFILE = (
    "slippage_price_per_side", "commission_per_lot_round_turn",
)
_PROFILE_ALIASES = {
    "tick_value_per_lot": (
        "tick_value_per_lot",
        "tick_value_per_lot_account_currency",
    ),
    "commission_per_lot_round_turn": (
        "commission_per_lot_round_turn",
        "commission_per_lot_round_turn_account_currency",
        "commission_per_lot_round_turn_usd",
    ),
}


def _parse_utc(value: object) -> datetime:
    if value is None or not str(value).strip():
        raise ValueError("timestamp_missing")
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError("timestamp_invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp_timezone_missing")
    return parsed.astimezone(timezone.utc)


def _iso_utc(value: object) -> str:
    return _parse_utc(value).isoformat()


def convert_candle_open_time(candle: Mapping) -> dict:
    if not isinstance(candle, Mapping):
        raise ValueError("candle must be a mapping")
    if candle.get("open_time") is None:
        raise ValueError("open_time_missing")
    stamp = _parse_utc(candle["open_time"])
    result = dict(candle)
    if result.get("time") is not None:
        if _parse_utc(result["time"]) != stamp:
            raise ValueError("conflicting_time_and_open_time")
    result["time"] = stamp.isoformat()
    return result


def convert_candles(candles: Sequence[Mapping]) -> list[dict]:
    """Convert while preserving input order; reject disorder and duplicates."""
    converted = []
    previous = None
    for candle in candles:
        item = convert_candle_open_time(candle)
        stamp = _parse_utc(item["time"])
        if previous is not None and stamp <= previous:
            if stamp == previous:
                raise ValueError("duplicate_candle_timestamp")
            raise ValueError("candles_not_chronological")
        converted.append(item)
        previous = stamp
    return converted


def _profile_value(item: Mapping, canonical: str):
    for key in _PROFILE_ALIASES.get(canonical, (canonical,)):
        if key in item:
            return item[key]
    return None


def _finite_profile_number(symbol: str, key: str, value: object) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{symbol}.{key} must be numeric") from exc
    if not math.isfinite(number):
        raise ValueError(f"{symbol}.{key} must be finite")
    if key in _POSITIVE_PROFILE and number <= 0:
        raise ValueError(f"{symbol}.{key} must be greater than zero")
    if key in _NON_NEGATIVE_PROFILE and number < 0:
        raise ValueError(f"{symbol}.{key} cannot be negative")
    return number


def load_cost_profile(path: str | Path, symbol: str) -> tuple[ShadowCostProfile, dict]:
    path = Path(path)
    raw = path.read_bytes()
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid_profile_json: {exc}") from exc

    profiles = document.get("symbols") if isinstance(document, dict) else None
    if not isinstance(profiles, dict):
        raise ValueError("profile JSON must contain a symbols object")

    normalized = {str(key).upper(): value for key, value in profiles.items()}
    symbol = str(symbol).strip().upper()
    item = normalized.get(symbol)
    if not isinstance(item, dict):
        raise ValueError(f"missing broker profile for {symbol}")

    values = {}
    missing = []
    for key in _REQUIRED_PROFILE:
        value = _profile_value(item, key)
        if value is None:
            missing.append(key)
        else:
            values[key] = _finite_profile_number(symbol, key, value)
    if missing:
        raise ValueError(
            f"{symbol} broker profile is incomplete: {', '.join(missing)}"
        )
    if values["volume_max"] < values["volume_min"]:
        raise ValueError(f"{symbol} volume_max is below volume_min")

    optional_values = {}
    for key in ("spread_price", "max_volume"):
        value = item.get(key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{symbol}.{key} must be numeric") from exc
        if not math.isfinite(number) or number < 0:
            raise ValueError(f"{symbol}.{key} must be finite and non-negative")
        if key == "max_volume" and number <= 0:
            raise ValueError(f"{symbol}.{key} must be greater than zero")
        optional_values[key] = number

    profile_id = str(
        document.get("profile_name")
        or document.get("_meta", {}).get("profile_name")
        or path.stem
    )
    profile_version = str(document.get("profile_version") or "unspecified")
    costs = ShadowCostProfile(
        profile_id=profile_id,
        profile_version=profile_version,
        tick_size=values["tick_size"],
        tick_value_per_lot=values["tick_value_per_lot"],
        commission_per_lot_round_turn=values["commission_per_lot_round_turn"],
        slippage_price_per_side=values["slippage_price_per_side"],
    )
    costs.validate()

    return costs, {
        "profile_path": str(path),
        "profile_sha256": hashlib.sha256(raw).hexdigest(),
        "profile_id": profile_id,
        "profile_version": profile_version,
        "symbol": symbol,
        "values": {**values, **optional_values},
        "scenario_name": str(item.get("scenario_name") or "unspecified"),
    }


def build_candidate_records(
    source_candidates: Sequence[Mapping],
    *,
    feed_key: str,
    symbol: str,
    timeframe: str = "M5",
    candidate_payload_version: str = "shadow-candidate-v1",
) -> list[dict]:
    """Copy candidate records; preserve signal_time exactly as supplied.

    Time parsing is intentionally deferred to per-candidate evaluation so one
    malformed candidate cannot abort the entire research dataset.
    """
    records = []
    for source in source_candidates:
        if not isinstance(source, Mapping):
            raise ValueError("candidate must be a mapping")
        item = dict(source)
        item["feed_key"] = item.get("feed_key") or feed_key
        item["symbol"] = str(item.get("symbol") or symbol).strip().upper()
        item["timeframe"] = item.get("timeframe") or timeframe
        item["candidate_payload_version"] = (
            item.get("candidate_payload_version") or candidate_payload_version
        )
        # Do not parse, normalize, or discard malformed signal_time values here.
        item["direction"] = str(item.get("direction") or "").strip().upper()
        item.setdefault("selection_eligible", False)
        item.setdefault("selected_for_portfolio", False)
        item.setdefault("executed_by_portfolio", False)
        item.setdefault("portfolio_not_executed_reason", None)
        if "entry_reference" not in item:
            item["entry_reference"] = None
        records.append(item)
    return records


def composite_match_key(record: Mapping) -> tuple | None:
    """Exact key; malformed/missing fields return None, never raise."""
    try:
        values = []
        for field in MATCH_FIELDS:
            value = record.get(field)
            if value is None or str(value).strip() == "":
                return None
            if field == "symbol":
                value = str(value).strip().upper()
            elif field == "direction":
                value = str(value).strip().upper()
            elif field == "signal_time":
                value = _iso_utc(value)
            else:
                value = str(value).strip()
            values.append(value)
        return tuple(values)
    except (TypeError, ValueError, OverflowError):
        return None


def _index_by_composite_key(records: Sequence[Mapping]) -> tuple[dict, set]:
    index = {}
    duplicates = set()
    for position, record in enumerate(records):
        key = composite_match_key(record)
        if key is None:
            continue
        if key in index:
            duplicates.add(key)
        else:
            index[key] = position
    return index, duplicates


def reconcile_portfolio_trades(
    candidates: Sequence[Mapping],
    trades: Sequence[Mapping],
    outcomes: Sequence[Mapping] | None = None,
) -> dict:
    candidate_index, candidate_duplicates = _index_by_composite_key(candidates)
    trade_index, trade_duplicates = _index_by_composite_key(trades)
    matched = []
    unmatched_candidates = []
    unmatched_trades = []

    for key, candidate_position in candidate_index.items():
        if key in candidate_duplicates:
            continue
        if key in trade_index and key not in trade_duplicates:
            matched.append({
                "candidate_index": candidate_position,
                "trade_index": trade_index[key],
                "match_key": list(key),
            })
        else:
            unmatched_candidates.append(candidate_position)

    for key, trade_position in trade_index.items():
        if key in trade_duplicates:
            continue
        if key not in candidate_index or key in candidate_duplicates:
            unmatched_trades.append(trade_position)

    outcome_counts = {}
    invalid_reasons = {}
    for outcome in outcomes or ():
        status = str(outcome.get("status") or "UNKNOWN").upper()
        outcome_counts[status] = outcome_counts.get(status, 0) + 1
        if status == "INVALID":
            reason = str(outcome.get("invalid_reason") or "unspecified")
            invalid_reasons[reason] = invalid_reasons.get(reason, 0) + 1

    return {
        "match_key_fields": list(MATCH_FIELDS),
        "candidate_count": len(candidates),
        "trade_count": len(trades),
        "matched_count": len(matched),
        "unmatched_candidate_indices": unmatched_candidates,
        "unmatched_trade_indices": unmatched_trades,
        "duplicate_candidate_keys": [
            list(key) for key in sorted(candidate_duplicates)
        ],
        "duplicate_trade_keys": [
            list(key) for key in sorted(trade_duplicates)
        ],
        "ambiguous_candidate_key_count": len(candidate_duplicates),
        "ambiguous_trade_key_count": len(trade_duplicates),
        "outcome_status_counts": outcome_counts,
        "invalid_reason_counts": invalid_reasons,
        "matches": matched,
    }


def build_candle_time_index(candles: Sequence[Mapping]) -> dict:
    converted = convert_candles(candles)
    return {
        "candles": tuple(converted),
        "times": tuple(_parse_utc(item["time"]) for item in converted),
    }


def _bars_for_candidate(
    candidate: Mapping,
    candle_index: Mapping,
    *,
    horizon_bars: int = PRIMARY_HORIZON_BARS,
) -> list[dict]:
    signal_time = _parse_utc(candidate.get("signal_time"))
    times = candle_index["times"]
    candles = candle_index["candles"]
    start = bisect_left(times, signal_time)
    if start >= len(times) or times[start] != signal_time:
        return []
    return list(candles[start:start + horizon_bars + 2])


def _invalid_outcome(candidate: Mapping, reason: str) -> dict:
    return {
        "schema_version": "shadow-outcome-v1",
        "labeler_version": "triple-barrier-m5-288-v1",
        "candidate_id": None,
        "signal_time": candidate.get("signal_time"),
        "symbol": candidate.get("symbol"),
        "direction": candidate.get("direction"),
        "status": "INVALID",
        "invalid_reason": reason,
        "exit_reason": reason,
        "exit_time": None,
        "label_available_at": None,
        "target_price": candidate.get("target_price"),
        "intrabar_ambiguous": False,
        "selection_eligible": bool(candidate.get("selection_eligible", False)),
        "selected_for_portfolio": bool(candidate.get("selected_for_portfolio", False)),
        "executed_by_portfolio": bool(candidate.get("executed_by_portfolio", False)),
        "portfolio_not_executed_reason": candidate.get(
            "portfolio_not_executed_reason"
        ),
    }


def evaluate_candidate_records(
    candidates: Sequence[Mapping],
    candle_indexes: Mapping[str, Mapping],
    cost_profiles: Mapping[str, ShadowCostProfile],
    *,
    horizon_bars: int = PRIMARY_HORIZON_BARS,
) -> list[dict]:
    outcomes = []
    for candidate in candidates:
        raw_signal_time = candidate.get("signal_time")
        if raw_signal_time is None or not str(raw_signal_time).strip():
            outcomes.append(
                _invalid_outcome(candidate, "candidate_invalid_signal_time_missing")
            )
            continue
        try:
            _parse_utc(raw_signal_time)
        except ValueError:
            outcomes.append(
                _invalid_outcome(candidate, "candidate_invalid_signal_time_invalid")
            )
            continue

        symbol = str(candidate.get("symbol") or "").upper()
        index = candle_indexes.get(symbol)
        if index is None or not index.get("candles"):
            outcomes.append(
                _invalid_outcome(
                    candidate, "candidate_invalid_candles_missing_for_symbol"
                )
            )
            continue

        try:
            bars = _bars_for_candidate(
                candidate, index, horizon_bars=horizon_bars
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            outcomes.append(
                _invalid_outcome(candidate, "candidate_invalid_signal_time_invalid")
            )
            continue

        if not bars:
            outcomes.append(
                _invalid_outcome(candidate, "candidate_invalid_signal_bar_missing")
            )
            continue

        costs = cost_profiles.get(symbol)
        if costs is None:
            outcomes.append(
                _invalid_outcome(candidate, "candidate_invalid_cost_profile_missing")
            )
            continue

        try:
            outcomes.append(
                evaluate_shadow_outcome(
                    candidate, bars, costs, horizon_bars=horizon_bars
                )
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            # Keep the one-outcome-per-candidate invariant for malformed input.
            outcomes.append(
                _invalid_outcome(candidate, "candidate_invalid_evaluation_input")
            )
    return outcomes


def build_research_dataset(
    source_candidates: Sequence[Mapping],
    candles_by_symbol: Mapping[str, Sequence[Mapping]],
    cost_profiles: Mapping[str, ShadowCostProfile],
    *,
    trades: Sequence[Mapping] = (),
    feed_key: str = "repository:historical",
    timeframe: str = "M5",
    horizon_bars: int = PRIMARY_HORIZON_BARS,
) -> dict:
    candidates = build_candidate_records(
        source_candidates,
        feed_key=feed_key,
        symbol=(
            str(source_candidates[0].get("symbol") or "").upper()
            if source_candidates else ""
        ),
        timeframe=timeframe,
    )
    indexes = {
        str(symbol).upper(): build_candle_time_index(candles)
        for symbol, candles in candles_by_symbol.items()
    }
    outcomes = evaluate_candidate_records(
        candidates, indexes, cost_profiles, horizon_bars=horizon_bars
    )
    reconciliation = reconcile_portfolio_trades(candidates, trades, outcomes)

    status_counts = {state: 0 for state in FINAL_STATES}
    for outcome in outcomes:
        status = str(outcome.get("status") or "INVALID").upper()
        status_counts[status] = status_counts.get(status, 0) + 1
    if sum(status_counts.values()) != len(candidates):
        raise AssertionError("terminal outcome counts do not equal candidate count")

    summary = {
        "candidate_count": len(candidates),
        "outcome_count": len(outcomes),
        "terminal_state_counts": status_counts,
        "horizon_bars": horizon_bars,
    }
    return {
        "candidates": candidates,
        "outcomes": outcomes,
        "reconciliation": reconciliation,
        "summary": summary,
    }
