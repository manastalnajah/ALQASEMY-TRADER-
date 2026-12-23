from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession  # 🛠️ التحديث لدعم الجلسة غير المتزامنة

from app.config import config
from app.logging.logger import system_logger
from app.services.broker_contracts import ContractSpec, load_contract_spec

ACTIVE_STATUS_VALUES = ("pending", "processing")


def _utcnow() -> datetime:
    # 🛠️ إرجاع تاريخ واعي بالمنطقة الزمنية (Offset-aware) ليتطابق تماماً مع تواريخ قاعدة البيانات
    return datetime.now(timezone.utc)


def _round_step(value: float, step: float) -> float:
    if step <= 0:
        return value
    return math.floor((value / step) + 1e-12) * step


# 🛠️ تحويل إلى async
async def _account(db: AsyncSession, account_id: str):
    """جلب الحساب بناءً على المعرف الفريد UUID وليس عشوائياً"""
    return (await db.execute(text("""
        SELECT id AS account_id, account_number, broker_key, server_key, currency, balance, equity, margin, free_margin, margin_level,
               is_connected, is_active, is_trade_allowed, last_heartbeat, last_sync
        FROM trading_accounts
        WHERE id = :account_id
    """), {"account_id": account_id})).mappings().first()


# 🛠️ تحويل إلى async
async def _fresh_account(db: AsyncSession, account_id: str):
    account = await _account(db, account_id)  # 🛠️ انتظار النتيجة
    if not account:
        return None, "NO_ACCOUNT"
    if not account["is_connected"]:
        return None, "ACCOUNT_CONNECTED_FALSE"
    if not account.get("is_active", False):
        return None, "ACCOUNT_INACTIVE"
    if not account.get("is_trade_allowed", False):
        return None, "ACCOUNT_TRADING_NOT_ALLOWED"
    stamp = account.get("last_heartbeat") or account.get("last_sync")
    if stamp is None:
        return None, "ACCOUNT_TIMESTAMP_MISSING"
    if isinstance(stamp, str):
        try:
            stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            return None, "ACCOUNT_TIMESTAMP_INVALID"
    # ضمان توافق المنطقة الزمنية للطرح الآمن
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    
    age = (_utcnow() - stamp).total_seconds()
    if age > config.account_stale_seconds:
        return None, f"ACCOUNT_STALE_{int(age)}S"
    return account, None


# 🛠️ تحويل إلى async
async def record_account_equity_snapshot(
    db: AsyncSession, account_id: str, equity: float
) -> dict:
    """Initialize/update the UTC-day risk baseline on every account sync/heartbeat.

    The first observed equity of a UTC day becomes the immutable day-start
    baseline. Subsequent snapshots can only raise the high-water mark. Any
    threshold breach is persisted before the caller commits the account sync.
    """
    try:
        equity = float(equity)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("INVALID_ACCOUNT_EQUITY_SNAPSHOT") from exc
    if not math.isfinite(equity) or equity <= 0:
        raise ValueError("INVALID_ACCOUNT_EQUITY_SNAPSHOT")

    now = _utcnow()
    day_key = now.strftime("%Y-%m-%d")
    await db.execute(text("""
        INSERT INTO risk_state (
            account_id, day_key, day_start_equity, high_water_equity,
            trading_halted, halt_reason, updated_at
        )
        VALUES (:account_id, :day_key, :equity, :equity, false, '', :now)
        ON CONFLICT (account_id, day_key) WHERE account_id IS NOT NULL DO NOTHING
    """), {
        "account_id": account_id, "day_key": day_key,
        "equity": equity, "now": now,
    })
    state = (await db.execute(text("""
        SELECT * FROM risk_state
        WHERE account_id = :account_id AND day_key = :day_key
        FOR UPDATE
    """), {"account_id": account_id, "day_key": day_key})).mappings().first()
    if not state:
        raise RuntimeError("RISK_STATE_PERSISTENCE_FAILED")

    day_start = float(state["day_start_equity"] or 0.0)
    previous_high = float(state["high_water_equity"] or 0.0)
    if (not math.isfinite(day_start) or not math.isfinite(previous_high)
            or day_start <= 0 or previous_high <= 0):
        raise RuntimeError("INVALID_PERSISTED_RISK_STATE")

    high = max(previous_high, equity)
    daily_loss_pct = max(0.0, (day_start - equity) / day_start * 100.0)
    drawdown_pct = max(0.0, (high - equity) / high * 100.0)
    reason = str(state.get("halt_reason") or "")
    halted = bool(state.get("trading_halted"))
    if not halted and daily_loss_pct >= config.max_daily_loss_pct:
        halted, reason = True, "DAILY_LOSS_LIMIT"
    elif not halted and drawdown_pct >= config.max_drawdown_pct:
        halted, reason = True, "MAX_DRAWDOWN"

    await db.execute(text("""
        UPDATE risk_state
        SET high_water_equity = :high,
            trading_halted = :halted,
            halt_reason = :reason,
            updated_at = :now
        WHERE account_id = :account_id AND day_key = :day_key
    """), {
        "high": high, "halted": halted, "reason": reason,
        "now": now, "account_id": account_id, "day_key": day_key,
    })
    return {
        "day_key": day_key, "day_start_equity": day_start,
        "high_water_equity": high, "trading_halted": halted,
        "halt_reason": reason,
    }


