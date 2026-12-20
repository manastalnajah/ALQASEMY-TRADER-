from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

from app.strategies.strategy_manager import manager as strategy_manager
from app.services import trade_service
from app.domain import schemas
from app.logging.logger import system_logger
from app.config import config

# 🚀 استدعاء المحركات المؤسسية
from app.services.quant_analyzer import QuantAnalyzer
from app.services.market_structure_engine import MarketStructureEngine
from app.services.signal_decision import evaluate_signal_decision
from app.services.strategy_context import apply_closed_candle_strategy_context
from app.services.contract_risk import calculate_volume_by_risk, build_atr_protection
from app.services.strategy_research_registry import load_live_strategy_promotion
from app.services.market_pricing import spread_points_to_pips

quant_analyzer = QuantAnalyzer()
msce = MarketStructureEngine(quant_analyzer)

def _safe_float(val, default: float = 0.0) -> float:
    if val is None: return default
    if hasattr(val, "iloc"): val = val.iloc[-1]
    elif isinstance(val, (list, tuple)) and len(val) > 0: val = val[-1]
    try: return float(val)
    except (TypeError, ValueError): return default

def _price(market_data: dict, decision: str) -> float:
    if decision.startswith("BUY"): return _safe_float(market_data.get("ask") or market_data.get("close") or 0.0)
    elif decision.startswith("SELL"): return _safe_float(market_data.get("bid") or market_data.get("close") or 0.0)
    return _safe_float(market_data.get("close", 0.0))

def _build_protection(market_data: dict, decision: str, entry: float, sl: float, tp: float):
    if sl > 0 and tp > 0:
        return sl, tp
    return build_atr_protection(
        direction=decision,
        entry=entry,
        atr=_safe_float(market_data.get("atr"), 0.0),
        atr_multiplier=float(getattr(config, "atr_sl_multiplier", 1.5)),
        reward_risk=float(getattr(config, "reward_risk", 2.0)),
        point=_safe_float(market_data.get("point"), 0.0),
        stops_level_points=int(market_data.get("stops_level_points") or 0),
        digits=int(market_data.get("digits", 0)),
    )

def _protection_is_directionally_valid(decision: str, entry: float, sl: float, tp: float) -> bool:
    values = (entry, sl, tp)
    if not all(math.isfinite(float(value)) and float(value) > 0 for value in values):
        return False
    side = str(decision or "").upper()
    if side.startswith("BUY"):
        return sl < entry < tp
    if side.startswith("SELL"):
        return tp < entry < sl
    return False


def _calculate_dynamic_lot(symbol: str, entry: float, sl: float, market_data: dict) -> float:
    balance = _safe_float(market_data.get("balance") or market_data.get("equity"))
    return calculate_volume_by_risk(
        balance=balance,
        risk_pct=float(getattr(config, "risk_per_trade_pct", 0.5)),
        entry=entry,
        stop_loss=sl,
        tick_size=_safe_float(market_data.get("tick_size"), 0.0),
        tick_value=_safe_float(market_data.get("tick_value"), 0.0),
        volume_min=_safe_float(market_data.get("volume_min"), 0.0),
        volume_max=_safe_float(market_data.get("volume_max"), 0.0),
        volume_step=_safe_float(market_data.get("volume_step"), 0.0),
        max_volume=float(getattr(config, "max_symbol_exposure_lots", 1.0)),
    )

def calculate_rsi(prices: list, period: int = 14) -> float:
    if len(prices) < period + 1: return 50.0
    gains, losses = [], []
    for i in range(1, len(prices)):
        change = prices[i] - prices[i-1]
        gains.append(change if change > 0 else 0.0)
        losses.append(abs(change) if change < 0 else 0.0)
    
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        
    if avg_loss == 0: return 100.0
    return 100.0 - (100.0 / (1.0 + (avg_gain / avg_loss)))

