"""Offline signal-only historical replay using repository Dukascopy data.

This diagnostic needs no broker contract profile because it does not calculate PnL,
position size, fills, commissions, or equity. It evaluates the shared single
trend-following decision gate against historical paired BID/ASK bars.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from app.config import config as live_settings
from app.strategies.strategy_manager import manager as live_strategy_manager
from app.services.signal_decision import enabled_strategy_names
from app.services.historical_backtest import build_strategy_signals, validate_closed_bars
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
    decision_trace: list[dict] = []
    strategy_signal_matrix = build_strategy_signals(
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
        return_strategy_signals=True,
        decision_trace=decision_trace,
    )
    signals = [None] * len(frames["M5"])
    for index in range(len(signals)):
        selected_candidates = [
            items[index] for items in strategy_signal_matrix.values()
            if items[index] is not None and items[index].get("selected_for_portfolio") is True
        ]
        if len(selected_candidates) > 1:
            raise ValueError(f"multiple selected strategy candidates at M5 index {index}")
        signals[index] = selected_candidates[0] if selected_candidates else None
    m5 = validate_closed_bars(frames["M5"].to_dict("records"), "M5")
    mask = (m5["open_time"] >= pd.Timestamp(start)) & (m5["open_time"] < pd.Timestamp(end))
    indices = [i for i, keep in enumerate(mask) if keep]
    selected = [signals[i] for i in indices]
    spread_price = (m1["ask_open"] - m1["bid_open"]).astype(float)
    spread_points = spread_price / quote_point
    buy = sum(1 for item in selected if item and item.get("direction") == "BUY")
    sell = sum(1 for item in selected if item and item.get("direction") == "SELL")
    no_signal = len(selected) - buy - sell

    counts = Counter()
    no_trade_reasons = Counter()
    selection_policy_counts = Counter()
    regime_counts = Counter()
    strategy_reason_counts = defaultdict(Counter)
    strategy_stats = {
        name: {
            "candidate_count": 0, "eligible_candidate_count": 0,
            "selected_count": 0, "buy_candidates": 0, "sell_candidates": 0,
            "candidate_reasons": Counter(), "regimes": Counter(), "scores": [],
        }
        for name in strategy_signal_matrix
    }
    audit_events = []
    for index in indices:
        trace = decision_trace[index] if index < len(decision_trace) else {}
        counts["m5_decisions"] += 1
        if trace.get("approved"):
            counts["approved_entries"] += 1
        else:
            counts["no_trade_decisions"] += 1
            no_trade_reasons[trace.get("reason") or "unknown"] += 1
        regime_counts[trace.get("regime") or "UNKNOWN_OR_WARMUP"] += 1
        policy = trace.get("selection_policy") or {}
        selection_policy_counts[policy.get("selection_mode") or trace.get("reason") or "not_evaluated"] += 1
        candidates = trace.get("strategy_candidates") or {}
        votes = trace.get("strategy_votes") or {}
        for strategy_id, vote in votes.items():
            if vote.get("reason"):
                strategy_reason_counts[strategy_id][str(vote["reason"])] += 1
        for strategy_id, candidate in candidates.items():
            stats = strategy_stats.setdefault(strategy_id, {
                "candidate_count": 0, "eligible_candidate_count": 0,
                "selected_count": 0, "buy_candidates": 0, "sell_candidates": 0,
                "candidate_reasons": Counter(), "regimes": Counter(), "scores": [],
            })
            stats["candidate_count"] += 1
            stats["eligible_candidate_count"] += int(bool(candidate.get("selection_eligible")))
            stats["selected_count"] += int(bool(candidate.get("selected_for_portfolio")))
            direction = str(candidate.get("direction") or "").upper()
            stats["buy_candidates"] += int(direction == "BUY")
            stats["sell_candidates"] += int(direction == "SELL")
            stats["candidate_reasons"][str(candidate.get("reason") or "unspecified")] += 1
            stats["regimes"][str(candidate.get("regime") or "UNKNOWN")] += 1
            if candidate.get("candidate_score") is not None:
                stats["scores"].append(float(candidate["candidate_score"]))
        if candidates or trace.get("approved"):
            selected_id = trace.get("selected_strategy")
            selected_candidate = candidates.get(selected_id, {}) if selected_id else {}
            audit_events.append({
                "decision_time": trace.get("decision_time"),
                "direction": trace.get("direction", "HOLD"),
                "approved": bool(trace.get("approved")),
                "decision_reason": trace.get("reason", ""),
                "selected_strategy": selected_id or "",
                "selected_strategy_reason": selected_candidate.get("reason", ""),
                "selected_candidate_score": selected_candidate.get("candidate_score"),
                "selected_confidence": selected_candidate.get("confidence"),
                "regime": trace.get("regime") or "",
                "regime_confidence": trace.get("regime_confidence"),
                "regime_reason": trace.get("regime_reason") or "",
                "selection_mode": policy.get("selection_mode") or "",
                                "strategy_candidates_json": json.dumps(candidates, ensure_ascii=False, separators=(",", ":")),
                "regime_evidence_json": json.dumps(trace.get("regime_evidence") or {}, ensure_ascii=False, separators=(",", ":")),
            })

    normalized_strategy_stats = {}
    for strategy_id, stats in strategy_stats.items():
        scores = stats.pop("scores")
        normalized_strategy_stats[strategy_id] = {
            **{key: value for key, value in stats.items() if key not in {"candidate_reasons", "regimes"}},
            "candidate_reasons": dict(stats["candidate_reasons"]),
            "regimes": dict(stats["regimes"]),
            "mean_candidate_score": sum(scores) / len(scores) if scores else None,
            "minimum_candidate_score_observed": min(scores) if scores else None,
            "maximum_candidate_score_observed": max(scores) if scores else None,
            "score_interpretation": "heuristic ranking score, not a calibrated win probability",
        }
    decision_audit = {
        "decision_count": counts["m5_decisions"],
        "approved_entry_decisions": counts["approved_entries"],
        "no_trade_decisions": counts["no_trade_decisions"],
        "selected_strategy_counts": dict(Counter(row["selected_strategy"] for row in audit_events if row["approved"])),
        "no_trade_reason_counts": dict(no_trade_reasons),
        "selection_policy_reason_counts": dict(selection_policy_counts),
        "market_regime_counts": dict(regime_counts),
        "per_strategy": normalized_strategy_stats,
        "per_strategy_non_candidate_reason_counts": {key: dict(value) for key, value in strategy_reason_counts.items()},
        "explanation_contract": {
            "why_entry": "decision_reason + selected_strategy_reason + regime evidence + candidate evidence in event ledger",
            "why_strategy_selected": "single trend-following candidate quality score, eligibility and H1/M15/M5 evidence; no cross-strategy arbitration",
            "score_warning": "candidate_score is a heuristic ranking score, not a win probability",
        },
    }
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
        "decision_audit": decision_audit,
        "decision_audit_events": audit_events,
        "profitability_evidence": {
            "status": "BLOCKED_UNVERIFIED_BROKER_COSTS_AND_CONTRACT",
            "pnl_calculated": False,
            "reason": "Signal replay cannot establish net profitability. The exact target MT5 broker/account profiles still lack verified contract, commission, slippage and swap evidence.",
        },
        "signal_summary": {
            "buy_signals": buy,
            "sell_signals": sell,
            "no_signal_or_veto": no_signal,
            "signal_rate_pct": (buy + sell) / len(selected) * 100 if selected else 0.0,
            "policy": "trend_following_only; one alpha candidate; no cross-strategy consensus; closed-candle, regime, spread and account-risk gates remain independent",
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
            events = report.pop("decision_audit_events", [])
            destination.write_text(json.dumps(report, indent=2), encoding="utf-8")
            audit_path = args.output_dir / f"{symbol}_DECISION_AUDIT_{args.start:%Y%m%d}_{args.end:%Y%m%d}.csv.gz"
            # Keep the CSV schema aligned with the decision-audit event contract.
            # Derive it from the emitted records so newly added event fields cannot
            # silently break DictWriter with extrasaction="raise".
            audit_fields = list(dict.fromkeys(
                key for event in events for key in event
            )) if events else [
                "decision_time", "direction", "approved", "decision_reason",
                "selected_strategy", "selected_strategy_reason", "selected_candidate_score",
                "selected_confidence", "regime", "regime_confidence", "regime_reason",
                "selection_mode", "strategy_candidates_json", "regime_evidence_json",
            ]
            with gzip.open(audit_path, "wt", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=audit_fields)
                writer.writeheader()
                writer.writerows(events)
            print(json.dumps({
                "symbol": symbol, "report": str(destination),
                "decision_audit": report["decision_audit"],
                "event_ledger": str(audit_path),
                "profitability_evidence": report["profitability_evidence"],
            }, ensure_ascii=False))
        except Exception as exc:
            errors.append((symbol, str(exc)))
            print(json.dumps({"symbol": symbol, "error": str(exc)}))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