async def _get_or_create_risk_state(db: AsyncSession, account_id: str, equity: float):
    """إدارة حالة المخاطر بطريقة آمنة بالكامل"""
    day_key = _utcnow().strftime("%Y-%m-%d")
    
    state = (await db.execute(text("""
        SELECT * FROM risk_state
        WHERE account_id = :account_id AND day_key = :day_key
        FOR UPDATE
    """), {"account_id": account_id, "day_key": day_key})).mappings().first()

    if not state:
        # Keep this insert in the caller's transaction. Committing here would
        # release validate_and_size's transaction-scoped advisory lock before
        # the command is persisted, reopening a duplicate-order race.
        await db.execute(text("""
            INSERT INTO risk_state (
                account_id, day_key, day_start_equity, high_water_equity,
                trading_halted, halt_reason, updated_at
            )
            VALUES (:account_id, :day_key, :equity, :equity, false, '', :now)
            ON CONFLICT (account_id, day_key) WHERE account_id IS NOT NULL DO NOTHING
        """), {
            "account_id": account_id, "day_key": day_key,
            "equity": equity, "now": _utcnow(),
        })
        state = (await db.execute(text("""
            SELECT * FROM risk_state
            WHERE account_id = :account_id AND day_key = :day_key
            FOR UPDATE
        """), {"account_id": account_id, "day_key": day_key})).mappings().first()

        # Never continue with an in-memory, non-persisted state: that would
        # silently turn a database failure into permission to trade.
        if not state:
            raise RuntimeError("RISK_STATE_PERSISTENCE_FAILED")

    high = max(float(state["high_water_equity"] or equity), equity)
    if high != float(state["high_water_equity"] or 0):
        await db.execute(text("""
            UPDATE risk_state SET high_water_equity=:high, updated_at=:now
            WHERE account_id=:account_id AND day_key=:day_key
        """), {
            "high": high, "now": _utcnow(),
            "account_id": account_id, "day_key": day_key,
        })
    return dict(state, high_water_equity=high)


# 🛠️ تحويل إلى async
async def _active_counts(db: AsyncSession, account_id: str, account_number: int, symbol: str):
    """فصل الأوامر والصفقات المعلقة لمنع التداخل (تم التحديث ليتوافق مع الجداول الجديدة)"""
    # max_pending_orders is an account-wide limit. A per-symbol count here
    # allowed one queued order for EURUSD and another for GBPUSD to bypass it.
    command_row = (await db.execute(text("""
        SELECT COUNT(*) AS pending
        FROM trade_commands
        WHERE account_id=:account_id
          AND (
              status IN ('pending','processing','execution_unknown')
              OR (status IN ('placed','partial') AND updated_at >= NOW() - INTERVAL '60 seconds')
          )
    """), {"account_id": account_id})).mappings().first()

    live_pending = (await db.execute(text("""
        SELECT COUNT(*) AS pending
        FROM pending_orders WHERE account_id=:account_id
    """), {"account_id": account_id})).mappings().first()

    return int(command_row["pending"] or 0) + int(live_pending["pending"] or 0)


# 🛠️ تحويل إلى async
async def _symbol_spec(db: AsyncSession, symbol: str, account_id: str):
    try:
        return await load_contract_spec(db, symbol, account_id=account_id)
    except ValueError:
        return None


