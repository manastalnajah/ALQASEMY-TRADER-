"""Historical MT5-candle replay using the complete shared live decision gate.

This module is read-only: it loads closed OHLC bars and symbol contract specs,
replays signals on expanding prefixes, and never creates trading commands.
Historical spread/slippage/commission must be supplied per symbol.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Mapping

import numpy as np
import math
import pandas as pd
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.indicators.atr import calculate_atr
from app.services.backtesting import BacktestConfig, run_backtest, walk_forward_splits
from app.services.candidate_calibration import fit_candidate_calibration, apply_candidate_calibration
from app.services.market_structure_engine import MarketStructureEngine
from app.services.quant_analyzer import QuantAnalyzer
from app.services.signal_decision import evaluate_signal_decision, enabled_strategy_names
from app.services.strategy_context import apply_closed_candle_strategy_context
from app.services.regime_strategy_engine import StrategyRegistry
from app.services.market_pricing import spread_points_to_pips
from app.services.market_sessions import MARKET_OPEN_SQL


_TIMEFRAME_MINUTES = {"M5": 5, "M15": 15, "H1": 60}

# Keep these windows aligned with strategy_evaluator.py's live closed-bar queries.
LIVE_M5_CANDLE_LIMIT = 500
LIVE_M15_CANDLE_LIMIT = 100
LIVE_H1_CANDLE_LIMIT = 100


def _utc(value):
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        return stamp.tz_localize("UTC")
    return stamp.tz_convert("UTC")


def validate_closed_bars(rows, timeframe: str):
    """Normalize and validate MT5 bars; reject duplicates, disorder and bad OHLC."""
    if timeframe not in _TIMEFRAME_MINUTES:
        raise ValueError(f"unsupported timeframe: {timeframe}")
    frame = pd.DataFrame([dict(row) for row in rows])
    required = {"open_time", "open", "high", "low", "close"}
    if frame.empty or not required.issubset(frame.columns):
        raise ValueError("historical candle set is empty or missing OHLC fields")
    frame["open_time"] = frame["open_time"].map(_utc)
    for key in ("open", "high", "low", "close"):
        frame[key] = pd.to_numeric(frame[key], errors="coerce")
    if "volume" not in frame:
        frame["volume"] = 0
    frame["volume"] = pd.to_numeric(frame["volume"], errors="coerce").fillna(0)
    quote_columns = [
        "bid_open", "bid_high", "bid_low", "bid_close",
        "ask_open", "ask_high", "ask_low", "ask_close",
    ]
    present_quote_columns = [key for key in quote_columns if key in frame.columns]
    if present_quote_columns and len(present_quote_columns) != len(quote_columns):
        raise ValueError("historical BID/ASK data must include all eight OHLC fields")
    if present_quote_columns:
        complete_quotes = frame[quote_columns].notna().all(axis=1)
        any_quote_value = frame[quote_columns].notna().any(axis=1)
        if any_quote_value.any() and not complete_quotes.all():
            raise ValueError("historical BID/ASK coverage is incomplete within timeframe")
        if complete_quotes.all():
            for key in quote_columns:
                frame[key] = pd.to_numeric(frame[key], errors="coerce")
            quote_prices = frame[quote_columns]
            if quote_prices.isna().any().any() or (quote_prices <= 0).any().any():
                raise ValueError("non-positive or non-numeric historical BID/ASK OHLC")
            for side in ("bid", "ask"):
                opening, high, low, closing = (
                    frame[f"{side}_{part}"] for part in ("open", "high", "low", "close")
                )
                invalid_side = (high < pd.concat([opening, closing, low], axis=1).max(axis=1)) | (
                    low > pd.concat([opening, closing, high], axis=1).min(axis=1)
                )
                if invalid_side.any():
                    raise ValueError(f"inconsistent historical {side.upper()} OHLC")
            for part in ("open", "high", "low", "close"):
                if (frame[f"ask_{part}"] < frame[f"bid_{part}"]).any():
                    raise ValueError("historical ASK quote below BID quote")
    frame = frame.sort_values("open_time").reset_index(drop=True)
    if frame["open_time"].duplicated().any():
        raise ValueError("duplicate candle timestamps")
    prices = frame[["open", "high", "low", "close"]]
    if prices.isna().any().any() or (prices <= 0).any().any():
        raise ValueError("non-positive or non-numeric OHLC")
    invalid = (frame["high"] < frame[["open", "close", "low"]].max(axis=1)) | (
        frame["low"] > frame[["open", "close", "high"]].min(axis=1)
    )
    if invalid.any():
        raise ValueError("inconsistent OHLC range")
    frame["close_time"] = frame["open_time"] + pd.to_timedelta(
        _TIMEFRAME_MINUTES[timeframe], unit="m"
    )
    return frame


def resolve_historical_data_source(rows_by_timeframe):
    """Require non-empty, source-homogeneous and matching M5/M15/H1 datasets."""
    source_by_timeframe = {}
    for timeframe in ("M5", "M15", "H1"):
        rows = rows_by_timeframe.get(timeframe) or []
        sources = {
            str(row.get("data_source") or "LEGACY").upper() for row in rows
        }
        if len(sources) != 1:
            raise ValueError(
                f"{timeframe} candles are empty or mix data sources: "
                f"{sorted(sources)}"
            )
        source_by_timeframe[timeframe] = sources.pop()
    if len(set(source_by_timeframe.values())) != 1:
        raise ValueError(
            "M5/M15/H1 candles must use the same data source; "
            f"found {source_by_timeframe}"
        )
    return source_by_timeframe["M5"]


def _effective_backtest_volume_cap(broker_max_volume: float, account_symbol_cap: float) -> float:
    values = (float(broker_max_volume), float(account_symbol_cap))
    if not all(math.isfinite(value) and value > 0 for value in values):
        raise ValueError("broker and account volume caps must be positive and finite")
    return min(values)


def _as_candles(frame):
    base_fields = {"open_time", "close_time", "open", "high", "low", "close", "volume"}
    quote_fields = {
        "bid_open", "bid_high", "bid_low", "bid_close",
        "ask_open", "ask_high", "ask_low", "ask_close",
    }
    candles = []
    for row in frame.to_dict("records"):
        item = {
            key: (value.isoformat() if key in {"open_time", "close_time"}
                  else float(value) if key != "volume" else int(value))
            for key, value in row.items() if key in base_fields
        }
        for key in quote_fields:
            value = row.get(key)
            if value is not None and not pd.isna(value):
                item[key] = float(value)
        item["time"] = item["open_time"]
        candles.append(item)
    return candles


def build_historical_market_snapshot(
    symbol: str, current, candles_m5, candles_m15, candles_h1, *,
    point: float, max_spread_points: float, broker_key: str,
    server_key: str, feed_key: str, spread_fallback_price: float,
    digits: int | None = None, max_spread_pips: float = 3.5,
):
    """Build the canonical feed identity and closed-candle market snapshot.

    Both the signal replay and rejection diagnostics call this helper so their
    strategy engine inputs, quote fields, spread units and snapshot IDs cannot drift.
    """
    if point <= 0 or spread_fallback_price < 0:
        raise ValueError("invalid historical quote point or fallback spread")
    candle_time = current["open_time"].isoformat()
    snapshot_id = f"{broker_key}|{server_key}|{feed_key}|{symbol}|M5|{candle_time}"
    # The decision is made after the M5 bar closes. Use the close-side BID/ASK
    # spread for the decision snapshot; opening spread belongs to a different
    # instant and must never be mixed with closing quote prices.
    close = float(current["close"])
    bid_close = current.get("bid_close")
    ask_close = current.get("ask_close")
    has_close_quote = pd.notna(bid_close) and pd.notna(ask_close)
    observed_spread = (
        float(ask_close) - float(bid_close)
        if has_close_quote else float(spread_fallback_price)
    )
    if observed_spread < 0:
        raise ValueError("historical ASK close below BID close")
    half_spread = observed_spread / 2.0
    market = {
        "symbol": symbol, "broker_key": broker_key, "server_key": server_key,
        "feed_key": feed_key, "timeframe": "M5", "point": float(point),
        "bid": float(bid_close) if pd.notna(bid_close) else close - half_spread,
        "ask": float(ask_close) if pd.notna(ask_close) else close + half_spread,
        "candles": candles_m5, "candles_m15": candles_m15,
        "candles_h1": candles_h1,
        "spread_points": observed_spread / point,
        "max_spread_points": float(max_spread_points),
        "spread_pips": spread_points_to_pips(observed_spread / point, point, digits, symbol),
        "max_spread_pips": float(max_spread_pips),
    }
    apply_closed_candle_strategy_context(market, candles_m5, point)
    return market, snapshot_id, candle_time


def build_strategy_signals(
    m5_rows, m15_rows, h1_rows, symbol: str,
    spread_price: float, point: float, max_spread_points: float | None = None,
    atr_sl_multiplier: float | None = None, reward_risk: float | None = None,
    *, strategy_manager=None, settings=None, feed_key: str = "legacy",
    broker_key: str = "", server_key: str = "", digits: int | None = None,
    max_spread_pips: float | None = None,
    return_strategy_signals: bool = False,
    decision_trace: list[dict] | None = None,
):
    """Generate trend-only research signals through the same fail-closed live gate.

    Each decision sees only closed candles. The strategy manager and settings
    default to the same singletons used by strategy_evaluator, but can be injected
    in tests without database, broker, or order-execution dependencies.
    """
    if point <= 0:
        raise ValueError("symbol point specification is required")
    if strategy_manager is None or settings is None:
        from app.config import config as live_settings
        from app.strategies.strategy_manager import manager as live_strategy_manager
        settings = settings or live_settings
        strategy_manager = strategy_manager or live_strategy_manager

    max_spread_points = (
        float(getattr(settings, "max_spread_points", 35.0))
        if max_spread_points is None else float(max_spread_points)
    )
    max_spread_pips = (
        float(getattr(settings, "max_spread_pips", 3.5))
        if max_spread_pips is None else float(max_spread_pips)
    )
    atr_sl_multiplier = (
        float(getattr(settings, "atr_sl_multiplier", 1.5))
        if atr_sl_multiplier is None else float(atr_sl_multiplier)
    )
    reward_risk = (
        float(getattr(settings, "reward_risk", 2.0))
        if reward_risk is None else float(reward_risk)
    )
    if spread_price < 0 or atr_sl_multiplier <= 0 or reward_risk <= 0 or max_spread_points < 0 or not math.isfinite(max_spread_pips) or max_spread_pips <= 0:
        raise ValueError("invalid spread or stop configuration")

    m5 = validate_closed_bars(m5_rows, "M5")
    m15 = validate_closed_bars(m15_rows, "M15")
    h1 = validate_closed_bars(h1_rows, "H1")
    quant = QuantAnalyzer()
    structure_engine = MarketStructureEngine(quant)
    # Precompute sorted close-time arrays once. Re-filtering every higher-timeframe
    # dataframe for every M5 candle made multi-year replay quadratic in row count.
    m15_close_times = m15["close_time"].to_numpy(dtype="datetime64[ns]")
    h1_close_times = h1["close_time"].to_numpy(dtype="datetime64[ns]")
    signals = [None] * len(m5)
    strategy_signal_matrix: dict[str, list] = {
        spec.strategy_id: [None] * len(m5) for spec in StrategyRegistry().specs()
    }
    for i in range(len(m5)):
        current = m5.iloc[i]
        decision_time = current["close_time"]
        decision_ns = decision_time.to_datetime64()
        m15_end = int(np.searchsorted(m15_close_times, decision_ns, side="right"))
        h1_end = int(np.searchsorted(h1_close_times, decision_ns, side="right"))
        closed_m15 = m15.iloc[max(0, m15_end - LIVE_M15_CANDLE_LIMIT):m15_end]
        closed_h1 = h1.iloc[max(0, h1_end - LIVE_H1_CANDLE_LIMIT):h1_end]
        window_m5 = m5.iloc[max(0, i - LIVE_M5_CANDLE_LIMIT + 1):i + 1]
        if len(window_m5) < 60 or len(closed_m15) < 60 or len(closed_h1) < 60:
            if decision_trace is not None:
                decision_trace.append({
                    "decision_time": decision_time.isoformat(),
                    "decision_status": "warmup_insufficient_closed_bars",
                    "approved": False, "direction": "HOLD", "selected_strategy": None,
                    "reason": "insufficient_closed_candle_warmup",
                    "regime": None, "regime_confidence": None,
                    "strategy_candidates": {}, "strategy_votes": {},
                    "selection_policy": {},
                })
            continue
        candles_m5 = _as_candles(window_m5)
        candles_m15 = _as_candles(closed_m15)
        candles_h1 = _as_candles(closed_h1)
        # Match live evaluation: quantitative persistence is measured on
        # the closed H1 context, not the faster M5 execution series.
        h1_closes = [float(x) for x in closed_h1["close"]]
        quant_report = quant.analyze_single_asset(h1_closes)
        structure = structure_engine.analyze_structure(candles_h1, candles_m15, candles_m5)
        market, snapshot, candle_time = build_historical_market_snapshot(
            symbol, current, candles_m5, candles_m15, candles_h1,
            point=point, max_spread_points=max_spread_points,
            broker_key=broker_key, server_key=server_key, feed_key=feed_key,
            spread_fallback_price=spread_price, digits=digits,
            max_spread_pips=max_spread_pips,
        )
        decision = evaluate_signal_decision(
            market, structure, quant_report, snapshot, candle_time,
            strategy_manager=strategy_manager, settings=settings,
        )
        candidates = decision.get("strategy_candidates") or {}
        if decision_trace is not None:
            regime = decision.get("regime") or {}
            decision_trace.append({
                "decision_time": decision_time.isoformat(),
                "decision_status": "evaluated",
                "approved": bool(decision.get("approved")),
                "direction": str(decision.get("direction") or "HOLD"),
                "selected_strategy": decision.get("selected_strategy"),
                "reason": str(decision.get("reason") or ""),
                "regime": regime.get("name"),
                "regime_confidence": regime.get("confidence"),
                "regime_reason": regime.get("reason"),
                "regime_evidence": dict(regime.get("evidence") or {}),
                "strategy_candidates": candidates,
                "strategy_votes": decision.get("strategy_votes") or {},
                "selection_policy": decision.get("selection_policy") or {},
            })
        for strategy_id, candidate in candidates.items():
            direction = str(candidate.get("direction") or "").upper()
            entry_ref = float(candidate.get("entry_reference") or 0.0)
            stop_ref = float(candidate.get("invalidation_reference") or 0.0)
            target_ref = float(candidate.get("target_reference") or 0.0)
            if direction not in {"BUY", "SELL"} or min(entry_ref, stop_ref, target_ref) <= 0:
                continue
            stop_distance = entry_ref - stop_ref if direction == "BUY" else stop_ref - entry_ref
            target_distance = target_ref - entry_ref if direction == "BUY" else entry_ref - target_ref
            if stop_distance <= 0 or target_distance <= 0:
                continue
            matrix = strategy_signal_matrix.get(strategy_id)
            if matrix is None:
                continue
            matrix[i] = {
                "direction": direction,
                "stop_distance": stop_distance,
                "target_distance": target_distance,
                # Keep strategy-authored structural levels absolute. The simulator
                # will reject a next-bar gap that has already invalidated this setup.
                "stop_price": stop_ref,
                "target_price": target_ref,
                "signal_time": current["open_time"].isoformat(),
                "entry_time": (
                    m5.iloc[i + 1]["open_time"].isoformat()
                    if i + 1 < len(m5) else None
                ),
                "strategy_id": strategy_id,
                "strategy_version": candidate.get("strategy_version"),
                "confidence": candidate.get("confidence"),
                "candidate_score": candidate.get("candidate_score"),
                "selection_eligible": bool(candidate.get("selection_eligible", False)),
                "candidate_reason": candidate.get("reason") or "",
                "evidence": dict(candidate.get("evidence") or {}),
                "selected_for_portfolio": bool(candidate.get("selected_for_portfolio", False)),
                "consensus_snapshot": snapshot,
                "decision_reason": candidate.get("reason") or decision["reason"],
                "regime": candidate.get("regime"),
            }
        if not decision["approved"] or not decision.get("selected_strategy"):
            continue
        selected = strategy_signal_matrix.get(decision["selected_strategy"], [None] * len(m5))[i]
        if selected is not None:
            signals[i] = {**selected, "active_strategies": [decision["selected_strategy"]]}
    if return_strategy_signals:
        return strategy_signal_matrix
    return signals


# Backward-compatible import alias only; this builder performs no strategy consensus.
build_consensus_signals = build_strategy_signals


async def run_symbol_historical_report(
    db: AsyncSession, *, symbol: str, start: datetime, end: datetime,
    costs: Mapping[str, float], initial_balance: float = 10000.0,
    risk_pct: float | None = None, train_size: int = 2000, test_size: int = 500,
    daily_loss_limit_pct: float | None = None, max_drawdown_pct: float | None = None,
    broker_key: str, server_key: str, feed_key: str, account_id: str,
):
    """Run one isolated symbol/date report and chronological walk-forward folds.

    costs requires spread_price, slippage_price and commission_per_lot_round_turn.
    The database candle table contains MT5 OHLC but no historical bid/ask stream;
    spread_price is therefore an explicit conservative assumption, not observed data.
    """
    from app.config import config as live_settings

    risk_pct = float(live_settings.risk_per_trade_pct if risk_pct is None else risk_pct)
    daily_loss_limit_pct = float(
        live_settings.max_daily_loss_pct if daily_loss_limit_pct is None else daily_loss_limit_pct
    )
    max_drawdown_pct = float(
        live_settings.max_drawdown_pct if max_drawdown_pct is None else max_drawdown_pct
    )
    symbol = symbol.upper().strip()
    if not symbol or start >= end:
        raise ValueError("symbol and valid date range are required")
    required_costs = {"spread_price", "slippage_price", "commission_per_lot_round_turn"}
    if not required_costs.issubset(costs):
        raise ValueError("per-symbol spread, slippage and commission assumptions are required")
    rows = {}
    for tf in ("M5", "M15", "H1"):
        if tf == "M5":
            query = f"""
                SELECT open_time, open, high, low, close, volume, data_source, source_timezone,
                           bid_open, bid_high, bid_low, bid_close,
                           ask_open, ask_high, ask_low, ask_close
                FROM candles
                WHERE feed_key=:feed_key AND symbol_name=:symbol AND timeframe=:timeframe
                  AND is_closed = true AND {MARKET_OPEN_SQL}
                  AND open_time >= :start AND open_time < :end
                ORDER BY open_time ASC
            """
        else:
            # Keep a bounded warm-up immediately BEFORE the requested period,
            # then include every closed HTF candle INSIDE the requested period.
            # Limiting the whole query to the latest 300 bars before :end silently
            # discarded early-period HTF context on long backtests.
            query = f"""
                WITH warmup AS (
                    SELECT open_time, open, high, low, close, volume, data_source, source_timezone,
                           bid_open, bid_high, bid_low, bid_close,
                           ask_open, ask_high, ask_low, ask_close
                    FROM candles
                    WHERE feed_key=:feed_key AND symbol_name=:symbol AND timeframe=:timeframe
                      AND is_closed = true AND {MARKET_OPEN_SQL}
                      AND open_time < :start
                    ORDER BY open_time DESC LIMIT 300
                ), period AS (
                    SELECT open_time, open, high, low, close, volume, data_source, source_timezone,
                           bid_open, bid_high, bid_low, bid_close,
                           ask_open, ask_high, ask_low, ask_close
                    FROM candles
                    WHERE feed_key=:feed_key AND symbol_name=:symbol AND timeframe=:timeframe
                      AND is_closed = true AND {MARKET_OPEN_SQL}
                      AND open_time >= :start AND open_time < :end
                )
                SELECT * FROM warmup
                UNION ALL
                SELECT * FROM period
                ORDER BY open_time ASC
            """
        result = await db.execute(text(query), {
            "feed_key":feed_key,"symbol":symbol,"timeframe":tf,"start":start,"end":end
        })
        rows[tf] = result.mappings().all()
    data_source = resolve_historical_data_source(rows)
    contract = await load_contract_spec(db, symbol, account_id=account_id)
    if data_source == "MT5_TZ_NORMALIZED":
        normalized_timezones = {
            str(row.get("source_timezone") or "").strip()
            for timeframe_rows in rows.values() for row in timeframe_rows
        }
        if normalized_timezones != {str(contract.server_timezone or "").strip()}:
            raise ValueError(
                "historical research blocked: stored candle timezone provenance does not match the current broker contract; re-normalize the feed"
            )
    if data_source.startswith("MT5") and data_source != "MT5_TZ_NORMALIZED":
        raise ValueError("historical research blocked: MT5 candles were not normalized from broker-local time using the configured IANA timezone; resynchronize/import corrected candles")
    if contract.broker_key != broker_key or contract.server_key != server_key:
        raise ValueError("account UUID does not match requested broker/server profile")
    specs = asdict(contract)
    if not contract.commission_known:
        raise ValueError("historical research blocked: broker round-turn commission is unknown")
    supplied_commission=float(costs["commission_per_lot_round_turn"])
    if abs(supplied_commission-float(contract.commission_per_lot)) > max(1e-8, abs(float(contract.commission_per_lot))*1e-6):
        raise ValueError("historical research blocked: CLI commission does not match the confirmed account round-turn commission profile")
    if not contract.margin_known or contract.margin_per_lot <= 0:
        raise ValueError("historical research blocked: broker margin-per-lot specification is unknown")
    if contract.swap_long != 0 or contract.swap_short != 0:
        if contract.swap_mode not in (0, 3):
            raise ValueError(f"historical research blocked: unsupported MT5 swap mode {contract.swap_mode}")
        if not contract.server_timezone:
            raise ValueError("historical research blocked: IANA broker server_timezone is not configured")
        if contract.swap_rollover3days is None:
            raise ValueError("historical research blocked: triple-swap weekday is unknown")
    m5 = validate_closed_bars(rows["M5"], "M5")
    if len(m5) < train_size + test_size + 2:
        raise ValueError(f"not enough M5 bars for requested walk-forward: {len(m5)}")
    strategy_matrix = build_strategy_signals(
        rows["M5"], rows["M15"], rows["H1"], symbol,
        float(costs["spread_price"]), point=float(specs["point"]), feed_key=feed_key,
        broker_key=broker_key, server_key=server_key,
        digits=int(specs.get("digits") or 0),
        max_spread_pips=float(live_settings.max_spread_pips),
        return_strategy_signals=True,
    )
    bars = _as_candles(m5)
    # Exactly one regime-selected alpha may enter the symbol-level portfolio.
    # If two alpha families ever emit on the same candle, fail closed.
    signals = []
    for index in range(len(bars)):
        candidates = [items[index] for items in strategy_matrix.values()
                      if index < len(items) and items[index] is not None]
        signals.append(candidates[0] if len(candidates) == 1 else None)
    cfg = BacktestConfig(
        initial_balance=initial_balance, risk_pct=risk_pct,
        tick_size=float(specs["tick_size"]), tick_value=float(specs.get("tick_value_loss") or specs["tick_value"]),
        volume_min=float(specs["volume_min"]), volume_max=float(specs["volume_max"]),
        volume_step=float(specs["volume_step"]),
        max_volume=_effective_backtest_volume_cap(
            float(specs["volume_max"]), float(live_settings.max_symbol_exposure_lots)
        ),
        spread=float(costs["spread_price"]), slippage=float(costs["slippage_price"]),
        commission_per_lot_round_turn=float(specs["commission_per_lot"]),
        daily_loss_limit_pct=daily_loss_limit_pct,
        max_drawdown_pct=max_drawdown_pct,
        symbol=symbol, broker_key=broker_key, server_key=server_key, feed_key=feed_key,
        account_id=account_id, account_currency=str(specs.get("account_currency") or ""),
        commission_profile_known=bool(specs.get("commission_known")),
        contract_size=float(specs["contract_size"] or 0),
        point=float(specs["point"]),
        swap_mode=specs.get("swap_mode"),
        swap_rollover3days=specs.get("swap_rollover3days"),
        server_timezone=str(specs.get("server_timezone") or ""),
        margin_per_lot=float(specs.get("margin_per_lot") or 0.0),
        margin_known=bool(specs.get("margin_known")),
        min_margin_level_pct=float(live_settings.min_margin_level_pct),
        profit_currency=str(specs.get("profit_currency") or ""),
        margin_currency=str(specs.get("margin_currency") or ""),
        swap_long=float(specs.get("swap_long") or 0),
        swap_short=float(specs.get("swap_short") or 0),
    )
    full = run_backtest(bars, signals, cfg)
    strategy_reports = {}
    registry = StrategyRegistry()
    fold_plan = walk_forward_splits(len(bars), train_size, test_size)
    calibrations_by_fold = [{} for _ in fold_plan]
    for strategy_id, strategy_signals in strategy_matrix.items():
        strategy_full = run_backtest(bars, strategy_signals, cfg)
        strategy_folds = []
        calibrated_strategy_folds = []
        for fold_index, fold in enumerate(fold_plan):
            train_lo, train_hi = fold["train_start"], fold["train_end"]
            lo, hi = fold["test_start"], fold["test_end"]
            fold_cfg = BacktestConfig(**{**asdict(cfg), "initial_balance": initial_balance})
            # Fit only on completed trades produced entirely before this test fold.
            train_result = run_backtest(
                bars[train_lo:train_hi], strategy_signals[train_lo:train_hi], fold_cfg
            )
            calibration = fit_candidate_calibration(train_result.trades, min_samples=8)
            calibrations_by_fold[fold_index][strategy_id] = calibration
            test_signals = strategy_signals[lo:hi]
            baseline_result = run_backtest(bars[lo:hi], test_signals, fold_cfg)
            calibrated_signals, calibration_stats = apply_candidate_calibration(
                test_signals, calibration
            )
            calibrated_result = run_backtest(
                bars[lo:hi], calibrated_signals, fold_cfg
            )
            fold_times = {
                **fold,
                "test_start_time": bars[lo]["open_time"],
                "test_end_time": bars[hi - 1]["open_time"],
            }
            strategy_folds.append({
                **fold_times,
                "metrics": baseline_result.metrics,
                "trade_count": len(baseline_result.trades),
            })
            calibrated_strategy_folds.append({
                **fold_times,
                "metrics": calibrated_result.metrics,
                "trade_count": len(calibrated_result.trades),
                "training_trade_count": calibration["training_trade_count"],
                "calibration": calibration_stats,
                "calibration_method": calibration["method"],
                "calibration_cohorts": calibration["buckets"],
            })
        registered = registry.get(strategy_id)
        version = registered.spec.version if registered else "unknown"
        strategy_reports[strategy_id] = {
            "strategy_version": version,
            "full_period": {
                "metrics": strategy_full.metrics,
                "trades": list(strategy_full.trades),
                "equity_curve": list(strategy_full.equity_curve),
            },
            "walk_forward": {
                "fold_count": len(strategy_folds),
                "folds": strategy_folds,
                "empirically_calibrated_oos": {
                    "fold_count": len(calibrated_strategy_folds),
                    "folds": calibrated_strategy_folds,
                    "training_scope": "expanding_past_only_completed_trades",
                    "cohort_dimensions": ["direction", "utc_session", "heuristic_score_bucket"],
                    "minimum_training_samples_per_cohort": 8,
                    "unknown_or_sparse_cohorts": "rejected",
                },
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
        fold_times = {
            **fold, "test_start_time": test_bars[0]["open_time"],
            "test_end_time": test_bars[-1]["open_time"],
        }
        folds.append({
            **fold_times, "metrics": result.metrics,
            "trade_count": len(result.trades),
        })
        calibrated_portfolio_folds.append({
            **fold_times,
            "metrics": calibrated_result.metrics,
            "trade_count": len(calibrated_result.trades),
            "accepted_signals": calibration_acceptances,
            "rejected_signals": calibration_rejections,
            "training_scope": "expanding_past_only_completed_trades",
            "cohort_dimensions": ["strategy", "direction", "utc_session", "heuristic_score_bucket"],
        })
    return {
        "symbol": symbol, "timeframe": "M5", "feed_key": feed_key,
        "period": {
            "start": m5.iloc[0]["open_time"].isoformat(),
            "end": end.isoformat(),
            "last_bar_open": m5.iloc[-1]["open_time"].isoformat(),
            "end_exclusive": end.isoformat(),
        },
        "data": {"m5_bars": len(m5), "m15_bars": len(rows["M15"]),
                 "h1_bars": len(rows["H1"]), "source": data_source},
        "broker_identity": {"broker_key": broker_key, "server_key": server_key},
        "contract_specs": dict(specs),
        "cost_assumptions": dict(costs),
        "risk": {
            "initial_balance": initial_balance,
            "risk_pct_per_trade": risk_pct,
            "daily_loss_limit_pct": daily_loss_limit_pct,
            "max_drawdown_pct": max_drawdown_pct,
        },
        "strategy_reports": strategy_reports,
        "full_period": {"metrics": full.metrics, "trades": list(full.trades),
                        "equity_curve": list(full.equity_curve)},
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
            "Complete historical BID/ASK OHLC is used for executable-side fills; if quote-side data is absent, spread_price is an explicit fallback assumption.",
            "BID/ASK OHLC is bar-level data, not tick-by-tick execution replay.",
            "Current symbol_specs are used for the selected historical period.",
            "Swap is modeled only for MT5 points (mode 0) and deposit-currency (mode 3) contracts using configured IANA server timezone; other modes are rejected.",
            "Margin uses the latest MT5 OrderCalcMargin per-lot snapshot and is not historically revalued; margin-call/stop-out liquidation is not fully simulated.",
            "Commission must be explicitly confirmed; zero is not assumed when the broker profile is unknown.",
            "Walk-forward folds are chronological out-of-sample slices; no parameter optimizer is run.",
        ],
    }
