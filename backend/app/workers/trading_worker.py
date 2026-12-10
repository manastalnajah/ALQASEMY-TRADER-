# ============================================================
# app/workers/trading_worker.py
# النسخة: 2.2.0
# ------------------------------------------------------------
# التغييرات عن 2.1.0:
# - ✅ إصلاح حرج: تمرير balance, equity, tick_size, tick_value
#   إلى market_data (كانت مفقودة → "Balance not found")
# - ✅ تحديث استعلام active_accounts لجلب balance و equity
# ============================================================

import asyncio
import math

import pandas as pd
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from database import AsyncSessionLocal
from app.config import config
from app.indicators.moving_average import calculate_sma
from app.indicators.rsi import calculate_rsi
from app.indicators.atr import calculate_atr
from app.services.strategy_evaluator import evaluate_and_execute_strategy
from app.services.portfolio_construction import construct_account_portfolio
from app.services.broker_contracts import load_contract_spec, build_feed_key
from app.logging.logger import system_logger
from app.api.v1.bot_router import is_bot_running


# أنواع القرارات المقبولة (بما فيها أوامر STOP)
VALID_DECISIONS = {
    "BUY", "SELL",
    "BUY_LIMIT", "SELL_LIMIT",
    "BUY_STOP", "SELL_STOP",
}

# مفتاح advisory lock لمنع تشغيل دورتين متزامنتين
WORKER_LOCK_KEY = "ALQASEMY:TRADING_WORKER"


def _get_last_val(data) -> float:
    """
    🛡️ دالة دفاعية لاستخراج القيمة الأخيرة من أي نوع بيانات
    (Pandas Series, List, Float)
    """
    if data is None:
        return 0.0
    if hasattr(data, "iloc"):
        val = data.iloc[-1]
        return float(val)
    if isinstance(data, (list, tuple)) and len(data) > 0:
        return float(data[-1])
    return float(data)


async def _load_candles(
    db: AsyncSession,
    symbol: str,
    timeframe: str,
    limit: int,
    feed_key: str,
):
    """تحميل آخر N شمعة من قاعدة البيانات."""
    rows = (await db.execute(text("""
        SELECT open_time, open, high, low, close, volume
        FROM candles
        WHERE feed_key = :feed_key
          AND symbol_name = :symbol
          AND timeframe = :timeframe
          AND is_closed = true
        ORDER BY open_time DESC
        LIMIT :limit
    """), {
        "feed_key": feed_key,
        "symbol": symbol,
        "timeframe": timeframe,
        "limit": limit,
    })).mappings().all()
    return list(reversed(rows))


async def _existing_portfolio_risk(db: AsyncSession, account_id: str, equity: float):
    """Value current open-position stop risk in the account currency."""
    # Include open positions and queued/live pending orders. Ignoring pending
    # orders would understate the account's committed stop risk.
    queries = [
        """
            SELECT symbol, position_type AS side, volume, open_price AS entry, sl AS stop
            FROM open_positions
            WHERE account_id = CAST(:account_id AS UUID)
        """,
        """
            SELECT symbol, side, volume, price_open AS entry, stop_loss AS stop
            FROM pending_orders
            WHERE account_id = CAST(:account_id AS UUID)
        """,
        """
            SELECT symbol, order_type AS side, lot_size AS volume,
                   entry_price AS entry, stop_loss AS stop
            FROM trade_commands
            WHERE account_id = CAST(:account_id AS UUID)
              AND (
                  status IN ('pending', 'processing', 'execution_unknown')
                  OR (status IN ('placed', 'partial') AND updated_at >= NOW() - INTERVAL '60 seconds')
              )
        """,
    ]
    rows = []
    for query in queries:
        rows.extend((await db.execute(text(query), {
            "account_id": account_id,
        })).mappings().all())

    exposures = []
    unknown = False
    for row in rows:
        symbol = str(row.get("symbol") or "").upper()
        side_value = str(row.get("side") or "").upper()
        direction = "BUY" if side_value in {"0", "BUY", "BUY_LIMIT", "BUY_STOP"} else (
            "SELL" if side_value in {"1", "SELL", "SELL_LIMIT", "SELL_STOP"} else ""
        )
        try:
            entry = float(row.get("entry") or 0)
            stop = float(row.get("stop") or 0)
            volume = float(row.get("volume") or 0)
        except (TypeError, ValueError, OverflowError):
            unknown = True
            continue
        if (not symbol or not direction
                or not all(math.isfinite(v) for v in (entry, stop, volume, equity))
                or entry <= 0 or stop <= 0 or volume <= 0 or equity <= 0
                or (direction == "BUY" and stop >= entry)
                or (direction == "SELL" and stop <= entry)):
            unknown = True
            continue
        try:
            spec = await load_contract_spec(db, symbol, account_id=account_id)
            tick_size = float(spec.tick_size)
            tick_value = float(spec.tick_value_loss or spec.tick_value)
            commission = float(spec.commission_per_lot or 0.0)
            if (not spec.commission_known
                    or not all(math.isfinite(v) for v in (tick_size, tick_value, commission))
                    or tick_size <= 0 or tick_value <= 0 or commission < 0):
                raise ValueError("invalid or unverified position valuation")
            risk_cash = (abs(entry - stop) / tick_size * tick_value + commission) * volume
            risk_pct = risk_cash / equity * 100.0
            if not math.isfinite(risk_pct) or risk_pct < 0:
                raise ValueError("invalid position risk")
            exposures.append({
                "symbol": symbol, "direction": direction,
                "risk_pct": risk_pct,
            })
        except (ValueError, TypeError, ArithmeticError):
            unknown = True
    return exposures, unknown


