# ============================================================
# app/api/mt5_router.py
# النسخة النهائية — V2.1
# ------------------------------------------------------------
# تدعم:
# - مزامنة آمنة للحسابات المتعددة (بدون TRUNCATE)
# - Smart Position Management (polling/ack/report)
# - حفظ current_price الحقيقي من EA
# - منع ACK وهمي عبر RETURNING id
# - إصلاح حذف الصفقات بـ != ALL(:tickets)
# ============================================================

import logging
from typing import List, Optional
from datetime import datetime, timezone

from fastapi import (
    APIRouter, Header, HTTPException, BackgroundTasks,
    Request, Depends, Query,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field

from database import AsyncSessionLocal, get_db
from app.config import config
from app.domain import schemas
from app.services.strategy_evaluator import evaluate_and_execute_strategy
from app.services.broker_contracts import load_contract_spec, build_feed_key
from app.repositories.trade_repo import TradeRepository
from app.repositories.position_command_repo import PositionCommandRepository
from app.services import trade_service
from app.services.risk_manager import record_account_equity_snapshot


logger = logging.getLogger("mt5_router")

def _identity_keys(broker, server):
    import re
    server_name = (server or "unknown").strip() or "unknown"
    broker_name = (broker or server_name or "legacy").strip() or "legacy"
    norm = lambda value: re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "unknown"
    return broker_name, norm(broker_name), norm(server_name)

router = APIRouter(prefix="/api/v1/mt5", tags=["MT5 Gateway"])


# =====================================================================
# نماذج داخلية
# =====================================================================
class CommandAck(BaseModel):
    ea_id: str
    account_number: int
    broker: str = Field(min_length=1,max_length=128)
    server: str = Field(min_length=1,max_length=128)


class CommandReport(BaseModel):
    status: str
    mt5_ticket: Optional[int] = 0
    mt5_order_ticket: Optional[int] = 0
    mt5_deal_ticket: Optional[int] = 0
    fill_price: Optional[float] = 0.0
    executed_volume: Optional[float] = 0.0
    mt5_retcode: Optional[int] = 0
    error_message: Optional[str] = ""
    ea_id: Optional[str] = ""
    account_number: Optional[int] = 0
    broker: str = Field(min_length=1,max_length=128)
    server: str = Field(min_length=1,max_length=128)
    command_id: Optional[str] = ""


class PositionCommandAck(BaseModel):
    ea_id: str
    account_number: int
    broker: str = Field(min_length=1,max_length=128)
    server: str = Field(min_length=1,max_length=128)


class PositionCommandReport(BaseModel):
    status: str
    position_ticket: int
    executed_sl: Optional[float] = None
    executed_tp: Optional[float] = None
    executed_volume: Optional[float] = None
    mt5_retcode: Optional[int] = None
    error_message: Optional[str] = None
    ea_id: Optional[str] = ""
    account_number: Optional[int] = None
    broker: str = Field(min_length=1,max_length=128)
    server: str = Field(min_length=1,max_length=128)


# =====================================================================
# Auth
# =====================================================================

def _authorize(x_mt5_key: Optional[str]):
    """
    التحقق من مفتاح MT5.

    ⚠️ ملاحظة أمنية: لا يوجد مفتاح ثابت مُضمَّن في الكود.
    المفتاح يجب أن يكون في config (بيئة الإنتاج).
    """
    if config.require_mt5_api_key:
        valid_keys = [
            k for k in [getattr(config, "mt5_api_key", None)] if k
        ]
        if not valid_keys:
            raise HTTPException(500, "Server misconfigured: no API key set")
        if not x_mt5_key or x_mt5_key not in valid_keys:
            raise HTTPException(401, "Invalid or missing MT5 authentication key")


class TPExtensionReport(BaseModel):
    """EA report for a completed trailing take-profit extension."""

    account_number: int = Field(gt=0)
    broker: str = Field(min_length=1, max_length=128)
    server: str = Field(min_length=1, max_length=128)
    ea_id: str = Field(min_length=1, max_length=128)
    magic: int
    position_identifier: int = Field(gt=0)
    symbol: str = Field(min_length=1, max_length=64)
    tp_extension_count: int = Field(ge=1)
    old_tp: float = Field(gt=0)
    new_tp: float = Field(gt=0)


# =====================================================================
# Background strategy runner
# =====================================================================

async def run_strategy_in_background(
    symbol: str, timeframe: str, latest_candle: schemas.CandleItem,
    account_id: str, broker_key: str, server_key: str, feed_key: str, ea_id: str,
):
    """Evaluate only against the exact account, market feed and broker contract."""
    async with AsyncSessionLocal() as db:
        try:
            state=(await db.execute(text("SELECT is_running FROM bot_state WHERE id=1 LIMIT 1"))).mappings().first()
            if state and not state["is_running"]: return
            account=(await db.execute(text("""
                SELECT id,account_number,balance,equity,currency FROM trading_accounts
                WHERE id=CAST(:aid AS UUID) AND broker_key=:bk AND server_key=:sk
                  AND is_active=true AND is_trade_allowed=true
            """),{"aid":account_id,"bk":broker_key,"sk":server_key})).mappings().first()
            if not account or float(account["balance"] or 0)<=0:
                logger.warning("Strategy blocked: inactive account_id=%s",account_id); return
            try:
                spec=await load_contract_spec(db,symbol,account_id=account_id)
            except ValueError as exc:
                logger.error("Strategy blocked: broker contract unavailable %s %s/%s: %s",symbol,broker_key,server_key,exc)
                return
            quote=(await db.execute(text("""
                SELECT bid,ask,quote_time FROM market_quotes
                WHERE account_id=CAST(:aid AS UUID) AND symbol=:symbol
                  AND quote_time >= NOW() - INTERVAL '15 seconds'
                ORDER BY quote_time DESC LIMIT 1
            """),{"aid":account_id,"symbol":symbol})).mappings().first()
            if not quote:
                logger.warning("Strategy blocked: no fresh account-scoped quote account_id=%s symbol=%s",account_id,symbol)
                return
            bid,ask=float(quote["bid"]),float(quote["ask"])
            if bid<=0 or ask<bid or float(spec.point)<=0:
                logger.warning("Strategy blocked: invalid live quote account_id=%s symbol=%s",account_id,symbol)
                return
            market_data={
                "symbol":symbol,"timeframe":timeframe,"open_time":str(latest_candle.open_time),
                "open":float(latest_candle.open),"high":float(latest_candle.high),
                "low":float(latest_candle.low),"close":float(latest_candle.close),
                "volume":float(latest_candle.volume),"balance":float(account["balance"] or 0),
                "equity":float(account["equity"] or 0),"bid":bid,"ask":ask,
                "spread_points":(ask-bid)/float(spec.point),"tick_size":float(spec.tick_size),
                "tick_value":float(spec.tick_value_loss or spec.tick_value),"point":float(spec.point),
                "digits":int(spec.digits),"volume_min":float(spec.volume_min),
                "volume_max":float(spec.volume_max),"volume_step":float(spec.volume_step),
                "contract_size":float(spec.contract_size),
                "profit_currency":spec.profit_currency,"margin_currency":spec.margin_currency,
                "commission_per_lot":float(spec.commission_per_lot or 0),
                "commission_known":bool(spec.commission_known),
                "tick_value_loss":spec.tick_value_loss,"tick_value_profit":spec.tick_value_profit,
                "account_currency":spec.account_currency,"spread_points":spec.spread_points,
                "swap_long":float(spec.swap_long or 0),"swap_short":float(spec.swap_short or 0),
                "broker_key":broker_key,"server_key":server_key,"feed_key":feed_key,
                "account_id":account_id,"ea_id":ea_id,"account_number":int(account["account_number"]),
                "candle_key":str(latest_candle.open_time),
            }
            result=await evaluate_and_execute_strategy(
                db=db,account_id=account_id,
                strategy_name=getattr(config,"default_strategy","trend_following"),
                market_data=market_data)
            if result.get("decision","HOLD")!="HOLD":
                logger.info("Signal %s %s account_id=%s",result.get("decision"),symbol,account_id)
        except Exception as exc:
            logger.exception("Strategy execution error: %s",exc)


# =====================================================================
# 1. Account Sync
# =====================================================================

@router.post("/account/sync")
async def sync_account(
    account_data: schemas.AccountHeartbeat,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    _authorize(x_mt5_key)
    try:
        margin_level = (
            account_data.margin_level
            if account_data.margin_level is not None
            else (
                account_data.equity / account_data.margin * 100
                if account_data.margin > 0 else 0
            )
        )
        broker_name, broker_key, server_key = _identity_keys(account_data.broker, account_data.server)
        server_name = account_data.server or "unknown"

        result = (await db.execute(text("""
            UPDATE trading_accounts
            SET balance = CAST(:balance AS NUMERIC),
                equity = CAST(:equity AS NUMERIC),
                margin = CAST(:margin AS NUMERIC),
                free_margin = CAST(:free_margin AS NUMERIC),
                profit = CAST(:profit AS NUMERIC),
                margin_level = CAST(:margin_level AS NUMERIC),
                is_connected = :connected,
                is_active = true,
                is_trade_allowed = :is_trade_allowed,
                server = :server,
                broker_name = :broker_name,
                broker_key = :broker_key,
                server_key = :server_key,
                currency = :currency,
                leverage = COALESCE(:leverage, leverage),
                ea_id = COALESCE(NULLIF(:ea_id, ''), ea_id),
                ea_version = COALESCE(NULLIF(:ea_version, ''), ea_version),
                last_sync = NOW(),
                last_heartbeat = NOW(),
                updated_at = NOW()
            WHERE broker_key = :broker_key AND server_key = :server_key
              AND account_number = CAST(:account AS BIGINT)
            RETURNING id
        """), {
            "balance": account_data.balance,
            "equity": account_data.equity,
            "margin": account_data.margin,
            "free_margin": account_data.free_margin,
            "profit": account_data.profit,
            "margin_level": margin_level,
            "connected": account_data.is_connected,
            "is_trade_allowed": getattr(account_data, "is_trade_allowed", True),
            "server": server_name,
            "broker_name": broker_name,
            "broker_key": broker_key,
            "server_key": server_key,
            "currency": account_data.currency,
            "leverage": account_data.leverage,
            "ea_id": account_data.ea_id or "",
            "ea_version": account_data.ea_version or "",
            "account": account_data.account_number,
        })).first()

        if not result:
            await db.execute(text("""
                INSERT INTO trading_accounts(
                    account_number, broker_name, broker_key, server_key, server, balance, equity, margin, free_margin,
                    profit, margin_level, is_connected, is_active, is_trade_allowed,
                    currency, leverage, ea_id, ea_version,
                    last_sync, last_heartbeat, created_at, updated_at
                )
                VALUES(
                    CAST(:account AS BIGINT), :broker_name, :broker_key, :server_key, :server,
                    CAST(:balance AS NUMERIC), CAST(:equity AS NUMERIC),
                    CAST(:margin AS NUMERIC), CAST(:free_margin AS NUMERIC),
                    CAST(:profit AS NUMERIC), CAST(:margin_level AS NUMERIC),
                    :connected, true, :is_trade_allowed,
                    :currency, COALESCE(:leverage, 500),
                    :ea_id, :ea_version,
                    NOW(), NOW(), NOW(), NOW()
                )
            """), {
                "account": account_data.account_number,
                "server": server_name,
                "broker_name": broker_name,
                "broker_key": broker_key,
                "server_key": server_key,
                "balance": account_data.balance,
                "equity": account_data.equity,
                "margin": account_data.margin,
                "free_margin": account_data.free_margin,
                "profit": account_data.profit,
                "margin_level": margin_level,
                "connected": account_data.is_connected,
                "is_trade_allowed": getattr(account_data, "is_trade_allowed", True),
                "currency": account_data.currency,
                "leverage": account_data.leverage,
                "ea_id": account_data.ea_id or "",
                "ea_version": account_data.ea_version or "",
            })

        account_row = (await db.execute(text("""
            SELECT id FROM trading_accounts
            WHERE broker_key=:broker_key AND server_key=:server_key
              AND account_number=CAST(:account AS BIGINT)
            FOR UPDATE
        """), {
            "broker_key": broker_key, "server_key": server_key,
            "account": account_data.account_number,
        })).mappings().first()
        if not account_row:
            raise RuntimeError("ACCOUNT_UPSERT_DID_NOT_PERSIST")
        await record_account_equity_snapshot(
            db, str(account_row["id"]), float(account_data.equity)
        )
        await db.commit()
        return {"status": "success", "account_number": account_data.account_number}

    except Exception as exc:
        await db.rollback()
        logger.exception("Account sync failed: %s", exc)
        raise HTTPException(500, "Account synchronization failed")


# =====================================================================
# 2. Heartbeat
# =====================================================================

@router.post("/heartbeat")
async def account_heartbeat(
    account_data: schemas.AccountHeartbeat,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    _authorize(x_mt5_key)
    try:
        broker_name, broker_key, server_key = _identity_keys(account_data.broker, account_data.server)
        margin_level = (
            account_data.margin_level
            if account_data.margin_level is not None
            else (
                account_data.equity / account_data.margin * 100
                if account_data.margin > 0 else 0
            )
        )
        result = await db.execute(text("""
            UPDATE trading_accounts
            SET balance = CAST(:balance AS NUMERIC),
                equity = CAST(:equity AS NUMERIC),
                margin = CAST(:margin AS NUMERIC),
                free_margin = CAST(:free_margin AS NUMERIC),
                profit = CAST(:profit AS NUMERIC),
                margin_level = CAST(:margin_level AS NUMERIC),
                is_connected = :connected,
                is_active = true,
                broker_name = :broker_name,
                broker_key = :broker_key,
                server_key = :server_key,
                currency = :currency,
                ea_id = COALESCE(NULLIF(:ea_id, ''), ea_id),
                ea_version = COALESCE(NULLIF(:ea_version, ''), ea_version),
                last_heartbeat = NOW(),
                last_sync = NOW(),
                updated_at = NOW()
            WHERE broker_key = :broker_key AND server_key = :server_key AND account_number = CAST(:account AS BIGINT)
        """), {
            "balance": account_data.balance,
            "equity": account_data.equity,
            "margin": account_data.margin,
            "free_margin": account_data.free_margin,
            "profit": account_data.profit,
            "margin_level": margin_level,
            "connected": account_data.is_connected,
            "ea_id": account_data.ea_id or "",
            "ea_version": account_data.ea_version or "",
            "account": account_data.account_number,
            "broker_name": broker_name,
            "broker_key": broker_key,
            "server_key": server_key,
            "currency": account_data.currency,
        })
        if result.rowcount == 0:
            raise HTTPException(404, "Trading account not found; sync account before heartbeat")

        account_row = (await db.execute(text("""
            SELECT id FROM trading_accounts
            WHERE broker_key=:broker_key AND server_key=:server_key
              AND account_number=CAST(:account AS BIGINT)
            FOR UPDATE
        """), {
            "broker_key": broker_key, "server_key": server_key,
            "account": account_data.account_number,
        })).mappings().first()
        if not account_row:
            raise RuntimeError("ACCOUNT_HEARTBEAT_TARGET_DISAPPEARED")
        await record_account_equity_snapshot(
            db, str(account_row["id"]), float(account_data.equity)
        )
        await db.commit()
        return {"status": "success", "account_number": account_data.account_number}

    except HTTPException:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Heartbeat failed: %s", exc)
        raise HTTPException(500, "Heartbeat failed")


# =====================================================================
# 3. Candles Sync
# =====================================================================

def _latest_new_closed_candle(candles, previous_latest_time):
    """Return the newest closed candle newer than the last stored closed candle."""
    candidates = [
        candle for candle in candles
        if getattr(candle, "is_closed", True)
        and (
            previous_latest_time is None
            or candle.open_time > previous_latest_time
        )
    ]
    return max(candidates, key=lambda candle: candle.open_time) if candidates else None


async def process_candles_background_task(
    req: schemas.CandlesSyncRequest, account_id: str,
    broker_key: str, server_key: str, feed_key: str, ea_id: str,
):
    async with AsyncSessionLocal() as db:
        try:
            from datetime import timezone
            from zoneinfo import ZoneInfo
            for candle in req.candles:
                if candle.open_time.tzinfo is None:
                    if not req.server_timezone:
                        raise ValueError("naive broker-local candle timestamp requires server_timezone")
                    # Reject ambiguous/non-existent wall times around DST
                    # transitions instead of silently choosing one UTC instant.
                    zone = ZoneInfo(req.server_timezone)
                    local_time = candle.open_time
                    candidates = {
                        local_time.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
                        for fold in (0, 1)
                    }
                    roundtrips = {
                        instant.astimezone(zone).replace(tzinfo=None)
                        for instant in candidates
                    }
                    if local_time not in roundtrips or len(candidates) > 1:
                        raise ValueError(
                            f"ambiguous or nonexistent broker-local candle timestamp: {local_time.isoformat()}"
                        )
                    candle.open_time = next(iter(candidates))
                else:
                    candle.open_time = candle.open_time.astimezone(timezone.utc)
            previous_latest_time=None
            if req.timeframe.upper()==config.entry_timeframe.upper():
                row=(await db.execute(text("""
                    SELECT MAX(open_time) AS latest FROM candles
                    WHERE feed_key=:feed_key AND symbol_name=:sym AND timeframe=:tf AND is_closed=true
                """),{"feed_key":feed_key,"sym":req.symbol,"tf":req.timeframe})).mappings().first()
                previous_latest_time=row["latest"] if row else None
            params=[{"feed_key":feed_key,"sym":req.symbol,"tf":req.timeframe,
                "ot":c.open_time,"o":c.open,"h":c.high,"l":c.low,"c":c.close,
                "v":c.volume,"ic":getattr(c,"is_closed",True),
                "ds":("MT5_TZ_NORMALIZED" if req.server_timezone else "MT5_LEGACY_OFFSET"),
                "source_timezone":(req.server_timezone or None)} for c in req.candles]
            for i in range(0,len(params),100):
                await db.execute(text("""
                    INSERT INTO candles(feed_key,symbol_name,timeframe,open_time,open,high,low,close,
                                        volume,is_closed,data_source,source_timezone,created_at)
                    VALUES(:feed_key,:sym,:tf,:ot,:o,:h,:l,:c,:v,:ic,:ds,:source_timezone,NOW())
                    ON CONFLICT(feed_key,symbol_name,timeframe,open_time) DO UPDATE SET
                      open=EXCLUDED.open,high=EXCLUDED.high,low=EXCLUDED.low,close=EXCLUDED.close,
                      volume=EXCLUDED.volume,is_closed = candles.is_closed OR EXCLUDED.is_closed,
                      data_source=EXCLUDED.data_source,
                      source_timezone=EXCLUDED.source_timezone
                    WHERE (
                      candles.open,candles.high,candles.low,candles.close,
                      candles.volume,candles.is_closed,candles.data_source
                    ) IS DISTINCT FROM (
                      EXCLUDED.open,EXCLUDED.high,EXCLUDED.low,EXCLUDED.close,
                      EXCLUDED.volume,EXCLUDED.is_closed,EXCLUDED.data_source
                    )
                """),params[i:i+100])
            await db.commit()
            latest = None
            if req.timeframe.upper() == config.entry_timeframe.upper():
                latest = _latest_new_closed_candle(req.candles, previous_latest_time)
            return latest
        except Exception as exc:
            await db.rollback()
            logger.exception("Candles sync failed: %s", exc)
            raise


@router.post("/candles/sync")
async def sync_candles(
    req: schemas.CandlesSyncRequest,
    background_tasks: BackgroundTasks,
    x_mt5_key: Optional[str] = Header(default=None),
):
    _authorize(x_mt5_key)
    if not req.candles:
        return {"status": "ignored", "count": 0}
    if any(c.symbol != req.symbol or c.timeframe != req.timeframe for c in req.candles):
        raise HTTPException(422, "Every candle must match request symbol/timeframe")
    _,bk,sk=_identity_keys(req.broker,req.server)
    feed_key=build_feed_key("mt5",bk,sk)
    async with AsyncSessionLocal() as session:
        account=(await session.execute(text("""
            SELECT id FROM trading_accounts WHERE broker_key=:bk AND server_key=:sk
              AND account_number=:n AND ea_id=:ea LIMIT 1
        """),{"bk":bk,"sk":sk,"n":req.account_number,"ea":req.ea_id})).mappings().first()
    if not account:
        raise HTTPException(409, "Sync exact broker/server/account before candles")

    # A normalized timestamp is only trustworthy when the timezone exactly
    # matches the account/symbol contract previously synchronized by the EA.
    if req.server_timezone:
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(req.server_timezone)
        except Exception as exc:
            raise HTTPException(422, f"Invalid IANA server_timezone: {exc}") from exc
        async with AsyncSessionLocal() as session:
            contract_timezone = (await session.execute(text("""
                SELECT server_timezone FROM account_symbol_valuations
                WHERE account_id=CAST(:account_id AS UUID) AND symbol=:symbol
            """), {"account_id": str(account["id"]), "symbol": req.symbol})).scalar_one_or_none()
        if not contract_timezone or str(contract_timezone).strip() != req.server_timezone:
            raise HTTPException(
                409,
                "Candle server_timezone does not match the synchronized broker contract; sync symbol specs first",
            )
        async with AsyncSessionLocal() as session:
            conflicting_timezone = (await session.execute(text("""
                SELECT 1
                FROM trading_accounts ta
                JOIN account_symbol_valuations av ON av.account_id = ta.id
                WHERE ta.broker_key = :broker_key AND ta.server_key = :server_key
                  AND av.symbol = :symbol
                  AND NULLIF(av.server_timezone, '') IS NOT NULL
                  AND av.server_timezone <> :server_timezone
                LIMIT 1
            """), {
                "broker_key": bk, "server_key": sk, "symbol": req.symbol,
                "server_timezone": req.server_timezone,
            })).first()
        if conflicting_timezone:
            raise HTTPException(
                409,
                "Broker/server candle feed already has a different configured timezone",
            )

    # Commit before acknowledging. The EA immediately reads the closed-candle
    # watermark after POST; a background task caused a race where accepted
    # candles were not yet visible and the EA stopped recovery prematurely.
    latest = await process_candles_background_task(
        req, str(account["id"]), bk, sk, feed_key, req.ea_id
    )
    if latest is not None:
        background_tasks.add_task(
            run_strategy_in_background,
            req.symbol, req.timeframe, latest, str(account["id"]),
            bk, sk, feed_key, req.ea_id,
        )
    return {
        "status": "success",
        "count": len(req.candles),
        "data_source": "MT5_TZ_NORMALIZED" if req.server_timezone else "MT5_LEGACY_OFFSET",
        "persisted": True,
    }


# =====================================================================
# 4. Candles Status
# =====================================================================

@router.get("/candles/status")
async def check_candles_status(
    symbol: str,
    timeframe: str,
    feed_key: str = Query(min_length=1,max_length=192),
    server_timezone: Optional[str] = Query(default=None, max_length=64),
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    _authorize(x_mt5_key)
    try:
        row = (await db.execute(text("""
            SELECT
                COUNT(*) AS total,
                MAX(open_time) AS latest_observed,
                MAX(open_time) FILTER (WHERE is_closed = true) AS latest_closed
            FROM candles
            WHERE feed_key=:feed_key AND symbol_name=:sym AND timeframe=:tf
        """), {"feed_key":feed_key,"sym":symbol,"tf":timeframe})).mappings().first()

        total = row["total"] if row else 0
        latest_observed = row["latest_observed"] if row else None
        latest_closed = row["latest_closed"] if row else None

        last_open_time_server = ""
        if latest_closed and server_timezone:
            try:
                from zoneinfo import ZoneInfo
                last_open_time_server = latest_closed.astimezone(
                    ZoneInfo(server_timezone)
                ).replace(tzinfo=None).isoformat()
            except Exception as exc:
                raise HTTPException(422, f"Invalid broker server timezone: {exc}")
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "feed_key": feed_key,
            "last_open_time_server": last_open_time_server,
            "count": total,
            "latest_candle": str(latest_observed) if latest_observed else None,
            "latest_observed_open_time": (
                latest_observed.isoformat() if latest_observed else ""
            ),
            "latest_closed_open_time": (
                latest_closed.isoformat() if latest_closed else ""
            ),
            # Backward-compatible field: this watermark must only represent
            # a fully closed candle, never the currently forming candle.
            "last_open_time": latest_closed.isoformat() if latest_closed else "",
            "ready": total >= 200,
        }

    except HTTPException:
        raise
    except Exception as exc:
        logger.warning(
            "⚠️ DB busy checking status for %s %s: %s",
            symbol, timeframe, exc,
        )
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "feed_key": feed_key,
            "count": 0,
            "latest_candle": None,
            "latest_observed_open_time": "",
            "latest_closed_open_time": "",
            "last_open_time": "",
            "ready": False,
            "error": "Database temporarily busy",
        }


# =====================================================================
# 5. Positions Sync — النسخة النهائية
# =====================================================================

@router.post("/positions/sync")
async def sync_positions(
    req: schemas.PositionsSyncRequest,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    مزامنة الصفقات المفتوحة.

    ✅ إصلاحات:
    - إزالة TRUNCATE.
    - حفظ current_price الحقيقي من EA.
    - حفظ identifier, magic, open_time.
    - حذف الصفقات المغلقة لنفس الحساب فقط عبر NOT IN مع expanding bindparam.
    - تنظيف حالات الإدارة للصفقات المغلقة.
    """
    _authorize(x_mt5_key)

    account = req.account_number
    if not account or account <= 0:
        raise HTTPException(400, "account_number مطلوب")
    broker_name, broker_key, server_key = _identity_keys(req.broker, req.server)
    account_row = (await db.execute(text("""
        SELECT id FROM trading_accounts
        WHERE broker_key=:broker_key AND server_key=:server_key
          AND account_number=:account_number LIMIT 1
    """), {"broker_key": broker_key, "server_key": server_key, "account_number": account})).mappings().first()
    if not account_row:
        raise HTTPException(409, "Unknown broker/server/account identity; sync account first")
    account_id = str(account_row["id"])
    sync_scope = (req.sync_scope or "ALL_ACCOUNT_POSITIONS").upper()
    if sync_scope not in {"ALL_ACCOUNT_POSITIONS", "EA_POSITIONS_ONLY"}:
        raise HTTPException(400, "Invalid sync_scope")
    partial_scope = sync_scope == "EA_POSITIONS_ONLY"
    if partial_scope and req.magic is None:
        raise HTTPException(400, "magic is required for EA_POSITIONS_ONLY")

    try:
        # --------------------------------------------------------
        # 1. UPSERT لكل صفقة
        # --------------------------------------------------------
        for pos in req.positions:
            current_p = float(pos.current_price or 0.0)
            if current_p <= 0:
                current_p = float(pos.price_open or 0.0)

            open_time = pos.open_time or pos.updated_at or None

            result = await db.execute(text("""
                INSERT INTO open_positions (
                    account_id, ticket, account_number, identifier, magic,
                    symbol, position_type, volume,
                    open_price, current_price, sl, tp, profit,
                    open_time, updated_at
                )
                VALUES (
                    :account_id, :ticket, :account_number, :identifier, :magic,
                    :sym, :type, :vol,
                    :open_p, :curr_p, :sl, :tp, :profit,
                    :open_time, NOW()
                )
                ON CONFLICT (account_id, ticket) DO UPDATE SET
                    account_number = EXCLUDED.account_number,
                    identifier = EXCLUDED.identifier,
                    magic = EXCLUDED.magic,
                    symbol = EXCLUDED.symbol,
                    position_type = EXCLUDED.position_type,
                    volume = EXCLUDED.volume,
                    open_price = EXCLUDED.open_price,
                    current_price = EXCLUDED.current_price,
                    sl = EXCLUDED.sl,
                    tp = EXCLUDED.tp,
                    profit = EXCLUDED.profit,
                    open_time = COALESCE(
                        open_positions.open_time,
                        EXCLUDED.open_time
                    ),
                    updated_at = NOW()
                WHERE open_positions.account_id = EXCLUDED.account_id
            """), {
                "account_id": account_id,
                "ticket": int(pos.ticket),
                "account_number": account,
                "identifier": int(pos.identifier) if pos.identifier else None,
                "magic": int(pos.magic) if pos.magic is not None else None,
                "sym": pos.symbol,
                "type": pos.side,
                "vol": pos.volume,
                "open_p": pos.price_open,
                "curr_p": current_p,
                "sl": pos.stop_loss,
                "tp": pos.take_profit,
                "profit": pos.profit,
                "open_time": open_time,
            })
            if result.rowcount == 0:
                raise HTTPException(409, "Position ticket belongs to a different account")

        # --------------------------------------------------------
        # 2. Scope-aware cleanup. Partial EA snapshots must never
        # delete positions belonging to another Magic number.
        # --------------------------------------------------------
        from sqlalchemy import bindparam

        scope_filter = "account_id = :account_id"
        delete_params = {"account_id": account_id}
        if sync_scope == "EA_POSITIONS_ONLY":
            scope_filter += " AND magic = :magic"
            delete_params["magic"] = req.magic

        live_tickets = [int(p.ticket) for p in req.positions if p.ticket]
        if live_tickets:
            stmt = text(f"""
                DELETE FROM open_positions
                WHERE {scope_filter}
                  AND ticket NOT IN :tickets
            """).bindparams(bindparam("tickets", expanding=True))
            await db.execute(stmt, {**delete_params, "tickets": live_tickets})
        else:
            await db.execute(
                text(f"DELETE FROM open_positions WHERE {scope_filter}"),
                delete_params,
            )

        await db.commit()

        # --------------------------------------------------------
        # 3. تنظيف حالات الإدارة للصفقات المغلقة
        # --------------------------------------------------------
        try:
            command_repo = PositionCommandRepository(db)
            open_tickets = {int(p.ticket) for p in req.positions if p.ticket}
            if not partial_scope:
                await command_repo.cleanup_states_for_closed_positions(
                    account_number=account,
                    account_id=account_id,
                    open_tickets=open_tickets,
                )
        except Exception as cleanup_exc:
            logger.warning("State cleanup failed: %s", cleanup_exc)

        return {"status": "success", "count": len(req.positions)}

    except HTTPException:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Sync positions failed: %s", exc)
        raise HTTPException(500, "Sync positions failed")
# =====================================================================
# Position take-profit extension reporting
# =====================================================================

@router.post("/positions/tp-extension")
async def report_tp_extension(
    report: TPExtensionReport,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    Persist EA-side trailing-TP extensions. The account/EA pair is checked
    before accepting the event; the event key makes retries idempotent.
    """
    _authorize(x_mt5_key)
    try:
        account = (await db.execute(text("""
            SELECT id
            FROM trading_accounts
            WHERE broker_key = :broker_key AND server_key = :server_key
              AND account_number = :account_number AND ea_id = :ea_id
            LIMIT 1
        """), {
            "broker_key": _identity_keys(report.broker, report.server)[1],
            "server_key": _identity_keys(report.broker, report.server)[2],
            "account_number": report.account_number,
            "ea_id": report.ea_id,
        })).first()
        if not account:
            raise HTTPException(404, "Trading account not found for this EA")

        await db.execute(text("""
            INSERT INTO position_tp_extensions (
                account_id, account_number, ea_id, magic, position_identifier,
                symbol, tp_extension_count, old_tp, new_tp, reported_at
            ) VALUES (
                :account_id, :account_number, :ea_id, :magic, :position_identifier,
                :symbol, :tp_extension_count, :old_tp, :new_tp, NOW()
            )
            ON CONFLICT (
                account_id, ea_id, position_identifier,
                tp_extension_count, new_tp
            ) DO NOTHING
        """), {
            "account_id": account["id"],
            "account_number": report.account_number,
            "ea_id": report.ea_id,
            "magic": report.magic,
            "position_identifier": report.position_identifier,
            "symbol": report.symbol.upper(),
            "tp_extension_count": report.tp_extension_count,
            "old_tp": report.old_tp,
            "new_tp": report.new_tp,
        })
        await db.commit()
        return {
            "status": "success",
            "position_identifier": report.position_identifier,
            "tp_extension_count": report.tp_extension_count,
        }
    except HTTPException:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("TP extension report failed: %s", exc)
        raise HTTPException(500, "TP extension report failed") from exc


# =====================================================================
# 6. Pending Orders Sync
# =====================================================================

@router.post("/pending-orders/sync")
async def sync_pending_orders(
    req: schemas.PendingOrdersSyncRequest,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    مزامنة الأوامر المعلقة.

    ✅ إصلاح: استخدام NOT IN مع expanding bindparam بدل != ALL.
    """
    _authorize(x_mt5_key)

    account = req.account_number
    if not account or account <= 0:
        raise HTTPException(400, "account_number مطلوب")
    broker_name, broker_key, server_key = _identity_keys(req.broker, req.server)
    account_row = (await db.execute(text("SELECT id FROM trading_accounts WHERE broker_key=:b AND server_key=:s AND account_number=:n LIMIT 1"), {"b": broker_key, "s": server_key, "n": account})).mappings().first()
    if not account_row:
        raise HTTPException(409, "Unknown broker/server/account identity; sync account first")
    account_id = str(account_row["id"])
    sync_scope = (req.sync_scope or "ALL_ACCOUNT_POSITIONS").upper()
    if sync_scope not in {"ALL_ACCOUNT_POSITIONS", "EA_POSITIONS_ONLY"}:
        raise HTTPException(400, "Invalid sync_scope")
    partial_scope = sync_scope == "EA_POSITIONS_ONLY"
    if partial_scope and req.magic is None:
        raise HTTPException(400, "magic is required for EA_POSITIONS_ONLY")

    try:
        # 1. UPSERT
        for o in req.orders:
            if partial_scope and o.magic != req.magic:
                raise HTTPException(400, "Pending order magic does not match EA scope")
            result = await db.execute(text("""
                INSERT INTO pending_orders (
                    account_id, ticket, account_number, magic, symbol, side, volume,
                    price_open, stop_loss, take_profit, updated_at
                )
                VALUES (
                    :account_id, :ticket, :account_number, :magic, :sym, :side, :vol,
                    :price_open, :sl, :tp, NOW()
                )
                ON CONFLICT (account_id, ticket) DO UPDATE SET
                    account_number = EXCLUDED.account_number,
                    magic = EXCLUDED.magic,
                    symbol = EXCLUDED.symbol,
                    side = EXCLUDED.side,
                    volume = EXCLUDED.volume,
                    price_open = EXCLUDED.price_open,
                    stop_loss = EXCLUDED.stop_loss,
                    take_profit = EXCLUDED.take_profit,
                    updated_at = NOW()
                WHERE pending_orders.account_id = EXCLUDED.account_id
            """), {
                "account_id": account_id,
                "ticket": int(o.ticket),
                "account_number": account,
                "magic": int(o.magic) if o.magic is not None else None,
                "sym": o.symbol,
                "side": o.side,
                "vol": o.volume,
                "price_open": o.price_open,
                "sl": o.stop_loss,
                "tp": o.take_profit,
            })
            if result.rowcount == 0:
                raise HTTPException(409, "Pending-order ticket belongs to a different account")

        # 2. Scope-aware cleanup for pending orders.
        from sqlalchemy import bindparam

        scope_filter = "account_id = :account_id"
        delete_params = {"account_id": account_id}
        if sync_scope == "EA_POSITIONS_ONLY":
            scope_filter += " AND magic = :magic"
            delete_params["magic"] = req.magic

        live_tickets = [int(o.ticket) for o in req.orders if o.ticket]
        if live_tickets:
            stmt = text(f"""
                DELETE FROM pending_orders
                WHERE {scope_filter}
                  AND ticket NOT IN :tickets
            """).bindparams(bindparam("tickets", expanding=True))
            await db.execute(stmt, {**delete_params, "tickets": live_tickets})
        else:
            await db.execute(
                text(f"DELETE FROM pending_orders WHERE {scope_filter}"),
                delete_params,
            )

        await db.commit()
        return {"status": "success", "count": len(req.orders)}

    except HTTPException:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Pending orders sync failed: %s", exc)
        raise HTTPException(500, "Pending orders synchronization failed")

# =====================================================================
# Live market quote ingestion
# =====================================================================

@router.post("/quotes/sync")
async def sync_market_quotes(
    req: schemas.MarketQuotesSyncRequest,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    _authorize(x_mt5_key)
    try:
        for quote in req.quotes:
            if quote.ask < quote.bid:
                raise HTTPException(422, "Crossed quote rejected")
            _,bk,sk=_identity_keys(quote.broker,quote.server)
            account=(await db.execute(text("""
                SELECT id FROM trading_accounts WHERE broker_key=:bk AND server_key=:sk
                  AND account_number=:n AND ea_id=:ea LIMIT 1
            """),{"bk":bk,"sk":sk,"n":quote.account_number,"ea":quote.ea_id})).mappings().first()
            if not account: raise HTTPException(409,"Quote account identity is unknown")
            feed_key=build_feed_key("mt5",bk,sk)
            # Keep an account-scoped, timestamped spread sample for broker-cost
            # evidence. The latest-quote cache below remains the live decision source.
            await db.execute(text("""
                INSERT INTO broker_spread_samples (
                    account_id,symbol,bid,ask,spread_price,quote_time,received_at
                )
                SELECT :account_id,:symbol,:bid,:ask,:spread_price,:quote_time,NOW()
                WHERE NOT EXISTS (
                    SELECT 1 FROM broker_spread_samples
                    WHERE account_id=:account_id AND symbol=:symbol
                      AND quote_time > :quote_time - INTERVAL '5 minutes'
                )
                ON CONFLICT (account_id,symbol,quote_time) DO NOTHING
            """), {
                "account_id":account["id"],"symbol":quote.symbol,
                "bid":quote.bid,"ask":quote.ask,
                "spread_price":quote.ask-quote.bid,"quote_time":quote.quote_time,
            })
            await db.execute(text("""
                INSERT INTO market_quotes (
                    account_id,account_number,ea_id,broker_key,server_key,feed_key,
                    symbol,bid,ask,quote_time,received_at
                ) VALUES (
                    :account_id,:account,:ea_id,:broker_key,:server_key,:feed_key,
                    :symbol,:bid,:ask,:quote_time,NOW()
                )
                ON CONFLICT (account_id,symbol) DO UPDATE SET
                    broker_key=EXCLUDED.broker_key,
                    server_key=EXCLUDED.server_key,
                    feed_key=EXCLUDED.feed_key,
                    bid=EXCLUDED.bid,
                    ask=EXCLUDED.ask,
                    quote_time=EXCLUDED.quote_time,
                    received_at=NOW()
                WHERE EXCLUDED.quote_time >= market_quotes.quote_time
            """), {
                "account_id":account["id"],"account":quote.account_number,"ea_id":quote.ea_id,
                "broker_key":bk,"server_key":sk,"feed_key":feed_key,
                "symbol":quote.symbol,"bid":quote.bid,"ask":quote.ask,
                "quote_time":quote.quote_time,
            })
        await db.commit()
        return {"status": "success", "count": len(req.quotes)}
    except HTTPException:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Market quote sync failed: %s", exc)
        raise HTTPException(500, "Market quote synchronization failed")


# =====================================================================
# 7. Symbol Specs Sync
# =====================================================================

@router.post("/specs/sync")
async def sync_symbol_specs(
    request: Request,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    مزامنة مواصفات الرموز.
    """
    _authorize(x_mt5_key)

    try:
        try:
            raw_json = await request.json()
        except Exception:
            raw_json = request._json if hasattr(request, "_json") else {}

        if not isinstance(raw_json, dict):
            raise HTTPException(422, "Broker/server/account identity required")
        if not str(raw_json.get("broker") or "").strip() or not str(raw_json.get("server") or "").strip():
            raise HTTPException(422,"Non-empty broker and server are required")
        broker_name,broker_key,server_key=_identity_keys(raw_json.get("broker"),raw_json.get("server"))
        account_number=int(raw_json.get("account_number") or 0)
        if account_number <= 0:
            raise HTTPException(422, "account_number required")
        account = (await db.execute(text("""
            SELECT id,currency FROM trading_accounts
            WHERE broker_key=:b AND server_key=:s AND account_number=:n LIMIT 1
        """), {"b":broker_key,"s":server_key,"n":account_number})).mappings().first()
        if not account:
            raise HTTPException(409, "Sync account before symbol specifications")
        account_id=str(account["id"])
        account_currency=str(account["currency"] or "").upper()
        if not account_currency:
            raise HTTPException(409, "Account currency must be synchronized before contract valuation")
        # Accept the legacy single-symbol payload and the Flutter/EA batch contract.
        specs_data = raw_json.get("symbols") if isinstance(raw_json.get("symbols"), list) else [raw_json]
        if not specs_data:
            raise HTTPException(422, "At least one symbol specification is required")
        if any(not isinstance(item, dict) for item in specs_data):
            raise HTTPException(422, "Every symbol specification must be an object")

        count = 0
        for s in specs_data:
            if not isinstance(s, dict):
                continue
            symbol = str(s.get("symbol", "")).strip()
            if not symbol:
                continue

            required = ("point", "digits", "tick_value", "tick_size",
                        "contract_size", "volume_min", "volume_max", "volume_step")
            if any(s.get(key) is None for key in required):
                raise HTTPException(422, f"Incomplete symbol specification: {symbol}")
            point = float(s["point"])
            digits = int(s["digits"])
            tick_value = float(s["tick_value"])
            tick_size = float(s["tick_size"])
            contract_size = float(s["contract_size"])
            volume_min = float(s["volume_min"])
            volume_max = float(s["volume_max"])
            volume_step = float(s["volume_step"])
            if (point <= 0 or digits < 0 or tick_value <= 0 or tick_size <= 0
                    or contract_size <= 0 or volume_min <= 0
                    or volume_max < volume_min or volume_step <= 0):
                raise HTTPException(422, f"Invalid symbol specification: {symbol}")

            stops_level_points = int(
                s.get("stops_level_points") or s.get("stops") or 0
            )
            freeze_level_points = int(
                s.get("freeze_level_points") or s.get("freeze") or 0
            )

            await db.execute(text("""
                INSERT INTO symbol_specs (
                    broker_key,server_key,base_symbol,symbol,digits,point,tick_size,tick_value,
                    volume_min,volume_max,volume_step,stops_level_points,freeze_level_points,
                    contract_size,profit_currency,margin_currency,calculation_mode,spread_points,
                    updated_at
                ) VALUES (
                    :broker_key,:server_key,:base_symbol,:sym,:digits,:point,:ts,:tv,
                    :vmin,:vmax,:vstep,:stops,:freeze,:cs,:profit_currency,:margin_currency,
                    :calculation_mode,:spread_points,NOW()
                )
                ON CONFLICT (broker_key,server_key,symbol) DO UPDATE SET
                    base_symbol=EXCLUDED.base_symbol,digits=EXCLUDED.digits,point=EXCLUDED.point,
                    tick_size=EXCLUDED.tick_size,tick_value=EXCLUDED.tick_value,
                    volume_min=EXCLUDED.volume_min,volume_max=EXCLUDED.volume_max,
                    volume_step=EXCLUDED.volume_step,stops_level_points=EXCLUDED.stops_level_points,
                    freeze_level_points=EXCLUDED.freeze_level_points,contract_size=EXCLUDED.contract_size,
                    profit_currency=EXCLUDED.profit_currency,margin_currency=EXCLUDED.margin_currency,
                    calculation_mode=EXCLUDED.calculation_mode,spread_points=EXCLUDED.spread_points,
                    updated_at=NOW()
            """), {
                "broker_key":broker_key,"server_key":server_key,
                "base_symbol":s.get("base_symbol") or symbol,"sym":symbol,
                "digits":digits,"point":point,"ts":tick_size,"tv":tick_value,
                "vmin":volume_min,"vmax":volume_max,"vstep":volume_step,
                "stops":stops_level_points,"freeze":freeze_level_points,"cs":contract_size,
                "profit_currency":str(s.get("profit_currency") or ""),
                "margin_currency":str(s.get("margin_currency") or ""),
                "calculation_mode":str(s.get("calculation_mode") or ""),
                "spread_points":int(s.get("spread_points") or 0),
            })
            reported_currency=str(s.get("account_currency") or "").upper()
            if reported_currency and reported_currency != account_currency:
                raise HTTPException(409,f"EA account currency mismatch for {symbol}")
            tick_value_loss=float(s.get("tick_value_loss") or tick_value)
            tick_value_profit=float(s.get("tick_value_profit") or tick_value)
            existing_commission=(await db.execute(text("""
                SELECT commission_per_lot,commission_known,commission_source,server_timezone,
                       margin_per_lot,margin_known,swap_long,swap_short,swap_mode,swap_rollover3days
                FROM account_symbol_valuations
                WHERE account_id=CAST(:account_id AS UUID) AND symbol=:symbol
            """),{"account_id":account_id,"symbol":symbol})).first()
            from app.services.symbol_profile import merge_symbol_cost_profile, validate_iana_timezone
            try:
                profile = merge_symbol_cost_profile(s, existing_commission)
                profile["server_timezone"] = validate_iana_timezone(profile["server_timezone"])
            except ValueError as exc:
                raise HTTPException(422, str(exc))
            commission_per_lot = profile["commission_per_lot"]
            commission_known = profile["commission_known"]
            commission_source = profile["commission_source"]
            swap_long = profile["swap_long"]
            swap_short = profile["swap_short"]
            swap_mode = profile["swap_mode"]
            rollover_day = profile["swap_rollover3days"]
            server_timezone = profile["server_timezone"]
            margin_per_lot = profile["margin_per_lot"]
            margin_known = profile["margin_known"]
            if swap_mode is not None and not 0 <= int(swap_mode) <= 7:
                raise HTTPException(422,f"Invalid MT5 swap mode: {symbol}")
            if rollover_day is not None and not 0 <= int(rollover_day) <= 6:
                raise HTTPException(422,f"Invalid MT5 triple-swap weekday: {symbol}")
            if margin_per_lot < 0:
                raise HTTPException(422,f"Invalid margin per lot: {symbol}")
            if tick_value_loss<=0 or tick_value_profit<=0:
                raise HTTPException(422,f"Invalid account-currency tick values: {symbol}")
            await db.execute(text("""
                INSERT INTO account_symbol_valuations(
                    account_id,symbol,account_currency,tick_value,tick_value_profit,tick_value_loss,
                    commission_per_lot,commission_known,swap_long,swap_short,
                    swap_mode,swap_rollover3days,server_timezone,margin_per_lot,margin_known,
                    commission_source,source,updated_at
                ) VALUES (
                    CAST(:account_id AS UUID),:symbol,:currency,:tick_value,:tick_profit,:tick_loss,
                    :commission,:commission_known,:swap_long,:swap_short,
                    :swap_mode,:rollover_day,:server_timezone,:margin_per_lot,:margin_known,
                    :commission_source,'MT5',NOW()
                )
                ON CONFLICT(account_id,symbol) DO UPDATE SET
                    account_currency=EXCLUDED.account_currency,tick_value=EXCLUDED.tick_value,
                    tick_value_profit=EXCLUDED.tick_value_profit,tick_value_loss=EXCLUDED.tick_value_loss,
                    commission_per_lot=EXCLUDED.commission_per_lot,
                    commission_known=EXCLUDED.commission_known,swap_long=EXCLUDED.swap_long,
                    swap_short=EXCLUDED.swap_short,swap_mode=EXCLUDED.swap_mode,
                    swap_rollover3days=EXCLUDED.swap_rollover3days,
                    server_timezone=EXCLUDED.server_timezone,
                    margin_per_lot=EXCLUDED.margin_per_lot,margin_known=EXCLUDED.margin_known,
                    commission_source=EXCLUDED.commission_source,
                    source=EXCLUDED.source,updated_at=NOW()
            """),{
                "account_id":account_id,"symbol":symbol,"currency":account_currency,
                "tick_value":tick_value,"tick_profit":tick_value_profit,"tick_loss":tick_value_loss,
                "commission":commission_per_lot,"commission_known":commission_known,
                "swap_long":swap_long,"swap_short":swap_short,
                "swap_mode":swap_mode,"rollover_day":rollover_day,
                "server_timezone":server_timezone,"margin_per_lot":margin_per_lot,
                "margin_known":margin_known,"commission_source":commission_source,
            })
            count+=1

        await db.commit()
        return {"status": "success", "count": count}

    except HTTPException:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Specs sync failed: %s", exc)
        raise HTTPException(500, "Specs synchronization failed")


# =====================================================================
# 8. Commands Polling
# =====================================================================

@router.get("/commands")
async def get_pending_commands(
    limit: int = 10,
    ea_id: Optional[str] = None,
    account_number: Optional[int] = Query(default=None),
    broker: str = Query(min_length=1,max_length=128),
    server: str = Query(min_length=1,max_length=128),
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    جلب أوامر فتح صفقات جديدة.
    """
    _authorize(x_mt5_key)

    if not account_number or account_number <= 0:
        raise HTTPException(400, "account_number مطلوب")

    if not getattr(config,"enable_new_trade_commands",False):
        return []
    _,bk,sk=_identity_keys(broker,server)
    account=(await db.execute(text("""
        SELECT id FROM trading_accounts WHERE broker_key=:bk AND server_key=:sk
          AND account_number=:n AND (:ea='' OR ea_id=:ea) LIMIT 1
    """),{"bk":bk,"sk":sk,"n":account_number,"ea":ea_id or ""})).mappings().first()
    if not account: raise HTTPException(404,"Exact broker/server/account not found")
    try:
        repo=TradeRepository(db)
        commands=await repo.get_pending_commands(account_id=account["id"],
            ea_id=ea_id or "",
            limit=limit,
        )

        result = []
        for c in commands:
            created_epoch = None
            if c.created_at:
                try:
                    created_epoch = c.created_at.timestamp()
                except Exception:
                    created_epoch = None

            result.append({
                "id": str(c.id),
                "command_id": str(c.id),
                "account_id":str(c.account_id) if c.account_id else None,
                "account_number": c.account_number or 0,
                "ea_id": c.ea_id or "",
                "symbol": c.symbol,
                "order_type": c.order_type,
                "side": c.order_type,
                "volume": float(c.lot_size),
                "entry_price": float(c.entry_price or 0.0),
                "sl": float(c.stop_loss or 0.0),
                "tp": float(c.take_profit or 0.0),
                "status": c.status,
                "strategy_name": c.strategy_name or "",
                "signal_key": c.signal_key or "",
                "created_at": c.created_at.isoformat() if c.created_at else "",
                "created_epoch": created_epoch or 0,
                "expires_epoch": 0,
            })
        return result

    except Exception as exc:
        logger.exception("Get pending commands failed: %s", exc)
        raise HTTPException(500, "Failed to get commands")


# =====================================================================
# 9. Command ACK
# =====================================================================

@router.post("/commands/{command_id}/ack")
async def acknowledge_command(
    command_id: str,
    payload: CommandAck,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    تأكيد استلام أمر فتح صفقة.
    """
    _authorize(x_mt5_key)

    # A previously queued command must not be ACKed/executed after the
    # central new-trade safety gate has been switched off.
    if not getattr(config, "enable_new_trade_commands", False):
        raise HTTPException(
            status_code=423,
            detail="New trade commands are disabled by server safety control",
        )

    try:
        _,bk,sk=_identity_keys(payload.broker,payload.server)
        account=(await db.execute(text("""
            SELECT id FROM trading_accounts WHERE broker_key=:bk AND server_key=:sk
              AND account_number=:n AND ea_id=:ea LIMIT 1
        """),{"bk":bk,"sk":sk,"n":payload.account_number,"ea":payload.ea_id})).mappings().first()
        if not account: raise HTTPException(404,"Exact broker/server/account not found")
        row=(await db.execute(text("""
            UPDATE trade_commands SET status='processing',updated_at=NOW()
            WHERE id=CAST(:cmd_id AS UUID) AND account_id=CAST(:aid AS UUID)
              AND account_number=:n AND ea_id=:ea AND status='pending' RETURNING id
        """),{"cmd_id":command_id,"aid":str(account["id"]),
              "n":payload.account_number,"ea":payload.ea_id})).first()

        await db.commit()

        if not row:
            raise HTTPException(
                404,
                "Command not found or already processed",
            )

        return {"status": "success", "command_id": command_id}

    except HTTPException:
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Ack failed: %s", exc)
        raise HTTPException(500, "Ack failed")


# =====================================================================
# 10. Command Report
# =====================================================================

@router.post("/commands/{command_id}/report")
async def report_execution_single(
    command_id: str,
    report: CommandReport,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    تقرير تنفيذ أمر فتح صفقة.
    """
    _authorize(x_mt5_key)

    try:
        _,bk,sk=_identity_keys(report.broker,report.server)
        account=(await db.execute(text("""
            SELECT id FROM trading_accounts WHERE broker_key=:bk AND server_key=:sk
              AND account_number=:n AND ea_id=:ea LIMIT 1
        """),{"bk":bk,"sk":sk,"n":report.account_number,"ea":report.ea_id or ""})).mappings().first()
        identity=(await db.execute(text("""
            SELECT account_id,account_number,ea_id FROM trade_commands WHERE id=CAST(:id AS UUID)
        """),{"id":command_id})).mappings().first()
        if (account is None or identity is None or str(identity["account_id"])!=str(account["id"])
            or identity["account_number"]!=report.account_number
            or (identity["ea_id"] or "")!=(report.ea_id or "")):
            raise HTTPException(404, "Command not found for this EA/account")

        repo = TradeRepository(db)
        updated = await repo.update_command_result(
            command_id=command_id,
            status=report.status,
            mt5_ticket=report.mt5_ticket or None,
            mt5_order_ticket=report.mt5_order_ticket or None,
            mt5_deal_ticket=report.mt5_deal_ticket or None,
            fill_price=report.fill_price or None,
            executed_volume=report.executed_volume or None,
            mt5_retcode=report.mt5_retcode or None,
            error_message=report.error_message or None,
        )

        if updated is None:
            raise HTTPException(404, "Command not found")

        return {"status": "success", "command_id": command_id}

    except HTTPException:
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Report execution failed: %s", exc)
        raise HTTPException(500, "Report execution failed")


# =====================================================================
# 11. Batch Reports
# =====================================================================

@router.post("/reports")
async def report_execution(
    reports: List[schemas.CommandReportRequest],
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    _authorize(x_mt5_key)
    try:
        repo = TradeRepository(db)
        for rep in reports:
            cmd_id = getattr(rep, "command_id", None)
            if not cmd_id:
                continue
            if rep.account_id is None:
                raise HTTPException(422, "account_id is required for batch command reports")
            owner=(await db.execute(text("""
                SELECT account_id FROM trade_commands WHERE id=CAST(:id AS UUID)
            """),{"id":str(cmd_id)})).scalar_one_or_none()
            if owner is None or str(owner)!=str(rep.account_id):
                raise HTTPException(404, "Command not found for this account")
            await repo.update_command_result(
                command_id=str(cmd_id),
                status=rep.status,
                mt5_ticket=rep.mt5_ticket,
                mt5_order_ticket=rep.mt5_order_ticket,
                mt5_deal_ticket=rep.mt5_deal_ticket,
                fill_price=rep.fill_price,
                error_message=rep.error_message or "",
            )
        return {"status": "success", "count": len(reports)}

    except HTTPException:
        await db.rollback()
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Batch report failed: %s", exc)
        raise HTTPException(500, "Report execution failed")


# =====================================================================
# 12. Position Management Commands
# =====================================================================

@router.get("/position-commands")
async def get_pending_position_commands(
    limit: int = 10,
    ea_id: Optional[str] = None,
    account_number: Optional[int] = Query(default=None),
    broker: str = Query(min_length=1,max_length=128),
    server: str = Query(min_length=1,max_length=128),
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    جلب أوامر إدارة الصفقات المعلقة.
    """
    _authorize(x_mt5_key)

    if not account_number or account_number <= 0:
        raise HTTPException(400, "account_number مطلوب")

    _,bk,sk=_identity_keys(broker,server)
    account=(await db.execute(text("""
        SELECT id FROM trading_accounts WHERE broker_key=:bk AND server_key=:sk
          AND account_number=:n AND (:ea='' OR ea_id=:ea) LIMIT 1
    """),{"bk":bk,"sk":sk,"n":account_number,"ea":ea_id or ""})).mappings().first()
    if not account: raise HTTPException(404,"Exact broker/server/account not found")
    try:
        repo=PositionCommandRepository(db)
        commands=await repo.get_pending_commands(account_id=account["id"],
            ea_id=ea_id or "",
            limit=limit,
        )

        result = []
        for c in commands:
            created_epoch = None
            if c.created_at:
                try:
                    created_epoch = c.created_at.timestamp()
                except Exception:
                    created_epoch = None

            expires_epoch = None
            if c.expires_at:
                try:
                    expires_epoch = c.expires_at.timestamp()
                except Exception:
                    expires_epoch = None

            result.append({
                "id": str(c.id),
                "command_id": str(c.id),
                "account_number": c.account_number,
                "ea_id": c.ea_id or "",
                "position_ticket": c.position_ticket,
                "position_identifier": c.position_identifier,
                "symbol": c.symbol,
                "action": c.action,
                "new_sl": float(c.new_sl) if c.new_sl is not None else None,
                "new_tp": float(c.new_tp) if c.new_tp is not None else None,
                "close_volume": float(c.close_volume) if c.close_volume is not None else None,
                "reason": c.reason or "",
                "status": c.status,
                "created_at": c.created_at.isoformat() if c.created_at else "",
                "created_epoch": created_epoch,
                "expires_at": c.expires_at.isoformat() if c.expires_at else None,
                "expires_epoch": expires_epoch,
            })
        return result

    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Get position commands failed: %s", exc)
        raise HTTPException(500, "Failed to get position commands")


@router.post("/position-commands/{command_id}/ack")
async def acknowledge_position_command(
    command_id: str,
    payload: PositionCommandAck,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    تأكيد استلام أمر إدارة صفقة.
    """
    _authorize(x_mt5_key)

    try:
        repo = PositionCommandRepository(db)
        existing = await repo.get_command_by_id(command_id)
        if (
            existing is None
            or existing.account_number != payload.account_number
            or str(existing.account_id)!=str((await db.execute(text("""
                SELECT id FROM trading_accounts WHERE broker_key=:bk AND server_key=:sk
                  AND account_number=:n AND ea_id=:ea LIMIT 1
            """),{"bk":_identity_keys(payload.broker,payload.server)[1],
                  "sk":_identity_keys(payload.broker,payload.server)[2],
                  "n":payload.account_number,"ea":payload.ea_id})).scalar_one_or_none())
            or (existing.ea_id or "") != payload.ea_id
        ):
            raise HTTPException(404, "Position command not found for this EA/account")
        cmd = await repo.claim_command(command_id)

        if cmd is None:
            raise HTTPException(
                404,
                "Position command not found or already claimed",
            )

        return {"status": "success", "command_id": command_id}

    except HTTPException:
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Position command ack failed: %s", exc)
        raise HTTPException(500, "Position command ack failed")


@router.post("/position-commands/{command_id}/report")
async def report_position_command(
    command_id: str,
    report: PositionCommandReport,
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """
    تقرير تنفيذ أمر إدارة صفقة.
    """
    _authorize(x_mt5_key)

    try:
        repo = PositionCommandRepository(db)
        existing = await repo.get_command_by_id(command_id)
        if (
            existing is None
            or existing.account_number != report.account_number
            or str(existing.account_id)!=str((await db.execute(text("""
                SELECT id FROM trading_accounts WHERE broker_key=:bk AND server_key=:sk
                  AND account_number=:n AND ea_id=:ea LIMIT 1
            """),{"bk":_identity_keys(report.broker,report.server)[1],
                  "sk":_identity_keys(report.broker,report.server)[2],
                  "n":report.account_number,"ea":report.ea_id or ""})).scalar_one_or_none())
            or (existing.ea_id or "") != (report.ea_id or "")
        ):
            raise HTTPException(404, "Position command not found for this EA/account")
        updated = await repo.update_command_result(
            command_id=command_id,
            status=report.status,
            mt5_retcode=report.mt5_retcode,
            error_message=report.error_message,
            executed_sl=report.executed_sl,
            executed_tp=report.executed_tp,
            executed_volume=report.executed_volume,
        )

        if updated is None:
            raise HTTPException(404, "Position command not found")

        return {"status": "success", "command_id": command_id}

    except HTTPException:
        raise
    except Exception as exc:
        await db.rollback()
        logger.exception("Position command report failed: %s", exc)
        raise HTTPException(500, "Position command report failed")


# =====================================================================
# Broker connection profile — Flutter read model
# =====================================================================

@router.get("/connection/profile")
async def get_broker_connection_profile(
    account_number: int = Query(gt=0),
    broker: str = Query(min_length=1, max_length=128),
    server: str = Query(min_length=1, max_length=128),
    x_mt5_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Return sanitized account identity and live broker-contract readiness.

    This is a read model for the Flutter connection wizard. It deliberately
    excludes credentials and never fabricates missing symbol or cost values.
    """
    _authorize(x_mt5_key)
    _, broker_key, server_key = _identity_keys(broker, server)
    account = (await db.execute(text("""
        SELECT id, account_number, broker_name, broker_key, server, server_key,
               currency, leverage, is_connected, is_active, is_trade_allowed,
               ea_id, ea_version, balance, equity, last_sync, last_heartbeat
        FROM trading_accounts
        WHERE broker_key=:broker_key AND server_key=:server_key
          AND account_number=:account_number
        LIMIT 1
    """), {
        "broker_key": broker_key, "server_key": server_key,
        "account_number": account_number,
    })).mappings().first()
    if not account:
        raise HTTPException(404, "Broker account is not registered; synchronize MT5 account first")

    rows = (await db.execute(text("""
        SELECT ss.symbol, ss.base_symbol, ss.digits, ss.point, ss.tick_size,
               ss.volume_min, ss.volume_max, ss.volume_step, ss.contract_size,
               ss.profit_currency, ss.margin_currency, ss.calculation_mode,
               ss.stops_level_points, ss.freeze_level_points, ss.updated_at AS spec_updated_at,
               av.account_currency, av.tick_value, av.tick_value_profit, av.tick_value_loss,
               av.commission_per_lot, av.commission_known, av.commission_source,
               av.commission_basis, av.commission_sample_positions,
               av.swap_long, av.swap_short, av.swap_mode, av.swap_rollover3days,
               av.server_timezone, av.margin_per_lot, av.margin_known,
               av.updated_at AS valuation_updated_at
        FROM symbol_specs ss
        LEFT JOIN account_symbol_valuations av
          ON av.account_id=CAST(:account_id AS UUID) AND av.symbol=ss.symbol
        WHERE ss.broker_key=:broker_key AND ss.server_key=:server_key
        ORDER BY ss.symbol
    """), {
        "account_id": str(account["id"]), "broker_key": broker_key,
        "server_key": server_key,
    })).mappings().all()

    symbols = []
    for row in rows:
        blockers = []
        structural = all(row.get(k) is not None and float(row[k]) > 0
                         for k in ("point", "tick_size", "volume_min", "volume_max",
                                   "volume_step", "contract_size"))
        valuation = (
            bool(row.get("account_currency"))
            and str(row.get("account_currency") or "").upper()
                == str(account.get("currency") or "").upper()
            and row.get("tick_value_loss") is not None
            and float(row.get("tick_value_loss") or 0) > 0
            and row.get("tick_value_profit") is not None
            and float(row.get("tick_value_profit") or 0) > 0
        )
        if not structural:
            blockers.append("BROKER_SYMBOL_SPEC_INCOMPLETE")
        if not valuation:
            blockers.append("ACCOUNT_CURRENCY_VALUATION_MISSING_OR_MISMATCHED")
        if row.get("commission_known") is not True:
            blockers.append("COMMISSION_PROFILE_UNVERIFIED")
        if row.get("margin_known") is not True:
            blockers.append("MARGIN_PROFILE_UNVERIFIED")
        symbols.append({
            "symbol": row["symbol"],
            "base_symbol": row["base_symbol"],
            "specifications": {
                "digits": row["digits"], "point": row["point"],
                "tick_size": row["tick_size"], "volume_min": row["volume_min"],
                "volume_max": row["volume_max"], "volume_step": row["volume_step"],
                "contract_size": row["contract_size"],
                "profit_currency": row["profit_currency"],
                "margin_currency": row["margin_currency"],
                "calculation_mode": row["calculation_mode"],
                "stops_level_points": row["stops_level_points"],
                "freeze_level_points": row["freeze_level_points"],
            },
            "valuation": {
                "account_currency": row["account_currency"],
                "tick_value": row["tick_value"],
                "tick_value_profit": row["tick_value_profit"],
                "tick_value_loss": row["tick_value_loss"],
            },
            "costs": {
                "commission_per_lot": row["commission_per_lot"],
                "commission_known": bool(row["commission_known"]),
                "commission_source": row["commission_source"],
                "commission_basis": row["commission_basis"],
                "commission_sample_positions": row["commission_sample_positions"],
                "swap_long": row["swap_long"], "swap_short": row["swap_short"],
                "swap_mode": row["swap_mode"],
                "swap_rollover3days": row["swap_rollover3days"],
                "server_timezone": row["server_timezone"],
                "margin_per_lot": row["margin_per_lot"],
                "margin_known": bool(row["margin_known"]),
            },
            "updated_at": {
                "specifications": row["spec_updated_at"],
                "valuation": row["valuation_updated_at"],
            },
            "live_trade_ready": not blockers,
            "blockers": blockers,
        })

    account_ready = bool(account["is_connected"] and account["is_active"]
                         and account["is_trade_allowed"] and account["currency"])
    return {
        "status": "success",
        "account": {
            "account_id": str(account["id"]),
            "account_number": account["account_number"],
            "broker": account["broker_name"],
            "broker_key": account["broker_key"],
            "server": account["server"],
            "server_key": account["server_key"],
            "currency": account["currency"],
            "leverage": account["leverage"],
            "connected": bool(account["is_connected"]),
            "active": bool(account["is_active"]),
            "trade_allowed": bool(account["is_trade_allowed"]),
            "ea_id": account["ea_id"],
            "ea_version": account["ea_version"],
            "balance": account["balance"],
            "equity": account["equity"],
            "last_sync": account["last_sync"],
            "last_heartbeat": account["last_heartbeat"],
            "connection_ready": account_ready,
        },
        "symbols": symbols,
        "summary": {
            "symbols_discovered": len(symbols),
            "symbols_ready": sum(1 for item in symbols if item["live_trade_ready"]),
            "symbols_blocked": sum(1 for item in symbols if not item["live_trade_ready"]),
            "trading_ready": account_ready and bool(symbols)
                and all(item["live_trade_ready"] for item in symbols),
        },
        "security": {
            "credentials_returned": False,
            "note": "MT5 passwords must remain inside the MetaTrader terminal; never send them to this API.",
        },
    }
