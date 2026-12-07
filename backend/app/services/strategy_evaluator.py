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
from app.services.strategy_layers import evaluate_strategy_layers
from app.services.consensus_engine import evaluate_consensus
from app.services.named_strategy_consensus import evaluate_named_strategy_consensus
from app.services.contract_risk import calculate_volume_by_risk, build_atr_protection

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
async def evaluate_and_execute_strategy(db: AsyncSession, account_id: str, strategy_name: str, market_data: dict):
    symbol = str(market_data.get("symbol") or "").upper()
    timeframe = str(market_data.get("timeframe") or getattr(config, "timeframe", "M5")).upper()
    candle_key = str(market_data.get("candle_key") or market_data.get("open_time") or "")

    if not symbol or not candle_key:
        return {"status": "ignored", "decision": "HOLD", "message": "Missing identity"}

    current_utc_hour = datetime.now(timezone.utc).hour
    if not (7 <= current_utc_hour <= 21):
        return {"status": "ignored", "decision": "HOLD"}

    # ==================================================
    # 🚀 جلب البيانات المؤسسية (Data Integrity Check)
    # المبدأ: لا نقرأ المستقبل (is_closed = true) ونجلب 100 شمعة
    # ==================================================
    try:
        # إطار M5 (أساسي)
        rows_m5 = (await db.execute(text("""
            SELECT open_time, open, high, low, close, volume 
            FROM candles WHERE symbol_name = :sym AND timeframe = :tf AND is_closed = true
            ORDER BY open_time DESC LIMIT 250
        """), {"sym": symbol, "tf": timeframe})).mappings().all()
        candles_list = [dict(r) for r in rows_m5][::-1]
        market_data["candles"] = candles_list

        # إطار M15 لمحرك البنية (100 شمعة لإيجاد سوينجات حقيقية)
        rows_m15 = (await db.execute(text("""
            SELECT open_time, open, high, low, close 
            FROM candles WHERE symbol_name = :sym AND timeframe = 'M15' AND is_closed = true
            ORDER BY open_time DESC LIMIT 100
        """), {"sym": symbol})).mappings().all()
        candles_m15 = [dict(r) for r in rows_m15][::-1]

        # إطار H1 لمحرك البنية (100 شمعة)
        rows_h1 = (await db.execute(text("""
            SELECT open_time, open, high, low, close 
            FROM candles WHERE symbol_name = :sym AND timeframe = 'H1' AND is_closed = true
            ORDER BY open_time DESC LIMIT 100
        """), {"sym": symbol})).mappings().all()
        candles_h1 = [dict(r) for r in rows_h1][::-1]

        if len(candles_list) >= 40:
            market_data["support"] = min(float(c["low"]) for c in candles_list[-40:])
            market_data["resistance"] = max(float(c["high"]) for c in candles_list[-40:])
        else:
            market_data["support"], market_data["resistance"] = 0.0, 0.0
        
        # point is the broker point size; tick_size is a separate contract property.
        market_data["point"] = _safe_float(market_data.get("point"), 0.0)

    except Exception as e:
        system_logger.error(f"❌ Error preparing historical data for {symbol}: {e}")
        return {"status": "error", "decision": "HOLD"}

    # ==================================================
    # 🧮 توليد خريطة السوق
    # ==================================================
    close_prices = [float(c["close"]) for c in candles_list]
    quant_report = quant_analyzer.analyze_single_asset(close_prices)
    structure_report = msce.analyze_structure(candles_h1, candles_m15, candles_list)
    z_score = quant_report.get("z_score", 0.0)

    # ==================================================
    # 🛡️ نظام المراقبة النشطة (Active Trade Management)
    # ==================================================
    account_number_int = int(market_data.get("account_number", 0))
    if account_number_int > 0:
        open_position = (await db.execute(text("""
            SELECT ticket, position_type, volume 
            FROM open_positions 
            WHERE symbol = :sym AND account_number = :acc
            LIMIT 1
        """), {"sym": symbol, "acc": account_number_int})).mappings().first()

        if open_position:
            pos_ticket = int(open_position["ticket"])
            pos_type = str(open_position["position_type"]).upper()
            pos_side = "BUY" if pos_type in ["0", "BUY"] else "SELL"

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
        market_data["max_spread_points"] = float(getattr(config, "max_spread_points", 350.0))
        snapshot_id = f"{symbol}|{timeframe}|{candle_time}"

        # Every analytical layer receives this exact closed-candle snapshot.
        votes = evaluate_strategy_layers(
            market=market_data,
            structure=structure_report,
            quant=quant_report,
            snapshot_id=snapshot_id,
            candle_time=candle_time,
        )
        consensus = evaluate_consensus(votes)
        if not consensus.approved:
            system_logger.info(
                "CONSENSUS VETO [%s] | reason=%s | votes=%s",
                symbol, consensus.reason,
                {vote.layer: vote.direction for vote in consensus.votes},
            )
            return {
                "status": "blocked",
                "decision": "HOLD",
                "message": consensus.reason,
                "votes": {vote.layer: vote.direction for vote in consensus.votes},
                "snapshot_id": snapshot_id,
            }

        # Named strategies are part of the same decision gate, not a side path.
        configured_names = tuple(getattr(config, "enabled_strategies", ()))
        active_names = tuple(
            name for name in configured_names
            if not (name in {"golden", "golden_setup"} and not config.allow_golden_setup)
            and not (name in {"smart_limit", "smart_limits", "smart_support_&_resistance_limits"}
                     and not config.allow_smart_limits)
            and not (name in {"scalping", "scalping_trend"} and not config.allow_scalping)
        )
        named_consensus = evaluate_named_strategy_consensus(
            strategy_manager, market_data, active_names
        )
        if not named_consensus.approved:
            system_logger.info(
                "NAMED STRATEGY VETO [%s] | reason=%s | votes=%s",
                symbol, named_consensus.reason,
                {name: (result.get("decision") or result.get("signal") or "HOLD")
                 for name, result in named_consensus.results.items()},
            )
            return {
                "status": "blocked",
                "decision": "HOLD",
                "message": named_consensus.reason,
                "layer_votes": {vote.layer: vote.direction for vote in consensus.votes},
                "strategy_votes": named_consensus.results,
                "snapshot_id": snapshot_id,
            }

        final_decision = consensus.direction
        if named_consensus.direction != final_decision:
            return {
                "status": "blocked", "decision": "HOLD",
                "message": "named_strategy_consensus_mismatch",
                "layer_direction": final_decision,
                "strategy_direction": named_consensus.direction,
                "snapshot_id": snapshot_id,
            }
        final_result = next(
            (result for result in named_consensus.results.values()
             if any(key in result for key in ("entry_price", "sl", "tp"))),
            {},
        )
        execution_order_type = named_consensus.order_type or final_decision
        executed_strategy = "consensus_v1+" + "+".join(active_names)

        # ==================================================
        # 🎯 مرحلة بناء الأمر وإرساله
        # ==================================================
        if final_decision == "HOLD":
            return {"status": "success", "decision": "HOLD"}

        system_logger.info(
            f"✅ ACTUAL SIGNAL APPROVED: {final_decision} on {symbol} (Strategy: {executed_strategy})\n"
            f"   Context -> H1: {structure_report['H1']['trend']} | M15: {structure_report['M15']['trend']} | M15 BOS: {structure_report['M15']['bos']}"
        )

        entry = _safe_float(final_result.get("entry_price", 0.0))
        if entry <= 0: entry = _price(market_data, final_decision)

        sl_raw = _safe_float(final_result.get("sl", market_data.get("sl", 0.0)))
        tp_raw = _safe_float(final_result.get("tp", market_data.get("tp", 0.0)))
        
        sl, tp = _build_protection(market_data, final_decision, entry, sl_raw, tp_raw)
        if sl <= 0 or tp <= 0: return {"status": "blocked", "decision": "HOLD", "message": "Invalid SL/TP"}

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