def _ma_context(
    candles,
    fast_period: int = 10,
    slow_period: int = 50,
):
    """سياق المتوسطات المتحركة على إطار زمني واحد."""
    closes = [float(r["close"]) for r in candles]
    if len(closes) < slow_period + 1:
        return None

    fast = calculate_sma(closes, fast_period)
    slow = calculate_sma(closes, slow_period)

    if fast is None or slow is None:
        return None

    fast_val = _get_last_val(fast)
    slow_val = _get_last_val(slow)
    close_val = float(closes[-1])

    return {
        "fast_ma": fast_val,
        "slow_ma": slow_val,
        "close": close_val,
        "bullish": fast_val > slow_val and close_val > slow_val,
        "bearish": fast_val < slow_val and close_val < slow_val,
    }


async def _analyze_symbol_feed(
    db: AsyncSession,
    symbol: str,
    active_accounts: list,
    broker_key: str,
    server_key: str,
    feed_key: str,
    candidates_by_account: dict,
):
    """
    تحليل رمز واحد وتجميع المرشحين لكل حساب قبل بناء المحفظة.

    - يتم تقييم السوق (الشموع والمؤشرات) مرة واحدة.
    - لكل حساب، تُحسب اللوت بحسب رصيده.
    """
    # --------------------------------------------------------
    # 1. تحميل الشموع لثلاثة أطر زمنية
    # --------------------------------------------------------
    direction_candles = await _load_candles(
        db, symbol,
        config.direction_timeframe,
        config.direction_candle_limit,
        feed_key,
    )
    confirmation_candles = await _load_candles(
        db, symbol,
        config.confirmation_timeframe,
        config.confirmation_candle_limit,
        feed_key,
    )
    entry_candles = await _load_candles(
        db, symbol,
        config.entry_timeframe,
        config.entry_candle_limit,
        feed_key,
    )

    if (
        len(direction_candles) < config.min_candles_required
        or len(confirmation_candles) < config.min_candles_required
        or len(entry_candles) < config.min_candles_required
    ):
        return

    # --------------------------------------------------------
    # 2. سياق الاتجاه (Direction + Confirmation)
    # --------------------------------------------------------
    direction = _ma_context(direction_candles)
    confirmation = _ma_context(confirmation_candles)

    if not direction or not confirmation:
        return

    if direction["bullish"] and confirmation["bullish"]:
        market_bias = "BUY"
    elif direction["bearish"] and confirmation["bearish"]:
        market_bias = "SELL"
    else:
        market_bias = "NEUTRAL"

    # --------------------------------------------------------
    # 3. مؤشرات الدخول
    # --------------------------------------------------------
    closes = [float(r["close"]) for r in entry_candles]
    highs = [float(r["high"]) for r in entry_candles]
    lows = [float(r["low"]) for r in entry_candles]

    if any(v <= 0 for v in closes):
        return

    fast = calculate_sma(closes, 10)
    slow = calculate_sma(closes, 50)
    fast_prev = calculate_sma(closes[:-1], 10)
    slow_prev = calculate_sma(closes[:-1], 50)

    rsi = calculate_rsi(closes, 14)
    rsi_prev = calculate_rsi(closes[:-1], 14)

    # ATR يحتاج DataFrame
    df_for_atr = pd.DataFrame({
        "high": highs,
        "low": lows,
        "close": closes,
    })
    atr = calculate_atr(df_for_atr, config.atr_period)

    ma14 = calculate_sma(closes, 14)
    ma14_prev = calculate_sma(closes[:-1], 14)

    if (
        fast is None
        or slow is None
        or rsi is None
        or atr is None
        or ma14 is None
    ):
        return

    latest = entry_candles[-1]

    # --------------------------------------------------------
    # 4. Build feed-level signals; contract valuation is account-specific.
    # --------------------------------------------------------
    market = {
        "symbol": symbol,
        "broker_key": broker_key,
        "server_key": server_key,
        "feed_key": feed_key,
        "timeframe": config.entry_timeframe,
        "direction_timeframe": config.direction_timeframe,
        "confirmation_timeframe": config.confirmation_timeframe,
        "entry_timeframe": config.entry_timeframe,
        "market_bias": market_bias,
        "h1_bullish": direction["bullish"] if config.direction_timeframe == "H1" else None,
        "h1_bearish": direction["bearish"] if config.direction_timeframe == "H1" else None,
        "higher_tf_bullish": direction["bullish"],
        "higher_tf_bearish": direction["bearish"],
        "confirmation_bullish": confirmation["bullish"],
        "confirmation_bearish": confirmation["bearish"],
        "direction_close": direction["close"],
        "confirmation_close": confirmation["close"],
        "open_time": str(latest["open_time"]),
        "candle_key": str(latest["open_time"]),
        "open": float(latest["open"]),
        "high": float(latest["high"]),
        "low": float(latest["low"]),
        "close": float(latest["close"]),
        "price": float(latest["close"]),
        "fast_ma": _get_last_val(fast),
        "slow_ma": _get_last_val(slow),
        "fast_ma_prev": _get_last_val(fast_prev),
        "slow_ma_prev": _get_last_val(slow_prev),
        "rsi": _get_last_val(rsi),
        "rsi_prev": _get_last_val(rsi_prev),
        "atr": _get_last_val(atr),
        "ma_14": _get_last_val(ma14),
        "ma_14_prev": _get_last_val(ma14_prev),
    }

    # --------------------------------------------------------
    # 6. لكل حساب نشط
    # --------------------------------------------------------
    for account in active_accounts:
        account_id = str(account["id"])
        try:
            spec = await load_contract_spec(db, symbol, account_id=account_id)
        except ValueError as exc:
            system_logger.warning("🛑 %s account %s: contract valuation unavailable: %s",
                                  symbol, account_id, exc)
            continue
        market_for_account = market.copy()
        market_for_account.update({
            "point":float(spec.point),"tick_size":float(spec.tick_size),
            "tick_value":float(spec.tick_value_loss or spec.tick_value),
            "tick_value_loss":spec.tick_value_loss,"tick_value_profit":spec.tick_value_profit,
            "account_currency":spec.account_currency,"digits":int(spec.digits),
            "contract_size":float(spec.contract_size),"volume_min":float(spec.volume_min),
            "volume_max":float(spec.volume_max),"volume_step":float(spec.volume_step),
            "max_symbol_exposure_lots":float(config.max_symbol_exposure_lots),
            "stops_level_points":int(spec.stops_level_points),
            "freeze_level_points":int(spec.freeze_level_points),
            "profit_currency":spec.profit_currency,"margin_currency":spec.margin_currency,
            "commission_per_lot":float(spec.commission_per_lot or 0),
            "commission_known":bool(spec.commission_known),
            "swap_long":float(spec.swap_long or 0),"swap_short":float(spec.swap_short or 0),
        })
        market_for_account["ea_id"] = str(account["ea_id"] or "")
        market_for_account["account_id"] = account_id
        market_for_account["account_number"] = int(account["account_number"])

        # ✅ جديد: رأس المال لكل حساب
        market_for_account["balance"] = float(account.get("balance") or 0.0)
        market_for_account["equity"] = float(account.get("equity") or 0.0)
        market_for_account["currency"] = str(account.get("currency") or "")

        quote = (await db.execute(text("""
            SELECT bid, ask, quote_time
            FROM market_quotes
            WHERE account_id = CAST(:account_id AS UUID)
              AND symbol = :symbol
              AND quote_time >= NOW() - INTERVAL '15 seconds'
            ORDER BY quote_time DESC
            LIMIT 1
        """), {
            "account_id": str(account["id"]),
            "symbol": symbol,
        })).mappings().first()
        if not quote or float(spec.point) <= 0:
            system_logger.warning(
                "🛑 %s account %s: missing/stale live quote; consensus entry blocked",
                symbol, account["account_number"],
            )
            continue
        bid, ask = float(quote["bid"]), float(quote["ask"])
        if bid <= 0 or ask < bid:
            continue
        market_for_account["bid"] = bid
        market_for_account["ask"] = ask
        market_for_account["spread_points"] = (ask - bid) / float(spec.point)

        account_id = str(account["id"])

        result = await evaluate_and_execute_strategy(
            db,
            account_id,
            "",
            market_for_account,
            execute=False,
        )
        if result.get("status") == "candidate" and result.get("decision") in {"BUY", "SELL"}:
            candidates_by_account.setdefault(account_id, []).append({
                **result,
                "market_data": market_for_account,
            })

        if result.get("decision") in VALID_DECISIONS:
            system_logger.info(
                "🎯 Account %s | MTF %s H1=%s M15=%s M5=%s -> %s",
                account["account_number"],
                symbol,
                market_bias,
                confirmation["bullish"] and "BUY" or (
                    confirmation["bearish"] and "SELL" or "NEUTRAL"
                ),
                config.entry_timeframe,
                result,
            )