# ==================================================
# 🛠️ الدالة الرئيسية - الخنق المعماري وإدارة الطوارئ
# ==================================================
async def evaluate_and_execute_strategy(
    db: AsyncSession, account_id: str, strategy_name: str, market_data: dict,
    *, execute: bool = True,
):
    symbol = str(market_data.get("symbol") or "").upper()
    timeframe = str(market_data.get("timeframe") or getattr(config, "timeframe", "M5")).upper()
    candle_key = str(market_data.get("candle_key") or market_data.get("open_time") or "")

    feed_key=str(market_data.get("feed_key") or "")
    broker_key=str(market_data.get("broker_key") or "")
    server_key=str(market_data.get("server_key") or "")
    if not symbol or not candle_key or not feed_key or not broker_key or not server_key:
        return {"status":"ignored","decision":"HOLD","message":"Missing account/feed/broker identity"}

    # Do not gate live signals using the machine's wall clock. The same
    # closed-candle decision path is used by historical replay; spread,
    # freshness and market-regime controls decide whether the market is tradable.

    # ==================================================
    # 🚀 جلب البيانات المؤسسية (Data Integrity Check)
    # المبدأ: لا نقرأ المستقبل (is_closed = true) ونجلب 100 شمعة
    # ==================================================
    try:
        # إطار M5 (أساسي)
        rows_m5 = (await db.execute(text("""
            SELECT open_time, open, high, low, close, volume 
            FROM candles WHERE feed_key=:feed_key AND symbol_name=:sym AND timeframe=:tf AND is_closed = true
            ORDER BY open_time DESC LIMIT 500
        """), {"feed_key":feed_key,"sym":symbol,"tf":timeframe})).mappings().all()
        candles_list = [dict(r) for r in rows_m5][::-1]
        market_data["candles"] = candles_list

        # إطار M15 لمحرك البنية (100 شمعة لإيجاد سوينجات حقيقية)
        rows_m15 = (await db.execute(text("""
            SELECT open_time, open, high, low, close 
            FROM candles WHERE feed_key=:feed_key AND symbol_name=:sym AND timeframe='M15' AND is_closed = true
            ORDER BY open_time DESC LIMIT 100
        """), {"feed_key":feed_key,"sym":symbol})).mappings().all()
        candles_m15 = [dict(r) for r in rows_m15][::-1]

        # إطار H1 لمحرك البنية (100 شمعة)
        rows_h1 = (await db.execute(text("""
            SELECT open_time, open, high, low, close 
            FROM candles WHERE feed_key=:feed_key AND symbol_name=:sym AND timeframe='H1' AND is_closed = true
            ORDER BY open_time DESC LIMIT 100
        """), {"feed_key":feed_key,"sym":symbol})).mappings().all()
        candles_h1 = [dict(r) for r in rows_h1][::-1]

        # All named-strategy features are derived from the same closed M5 window.
        # This keeps live decisions and offline replay on an identical input contract.
        apply_closed_candle_strategy_context(
            market_data, candles_list, _safe_float(market_data.get("point"), 0.0)
        )

    except Exception as e:
        system_logger.error(f"❌ Error preparing historical data for {symbol}: {e}")
        return {"status": "error", "decision": "HOLD"}

    # ==================================================
    # 🛡️ نظام المراقبة النشطة (Active Trade Management)
    # ==================================================
    account_number_int = int(market_data.get("account_number", 0))
    account_id = str(account_id) if account_id else ""
    if account_id:
        open_position = (await db.execute(text("""
            SELECT ticket, position_type, volume
            FROM open_positions
            WHERE account_id=CAST(:account_id AS UUID) AND symbol=:sym
            LIMIT 1
        """), {"account_id":account_id,"sym":symbol})).mappings().first()

        if open_position:
            pos_ticket = int(open_position["ticket"])
            pos_type = str(open_position["position_type"]).upper()
            pos_side = "BUY" if pos_type in ["0", "BUY"] else "SELL"

            # Existing-position bailout uses the same closed H1 quantitative
            # context as the new-entry gate; M5 remains the execution timeframe.
            close_prices = [float(c["close"]) for c in candles_h1]
            quant_report = quant_analyzer.analyze_single_asset(close_prices)
            structure_report = msce.analyze_structure(candles_h1, candles_m15, candles_list)
            eval_pos = msce.evaluate_open_position(pos_side, structure_report, quant_report)

            if eval_pos["action"] == "CLOSE":
                system_logger.warning(f"🚨 BAILOUT TRIGGERED: Closing {pos_side} on {symbol} - {eval_pos['reason']}")
                try:
                    await trade_service.process_position_command(
                        db=db,
                        account_id=account_id,
                        account_number=account_number_int,
                        ea_id=str(market_data.get("ea_id") or ""),
                        position_ticket=pos_ticket,
                        symbol=symbol,
                        action="CLOSE_POSITION",
                        reason=eval_pos["reason"]
                    )
                    system_logger.info(f"✅ CLOSE_POSITION command sent successfully for ticket {pos_ticket}")
                except Exception as e:
                    system_logger.error(f"❌ Failed to send CLOSE command: {e}")

            return {"status": "managing", "decision": "HOLD", "message": "Managing existing open position"}

    try:
        # The request candle must be the same closed candle loaded from storage.
        last_candle = candles_list[-1] if candles_list else None
        if not last_candle:
            return {"status": "blocked", "decision": "HOLD", "message": "No closed entry candles"}
        candle_time = str(last_candle.get("open_time") or "")
        if not candle_time:
            return {"status": "blocked", "decision": "HOLD", "message": "Closed candle timestamp missing"}
        if candle_key and candle_key != candle_time:
            return {"status": "ignored", "decision": "HOLD", "message": "Request candle does not match latest closed candle"}

        market_data["candles_h1"] = candles_h1
        market_data["candles_m15"] = candles_m15
        point = _safe_float(market_data.get("point"), 0.0)
        digits = int(_safe_float(market_data.get("digits"), 0.0))
        raw_spread_points = market_data.get("spread_points")
        if raw_spread_points is None and point > 0:
            bid = _safe_float(market_data.get("bid"), 0.0)
            ask = _safe_float(market_data.get("ask"), 0.0)
            raw_spread_points = (ask - bid) / point if ask > 0 and bid > 0 else None
        if point > 0 and raw_spread_points is not None:
            try:
                market_data["spread_pips"] = spread_points_to_pips(
                    raw_spread_points, point, digits, symbol
                )
            except ValueError:
                market_data["spread_pips"] = None
        else:
            market_data["spread_pips"] = None
        market_data["max_spread_pips"] = float(getattr(config, "max_spread_pips", 3.5))
        market_data["max_spread_points"] = float(getattr(config, "max_spread_points", 35.0))
        snapshot_id = f"{broker_key}|{server_key}|{feed_key}|{symbol}|{timeframe}|{candle_time}"

        # Quantitative and structural evidence are part of the entry decision,
        # not merely post-entry monitoring. Use only the same closed H1 snapshot
        # already loaded for this decision.
        h1_closes = [_safe_float(c.get("close"), float("nan")) for c in candles_h1]
        quant_report = quant_analyzer.analyze_single_asset(
            [value for value in h1_closes if math.isfinite(value)]
        )
        structure_report = msce.analyze_structure(candles_h1, candles_m15, candles_list)

        # Shared fail-closed gate is also used by historical diagnostic replay.
        decision = evaluate_signal_decision(
            market_data, structure_report, quant_report, snapshot_id, candle_time,
            strategy_manager=strategy_manager, settings=config,
        )
        votes = decision["votes"]
        consensus = decision["consensus"]
        active_names = decision["active_strategies"]
        named_consensus = decision["named_consensus"]
        if not decision["approved"]:
            system_logger.info(
                "SIGNAL DECISION VETO [%s] | stage=%s | reason=%s",
                symbol, decision["stage"], decision["reason"],
            )
            payload = {
                "status": "blocked", "decision": "HOLD",
                "message": decision["reason"], "snapshot_id": snapshot_id,
                "layer_votes": {vote.layer: vote.direction for vote in votes},
                "strategy_votes": decision["strategy_votes"],
                "decision_stage": decision["stage"],
            }
            return payload

        final_decision = decision["direction"]
        final_result = next(
            (result for result in named_consensus.results.values()
             if any(key in result for key in ("entry_price", "sl", "tp"))),
            {},
        )
        execution_order_type = named_consensus.order_type or final_decision
        selected_strategy_id = str(decision.get("selected_strategy") or "unknown_alpha")
        selected_strategy_version = str(final_result.get("strategy_version") or "unknown")
        regime_name = str((decision.get("regime") or {}).get("name") or "UNKNOWN")
        # Persist canonical strategy/version/regime attribution in the existing
        # strategy_name field; signal_key continues to bind the closed-candle snapshot.
        executed_strategy = f"{selected_strategy_id}@{selected_strategy_version}|regime={regime_name}"
        selected_candidate = (decision.get("strategy_candidates") or {}).get(selected_strategy_id) or {}

        if not execute:
            candidate_entry = _safe_float(final_result.get("entry_price", 0.0))
            if candidate_entry <= 0:
                candidate_entry = _price(market_data, final_decision)
            candidate_sl = _safe_float(selected_candidate.get("invalidation_reference"), 0.0)
            candidate_tp = _safe_float(selected_candidate.get("target_reference"), 0.0)
            if candidate_entry <= 0 or candidate_sl <= 0 or candidate_tp <= 0:
                return {
                    "status": "blocked", "decision": "HOLD",
                    "message": "candidate_strategy_protection_missing",
                }
            candidate_sl, candidate_tp = _build_protection(
                market_data, final_decision, candidate_entry, candidate_sl, candidate_tp
            )
            if not _protection_is_directionally_valid(
                final_decision, candidate_entry, candidate_sl, candidate_tp
            ):
                return {
                    "status": "blocked", "decision": "HOLD",
                    "message": "candidate_strategy_protection_invalid",
                }
            return {
                "status": "candidate",
                "decision": final_decision,
                "strategy_id": selected_strategy_id,
                "strategy_version": selected_strategy_version,
                "regime": regime_name,
                "confidence": float(selected_candidate.get("confidence") or 0.0),
                "candidate_score": float(selected_candidate.get("candidate_score") or 0.0),
                "entry_reference": candidate_entry,
                "invalidation_reference": float(selected_candidate.get("invalidation_reference") or 0.0),
                "target_reference": float(selected_candidate.get("target_reference") or 0.0),
                "risk_stop_reference": candidate_sl,
                "risk_target_reference": candidate_tp,
                "snapshot_id": snapshot_id,
                "candle_time": candle_time,
            }

        # A generated alpha is not a live-trading approval. Resolve an immutable,
        # account/feed/symbol/version-scoped approval from persisted OOS research.
        promotion = await load_live_strategy_promotion(
            db,
            account_id=account_id,
            strategy_id=selected_strategy_id,
            strategy_version=selected_strategy_version,
            symbol=symbol,
            broker_key=broker_key,
            server_key=server_key,
            feed_key=feed_key,
        )
        if promotion is None:
            return {
                "status": "blocked",
                "decision": "HOLD",
                "message": "LIVE_RESEARCH_PROMOTION_REQUIRED",
                "strategy_id": selected_strategy_id,
                "strategy_version": selected_strategy_version,
                "regime": regime_name,
                "snapshot_id": snapshot_id,
            }
        executed_strategy = f"{executed_strategy}|approval={promotion['approval_id']}"

        # ==================================================
        # 🎯 مرحلة بناء الأمر وإرساله
        # ==================================================
        if final_decision == "HOLD":
            return {"status": "success", "decision": "HOLD"}

        system_logger.info(
            f"✅ ACTUAL SIGNAL APPROVED: {final_decision} on {symbol} (Strategy: {executed_strategy})\n"
            f"   Context -> regime: {decision.get('regime', {}).get('name', 'UNKNOWN')} | strategy: {decision.get('selected_strategy') or 'none'}"
        )

        entry = _safe_float(final_result.get("entry_price", 0.0))
        if entry <= 0: entry = _price(market_data, final_decision)

        sl_raw = _safe_float(final_result.get("sl", market_data.get("sl", 0.0)))
        tp_raw = _safe_float(final_result.get("tp", market_data.get("tp", 0.0)))
        if sl_raw <= 0 or tp_raw <= 0:
            return {
                "status": "blocked", "decision": "HOLD",
                "message": "strategy_authored_stop_or_target_missing",
            }

        sl, tp = _build_protection(market_data, final_decision, entry, sl_raw, tp_raw)
        if not _protection_is_directionally_valid(final_decision, entry, sl, tp):
            return {
                "status": "blocked", "decision": "HOLD",
                "message": "strategy_authored_stop_or_target_invalid",
            }

        calculated_lot_size = _calculate_dynamic_lot(symbol, entry, sl, market_data)
        if calculated_lot_size <= 0: return {"status": "blocked", "decision": "HOLD", "message": "Risk block: Lot <= 0"}

        command = schemas.CommandCreate(
            symbol=symbol, order_type=execution_order_type, lot_size=calculated_lot_size,
            entry_price=entry, stop_loss=sl, take_profit=tp, strategy_name=executed_strategy,
            signal_key=f"{symbol}|{executed_strategy}|{timeframe}|{candle_key}|{execution_order_type}",
            ea_id=str(market_data.get("ea_id") or ""),
            account_number=int(market_data.get("account_number")) if market_data.get("account_number") else None
        )

        created = await trade_service.process_new_command(db=db, command=command, account_id=account_id, enforce_risk=True)

        system_logger.info(f"🚀 EXECUTION SENT: {final_decision} {symbol} | Lot: {calculated_lot_size} | Entry: {entry}")
        return {"status": "success", "decision": final_decision, "symbol": symbol, "command_id": str(created.id), "lot_size": created.lot_size}

    except Exception as exc:
        system_logger.error(f"❌ Error in evaluator for {symbol}: {exc}")
        return {"status": "blocked", "decision": "HOLD", "message": str(exc)}