def calculate_position_size(equity: float, risk_pct: float, entry: float, stop: float, spec) -> float:
    try:
        equity, risk_pct, entry, stop = map(float, (equity, risk_pct, entry, stop))
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if (not all(math.isfinite(value) for value in (equity, risk_pct, entry, stop))
            or equity <= 0 or risk_pct <= 0 or entry <= 0 or stop <= 0 or not spec):
        return 0.0
    if isinstance(spec, ContractSpec):
        # This helper is also called outside validate_and_size by tests and
        # research paths. Never calculate a supposedly strict live lot from an
        # unverified/unknown commission profile.
        if not spec.commission_known:
            return 0.0
        try:
            spec.validate()
            return spec.size_for_risk(equity, risk_pct, abs(entry-stop))
        except (TypeError, ValueError, OverflowError):
            return 0.0
    def v(key):
        try:
            return spec[key]
        except (TypeError, KeyError):
            return getattr(spec, key)
            
    distance = abs(entry - stop)
    tick_size = float(v("tick_size"))
    tick_value = float(v("tick_value_loss") or v("tick_value"))
    
    if distance <= 0 or tick_size <= 0 or tick_value <= 0:
        return 0.0
        
    commission = max(0.0, float(v("commission_per_lot") or 0.0))
    loss_per_lot = (distance / tick_size) * tick_value + commission
    if loss_per_lot <= 0:
        return 0.0
        
    risk_money = equity * (risk_pct / 100.0)
    raw = risk_money / loss_per_lot
    step = float(v("volume_step"))
    minimum = float(v("volume_min"))
    maximum = float(v("volume_max"))
    
    lot = _round_step(raw, step)
    if lot < minimum:
        return 0.0
    return min(lot, maximum)