async def analyze_symbol(
    db: AsyncSession,
    symbol: str,
    active_accounts: list,
    candidates_by_account: dict,
):
    """Run independent market analysis per broker/server feed."""
    groups = {}
    for account in active_accounts:
        broker_key = str(account.get("broker_key") or "")
        server_key = str(account.get("server_key") or "")
        if not broker_key or not server_key:
            system_logger.warning("Skipping account %s: broker/server identity missing",
                                  account.get("account_number"))
            continue
        feed_key = build_feed_key("mt5", broker_key, server_key)
        groups.setdefault((broker_key,server_key,feed_key),[]).append(account)
    for (broker_key,server_key,feed_key),accounts in groups.items():
        await _analyze_symbol_feed(
            db, symbol, accounts, broker_key, server_key, feed_key, candidates_by_account
        )


async def run_cycle():
    """
    دورة واحدة من التداول:
    1. التحقق من حالة البوت.
    2. الحصول على advisory lock.
    3. جلب الحسابات النشطة.
    4. تحليل كل رمز.
    5. تحرير القفل.
    """
    async with AsyncSessionLocal() as db:
        lock_acquired = False
        try:
            # --------------------------------------------------
            # 1. التحقق من حالة البوت
            # --------------------------------------------------
            bot_running = await is_bot_running(db)
            if not bot_running:
                return

            # --------------------------------------------------
            # 2. advisory lock
            # --------------------------------------------------
            acquired = (await db.execute(text(
                "SELECT pg_try_advisory_lock(hashtext(:key))"
            ), {"key": WORKER_LOCK_KEY})).scalar()

            if not acquired:
                return

            lock_acquired = True

            # --------------------------------------------------
            # 3. جلب الحسابات النشطة
            # ✅ جلب balance و equity و currency
            # --------------------------------------------------
            active_accounts = (await db.execute(text("""
                SELECT id, account_number, ea_id, broker_key, server_key,
                       balance, equity, currency
                FROM trading_accounts
                WHERE is_connected = true
                  AND is_active = true
                  AND is_trade_allowed = true
            """))).mappings().all()

            if not active_accounts:
                return

            # --------------------------------------------------
            # 4. Analyse every symbol first. No opening order is submitted until
            # the account-wide candidate set has been assembled.
            candidates_by_account = {}
            for symbol in config.symbols:
                try:
                    await analyze_symbol(db, symbol, active_accounts, candidates_by_account)
                except Exception as sym_exc:
                    system_logger.exception(
                        "Symbol analysis failed for %s: %s",
                        symbol, sym_exc,
                    )

            # 5. Construct one risk-bounded portfolio per account across all symbols.
            for account in active_accounts:
                account_id = str(account["id"])
                candidates = candidates_by_account.get(account_id, [])
                if not candidates:
                    continue
                open_count = int((await db.execute(text("""
                    SELECT COUNT(*) FROM open_positions
                    WHERE account_id = CAST(:account_id AS UUID)
                """), {"account_id": account_id})).scalar() or 0)
                pending_count = int((await db.execute(text("""
                    SELECT COUNT(*) FROM trade_commands
                    WHERE account_id = CAST(:account_id AS UUID)
                      AND status IN ('pending', 'processing')
                """), {"account_id": account_id})).scalar() or 0)
                live_pending_count = int((await db.execute(text("""
                    SELECT COUNT(*) FROM pending_orders
                    WHERE account_id = CAST(:account_id AS UUID)
                """), {"account_id": account_id})).scalar() or 0)
                open_capacity = max(
                    0, int(config.max_open_positions) - open_count - pending_count - live_pending_count
                )
                pending_capacity = max(
                    0, int(config.max_pending_orders) - pending_count - live_pending_count
                )
                capacity = min(open_capacity, pending_capacity)
                existing_exposures, existing_risk_unknown = await _existing_portfolio_risk(
                    db, account_id, float(account.get("equity") or account.get("balance") or 0.0)
                )
                portfolio = construct_account_portfolio(
                    candidates,
                    risk_per_trade_pct=float(config.risk_per_trade_pct),
                    max_portfolio_risk_pct=float(config.max_portfolio_risk_pct),
                    max_currency_exposure_pct=float(config.max_currency_exposure_pct),
                    max_new_positions=capacity,
                    existing_positions=existing_exposures,
                    existing_risk_unknown=existing_risk_unknown,
                )
                system_logger.info(
                    "ACCOUNT PORTFOLIO [%s] accepted=%s rejected=%s risk=%.3f%% currencies=%s",
                    account.get("account_number"), len(portfolio["accepted"]),
                    len(portfolio["rejected"]), portfolio.get("total_planned_risk_pct", 0.0),
                    portfolio.get("currency_exposure_pct", {}),
                )
                for candidate in portfolio["accepted"]:
                    market_data = candidate["market_data"]
                    result = await evaluate_and_execute_strategy(
                        db, account_id, "", market_data, execute=True
                    )
                    system_logger.info(
                        "PORTFOLIO EXECUTION [%s] %s -> %s",
                        account.get("account_number"), market_data.get("symbol"), result,
                    )

            await db.commit()

        except Exception as exc:
            await db.rollback()
            system_logger.exception("Trading cycle failed: %s", exc)

        finally:
            # --------------------------------------------------
            # 5. تحرير advisory lock
            # --------------------------------------------------
            if lock_acquired:
                try:
                    await db.execute(text(
                        "SELECT pg_advisory_unlock(hashtext(:key))"
                    ), {"key": WORKER_LOCK_KEY})
                    await db.commit()
                except Exception as unlock_exc:
                    system_logger.warning(
                        "Failed to release advisory lock: %s",
                        unlock_exc,
                    )


async def start_background_worker():
    """
    حلقة لا نهائية تشغّل run_cycle كل N ثانية.
    """
    system_logger.info(
        "🚀 ALQASEMY hardened trading worker started | "
        "symbols=%s | H1=%s | M15=%s | Entry=%s",
        config.symbols,
        config.direction_timeframe,
        config.confirmation_timeframe,
        config.entry_timeframe,
    )

    while True:
        try:
            await run_cycle()
        except asyncio.CancelledError:
            system_logger.info("🛑 Trading worker stopped")
            raise
        except Exception as exc:
            system_logger.exception("Worker loop failure: %s", exc)

        await asyncio.sleep(max(1, config.worker_interval_seconds))