# 🛠️ تحويل الدالة الرئيسية إلى async
async def validate_and_size(db: AsyncSession, *, account_id: str, symbol: str, order_type: str, entry: float, stop: float, target: float, signal_key: str):
    symbol = symbol.upper()
    order_type = order_type.upper()
    
    # دعم أوامر الإيقاف والأوامر المعلقة
    if order_type not in {"BUY", "SELL", "BUY_LIMIT", "SELL_LIMIT", "BUY_STOP", "SELL_STOP"}:
        return None, "INVALID_ORDER_TYPE"
    try:
        entry, stop, target = float(entry), float(stop), float(target)
    except (TypeError, ValueError, OverflowError):
        return None, "INVALID_PRICE_INPUT"
    if not all(math.isfinite(value) and value > 0 for value in (entry, stop, target)):
        return None, "INVALID_PRICE_INPUT"
    is_buy = order_type.startswith("BUY")
    if (is_buy and not stop < entry < target) or (not is_buy and not target < entry < stop):
        return None, "INVALID_SL_TP_GEOMETRY"

    lock_key = f"ALQASEMY:{account_id}:{symbol}"
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": lock_key})

    duplicate = (await db.execute(text("""
        SELECT id FROM trade_commands
        WHERE account_id=:account_id 
          AND symbol=:symbol
          AND order_type=:order_type
          AND (
              status IN ('pending','processing','execution_unknown')
              OR (status IN ('placed','partial') AND updated_at >= NOW() - INTERVAL '60 seconds')
          )
          AND ABS(COALESCE(entry_price,0) - :entry) < :epsilon
        LIMIT 1
    """), {"account_id": account_id, "symbol": symbol, "order_type": order_type, "entry": entry, "epsilon": max(abs(entry) * 1e-6, 1e-8)})).first()
    if duplicate:
        return None, "DUPLICATE_ACTIVE_COMMAND"

    recent = (await db.execute(text("""
        SELECT id FROM trade_commands
        WHERE account_id=:account_id 
          AND symbol=:symbol AND status NOT IN ('cancelled','expired','failed')
          AND created_at >= NOW() - (:minutes * INTERVAL '1 minute')
          AND COALESCE(signal_key,'') = :signal_key
        LIMIT 1
    """), {"account_id": account_id, "symbol": symbol, "minutes": config.signal_cooldown_minutes, "signal_key": signal_key})).first()
    if recent:
        return None, "DUPLICATE_SIGNAL"

    account, reason = await _fresh_account(db, account_id)
    if not account:
        return None, reason
        
    equity = float(account["equity"] or 0)
    balance = float(account["balance"] or 0)
    margin_level = float(account["margin_level"] or 0)
    margin = float(account["margin"] or 0)
    account_number = account["account_number"]
    
    if not all(math.isfinite(value) for value in (equity, balance, margin_level, margin)):
        return None, "INVALID_ACCOUNT_METRICS"
    if equity <= 0 or balance <= 0:
        return None, "INVALID_ACCOUNT_EQUITY"
    if margin > 0 and (
        margin_level <= 0 or margin_level < config.min_margin_level_pct
    ):
        return None, "LOW_MARGIN_LEVEL"
    if margin > 0 and ((margin / equity) * 100.0) > config.max_margin_usage_pct:
        return None, "HIGH_MARGIN_USAGE"

    state = await _get_or_create_risk_state(db, account_id, equity)
    if state["trading_halted"]:
        return None, f"RISK_HALTED:{state['halt_reason']}"

    day_start_equity = float(state.get("day_start_equity") or 0.0)
    high_water_equity = float(state.get("high_water_equity") or 0.0)
    if (not math.isfinite(day_start_equity) or not math.isfinite(high_water_equity)
            or day_start_equity <= 0 or high_water_equity <= 0):
        return None, "INVALID_RISK_STATE"
    daily_loss_pct = max(0.0, (day_start_equity - equity) / day_start_equity * 100.0)
    drawdown_pct = max(0.0, (high_water_equity - equity) / high_water_equity * 100.0)
    
    if daily_loss_pct >= config.max_daily_loss_pct:
        await db.execute(text("""
            UPDATE risk_state SET trading_halted=true, halt_reason=:reason, updated_at=:now 
            WHERE account_id=:account_id AND day_key=:day_key
        """), {"reason": "DAILY_LOSS_LIMIT", "now": _utcnow(), "account_id": account_id, "day_key": state["day_key"]})
        return None, "DAILY_LOSS_LIMIT"
        
    if drawdown_pct >= config.max_drawdown_pct:
        await db.execute(text("""
            UPDATE risk_state SET trading_halted=true, halt_reason=:reason, updated_at=:now 
            WHERE account_id=:account_id AND day_key=:day_key
        """), {"reason": "MAX_DRAWDOWN", "now": _utcnow(), "account_id": account_id, "day_key": state["day_key"]})
        return None, "MAX_DRAWDOWN"

    counts = (await db.execute(text("""
        SELECT COUNT(*) AS total
        FROM open_positions WHERE account_id=:account_id
    """), {"account_id": account_id})).mappings().first()
    
    symbol_counts = (await db.execute(text("""
        SELECT COALESCE(SUM(volume),0) AS symbol_volume
        FROM open_positions WHERE account_id=:account_id AND symbol=:symbol
    """), {"account_id": account_id, "symbol": symbol})).mappings().first()
    
    open_total = int(counts["total"] or 0)
    symbol_exposure = float(symbol_counts["symbol_volume"] or 0)
    if open_total >= config.max_open_positions:
        return None, "MAX_OPEN_POSITIONS"
    if symbol_exposure >= config.max_symbol_exposure_lots:
        return None, "MAX_SYMBOL_EXPOSURE"

    pending = await _active_counts(db, account_id, account_number, symbol)
    if pending >= config.max_pending_orders:
        return None, "MAX_PENDING_ORDERS"
    # Pending orders can become positions without another backend risk check.
    # Reserve open-position capacity for both live positions and queued orders.
    if open_total + pending >= config.max_open_positions:
        return None, "MAX_OPEN_AND_PENDING_POSITIONS"

    spec = await _symbol_spec(db, symbol, account_id)
    if not spec:
        return None, "SYMBOL_SPEC_MISSING"
    if isinstance(spec, ContractSpec) and not spec.commission_known:
        return None, "COMMISSION_PROFILE_MISSING"

    lot = calculate_position_size(equity, config.risk_per_trade_pct, entry, stop, spec)
    if lot <= 0:
        return None, "RISK_TOO_SMALL_FOR_SYMBOL_MIN_LOT"
        
    max_additional = max(0.0, config.max_symbol_exposure_lots - symbol_exposure)
    if lot > max_additional:
        lot = _round_step(max_additional, float(spec.volume_step))
    if lot < float(spec.volume_min):
        return None, "EXPOSURE_LIMIT_BELOW_MIN_LOT"

    distance_points = abs(entry - stop) / float(spec.point)
    min_stops = int(spec.stops_level_points or 0)
    if distance_points < min_stops:
        return None, "STOP_TOO_CLOSE"

    return {"lot_size": lot, "equity": equity, "account_number": account_number}, None
