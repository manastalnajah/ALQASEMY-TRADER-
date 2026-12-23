"""Cost-aware OHLC backtester with next-bar execution and conservative intrabar fills."""
from __future__ import annotations
from dataclasses import dataclass
from math import floor, isfinite
from typing import Mapping, Sequence

@dataclass(frozen=True)
class BacktestConfig:
    initial_balance: float = 10000.0
    risk_pct: float = 0.5
    tick_size: float = 0.00001
    tick_value: float = 1.0
    volume_min: float = 0.01
    volume_max: float = 100.0
    volume_step: float = 0.01
    max_volume: float = 1.0
    spread: float = 0.0
    slippage: float = 0.0
    commission_per_lot_round_turn: float = 0.0
    daily_loss_limit_pct: float = 3.0
    max_drawdown_pct: float = 10.0
    max_trades: int = 100000
    trade_cooldown_seconds: int = 300
    bar_interval_seconds: int = 300
    symbol: str = ""
    broker_key: str = ""
    server_key: str = ""
    feed_key: str = ""
    account_id: str = ""
    account_currency: str = ""
    commission_profile_known: bool = False
    contract_size: float = 0.0
    profit_currency: str = ""
    margin_currency: str = ""
    swap_long: float = 0.0
    swap_short: float = 0.0
    point: float = 0.0
    swap_mode: int | None = None
    swap_rollover3days: int | None = None
    server_timezone: str = ""
    margin_per_lot: float = 0.0
    margin_known: bool = False
    min_margin_level_pct: float = 0.0

@dataclass(frozen=True)
class BacktestResult:
    initial_balance: float
    final_balance: float
    net_profit: float
    total_return_pct: float
    trades: tuple[dict, ...]
    equity_curve: tuple[dict, ...]
    metrics: dict

def _valid(x):
    return isfinite(float(x)) and float(x) > 0

def _validate(c):
    if not all(_valid(x) for x in (
        c.initial_balance, c.risk_pct, c.tick_size, c.tick_value,
        c.volume_min, c.volume_max, c.volume_step, c.max_volume,
    )):
        raise ValueError("risk and contract values must be positive and finite")
    costs = (
        c.spread, c.slippage, c.commission_per_lot_round_turn,
        c.swap_long, c.swap_short, c.min_margin_level_pct,
    )
    if (not all(isfinite(float(value)) for value in costs)
            or c.volume_max < c.volume_min
            or min(c.spread, c.slippage, c.commission_per_lot_round_turn) < 0
            or c.max_trades <= 0
            or c.trade_cooldown_seconds < 0
            or c.bar_interval_seconds <= 0):
        raise ValueError("invalid or non-finite execution configuration")
    if not (0 < c.risk_pct <= 100):
        raise ValueError("risk_pct must be in (0, 100]")
    if (not isfinite(float(c.daily_loss_limit_pct))
            or not isfinite(float(c.max_drawdown_pct))
            or not (0 < c.daily_loss_limit_pct <= 100)
            or not (0 < c.max_drawdown_pct <= 100)):
        raise ValueError("daily loss and maximum drawdown limits must be finite and in (0, 100]")
    if c.margin_known and (not isfinite(c.margin_per_lot) or c.margin_per_lot <= 0):
        raise ValueError("known margin profile requires positive margin_per_lot")
    if c.min_margin_level_pct < 0:
        raise ValueError("min_margin_level_pct cannot be negative")
    if c.swap_long != 0 or c.swap_short != 0:
        if c.swap_mode not in (0, 3):
            raise ValueError("non-zero swap requires supported MT5 swap mode 0 or 3")
        if not c.server_timezone:
            raise ValueError("non-zero swap requires IANA broker server_timezone")
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo(c.server_timezone)
        except Exception as exc:
            raise ValueError("server_timezone must be a valid IANA timezone") from exc
        if c.swap_mode == 0 and (not isfinite(c.point) or c.point <= 0):
            raise ValueError("points-based swap requires broker point size")
        if c.swap_mode == 3 and not c.account_currency:
            raise ValueError("deposit-currency swap requires account currency")
        if c.swap_rollover3days is None or not 0 <= c.swap_rollover3days <= 6:
            raise ValueError("valid MT5 triple-swap weekday is required")

_QUOTE_FIELDS = (
    "bid_open", "bid_high", "bid_low", "bid_close",
    "ask_open", "ask_high", "ask_low", "ask_close",
)


def _bars(bars):
    if len(bars) < 2: raise ValueError("at least two OHLC bars are required")
    previous = None
    quote_presence = []
    for i,b in enumerate(bars):
        try: o,h,l,c = (float(b[k]) for k in ("open","high","low","close"))
        except (KeyError,TypeError,ValueError) as e: raise ValueError(f"invalid OHLC bar {i}") from e
        if not all(isfinite(x) and x > 0 for x in (o,h,l,c)) or h < max(o,c,l) or l > min(o,c,h):
            raise ValueError(f"inconsistent OHLC bar {i}")
        present = [b.get(key) is not None for key in _QUOTE_FIELDS]
        if any(present) and not all(present):
            raise ValueError(f"incomplete BID/ASK OHLC fields in bar {i}")
        quote_presence.append(all(present))
        if all(present):
            try:
                q = {key: float(b[key]) for key in _QUOTE_FIELDS}
            except (TypeError, ValueError) as e:
                raise ValueError(f"invalid BID/ASK OHLC bar {i}") from e
            if not all(isfinite(value) and value > 0 for value in q.values()):
                raise ValueError(f"non-positive or non-finite BID/ASK OHLC in bar {i}")
            for side in ("bid", "ask"):
                so, sh, sl, sc = (q[f"{side}_{part}"] for part in ("open","high","low","close"))
                if sh < max(so,sc,sl) or sl > min(so,sc,sh):
                    raise ValueError(f"inconsistent {side.upper()} OHLC range in bar {i}")
            if any(q[f"ask_{part}"] < q[f"bid_{part}"]
                   for part in ("open","high","low","close")):
                raise ValueError(f"ASK quote below BID quote in bar {i}")
        stamp=str(b.get("time",i))
        if previous is not None and stamp <= previous: raise ValueError("bars must be chronological with unique times")
        previous=stamp
    if any(quote_presence) and not all(quote_presence):
        raise ValueError("BID/ASK OHLC coverage must be complete across the backtest window")
    return all(quote_presence)

def _volume(equity, distance, c):
    cash=equity*c.risk_pct/100
    loss=(distance/c.tick_size)*c.tick_value + c.commission_per_lot_round_turn
    if not _valid(loss): return 0.0
    raw=min(cash/loss,c.volume_max,c.max_volume)
    v=floor((raw+1e-12)/c.volume_step)*c.volume_step
    return round(v,8) if v+1e-12 >= c.volume_min else 0.0

def _metrics(trades, curve, initial, final):
    pnl=[t["net_pnl"] for t in trades]
    wins=[x for x in pnl if x>0]; losses=[x for x in pnl if x<0]
    gp=sum(wins); gl=abs(sum(losses)); peak=initial; dd=0.0
    for p in curve:
        peak=max(peak,p["equity"])
        if peak>0: dd=max(dd,(peak-p["equity"])/peak*100)
    n=len(pnl)
    return {"trade_count":n,"win_rate_pct":len(wins)/n*100 if n else 0.0,
      "profit_factor":gp/gl if gl else (float("inf") if gp else 0.0),
      "expectancy":sum(pnl)/n if n else 0.0,"gross_profit":gp,"gross_loss":gl,
      "max_drawdown_pct":dd,"average_win":gp/len(wins) if wins else 0.0,
      "average_loss":sum(losses)/len(losses) if losses else 0.0,
      "largest_win":max(wins) if wins else 0.0,"largest_loss":min(losses) if losses else 0.0,
      "return_pct":(final/initial-1)*100}

def _utc_datetime(value):
    from datetime import datetime, timezone
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("backtest candle timestamps must be timezone-aware UTC")
    return parsed.astimezone(timezone.utc)


def _mark_to_market(pos, bar, config, has_bid_ask, half_spread):
    """Return close, adverse and favorable liquidation PnL including exit costs."""
    if has_bid_ask:
        if pos["direction"] == "BUY":
            close_price = float(bar["bid_close"])
            adverse_price = float(bar["bid_low"])
            favorable_price = float(bar["bid_high"])
        else:
            close_price = float(bar["ask_close"])
            adverse_price = float(bar["ask_high"])
            favorable_price = float(bar["ask_low"])
    elif pos["direction"] == "BUY":
        close_price = float(bar["close"]) - half_spread
        adverse_price = float(bar["low"]) - half_spread
        favorable_price = float(bar["high"]) - half_spread
    else:
        close_price = float(bar["close"]) + half_spread
        adverse_price = float(bar["high"]) + half_spread
        favorable_price = float(bar["low"]) + half_spread

    if pos["direction"] == "BUY":
        close_price -= config.slippage
        adverse_price -= config.slippage
        favorable_price -= config.slippage
        move = lambda price: price - float(pos["entry"])
    else:
        close_price += config.slippage
        adverse_price += config.slippage
        favorable_price += config.slippage
        move = lambda price: float(pos["entry"]) - price

    commission = config.commission_per_lot_round_turn * float(pos["volume"])
    def liquidation_pnl(price):
        return move(price) / config.tick_size * config.tick_value * float(pos["volume"]) - commission

    return (
        liquidation_pnl(close_price),
        liquidation_pnl(adverse_price),
        liquidation_pnl(favorable_price),
    )

def _swap_per_lot(c, direction):
    value = c.swap_long if direction == "BUY" else c.swap_short
    if c.swap_mode == 0:
        return value * c.point / c.tick_size * c.tick_value
    if c.swap_mode == 3:
        return value
    if value == 0:
        return 0.0
    raise ValueError(f"unsupported MT5 swap mode: {c.swap_mode}")

def _rollover_events(previous_utc, current_utc, timezone_name):
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(timezone_name)
    day = previous_utc.astimezone(zone).date()
    end_day = current_utc.astimezone(zone).date()
    events = []
    while day < end_day:
        events.append(day)
        day += timedelta(days=1)
    return events

def run_backtest(bars: Sequence[Mapping], signals: Sequence[Mapping|None], config: BacktestConfig|None=None) -> BacktestResult:
    """signals[i] is known after bar i closes; entry occurs at bar i+1 open.

    Equity and risk cutoffs are marked to executable bid/ask prices each bar.
    Intrabar adverse excursions trigger sticky daily-loss and drawdown halts.
    """
    c = config or BacktestConfig()
    _validate(c)
    has_bid_ask = _bars(bars)
    if len(signals) != len(bars):
        raise ValueError("signals length must equal bars length")

    equity = c.initial_balance
    trades = []
    curve = [{"time": str(bars[0].get("time", 0)), "equity": equity}]
    pos = None
    half = c.spread / 2.0
    day_key = None
    day_start_equity = equity
    last_marked_equity = equity
    high_water_equity = equity
    daily_halted = False
    max_drawdown_halted = False
    daily_halt_days = 0
    daily_loss_forced_closures = 0
    max_drawdown_forced_closures = 0
    max_observed_drawdown_pct = 0.0
    margin_used = 0.0
    max_margin_used = 0.0
    min_margin_level = float("inf")
    entry_gap_invalidations = 0
    previous_utc = None
    last_exit_bar_index = None

    for i, bar in enumerate(bars):
        stamp = str(bar.get("time", i))
        bar_utc = _utc_datetime(stamp) if ("T" in stamp or stamp.endswith("Z")) else None
        if c.server_timezone and bar_utc is not None:
            from zoneinfo import ZoneInfo
            current_day = bar_utc.astimezone(ZoneInfo(c.server_timezone)).date().isoformat()
        else:
            current_day = bar_utc.date().isoformat() if bar_utc is not None else (
                stamp[:10] if len(stamp) >= 10 and stamp[4:5] == "-" else "UNKNOWN"
            )

        if current_day != day_key:
            day_key = current_day
            day_start_equity = last_marked_equity
            daily_halted = False

        if pos is not None and bar_utc is not None and previous_utc is not None and c.swap_mode is not None:
            if c.swap_long != 0 or c.swap_short != 0:
                for rollover_day in _rollover_events(previous_utc, bar_utc, c.server_timezone):
                    multiplier = 3.0 if ((rollover_day.weekday() + 1) % 7) == c.swap_rollover3days else 1.0
                    charge = _swap_per_lot(c, pos["direction"]) * pos["volume"] * multiplier
                    pos["swap"] = pos.get("swap", 0.0) + charge
                    equity += charge

        # A signal created at bar i enters at bar i+1 open. Do not manage or
        # mark it against the signal bar that preceded its actual entry.
        if pos is not None and i >= int(pos["entry_bar_index"]):
            if has_bid_ask:
                if pos["direction"] == "BUY":
                    stop = float(bar["bid_low"]) <= pos["sl"]
                    target = float(bar["bid_high"]) >= pos["tp"]
                else:
                    stop = float(bar["ask_high"]) >= pos["sl"]
                    target = float(bar["ask_low"]) <= pos["tp"]
            elif pos["direction"] == "BUY":
                stop = float(bar["low"]) - half <= pos["sl"]
                target = float(bar["high"]) - half >= pos["tp"]
            else:
                stop = float(bar["high"]) + half >= pos["sl"]
                target = float(bar["low"]) + half <= pos["tp"]

            reason = level = None
            if stop:
                reason, level = "stop_loss", pos["sl"]
            elif target:
                reason, level = "take_profit", pos["tp"]
            elif i == len(bars) - 1:
                reason, level = "end_of_data", float(bar["close"])

            if reason:
                side = pos["direction"]
                if reason == "end_of_data":
                    if has_bid_ask:
                        fill = (
                            float(bar["bid_close"]) - c.slippage
                            if side == "BUY"
                            else float(bar["ask_close"]) + c.slippage
                        )
                    else:
                        fill = (
                            float(bar["close"]) - half - c.slippage
                            if side == "BUY"
                            else float(bar["close"]) + half + c.slippage
                        )
                elif reason == "stop_loss":
                    # A stop crossed by an opening gap fills at the worse open,
                    # not at the stale stop level.
                    if has_bid_ask:
                        executable_open = float(bar["bid_open"] if side == "BUY" else bar["ask_open"])
                    else:
                        executable_open = float(bar["open"]) - half if side == "BUY" else float(bar["open"]) + half
                    if (side == "BUY" and executable_open <= pos["sl"]):
                        fill = executable_open - c.slippage
                    elif (side == "SELL" and executable_open >= pos["sl"]):
                        fill = executable_open + c.slippage
                    else:
                        fill = level - c.slippage if side == "BUY" else level + c.slippage
                else:
                    # BID/ASK OHLC already includes spread; never charge it twice.
                    fill = level - c.slippage if side == "BUY" else level + c.slippage

                move = fill - pos["entry"] if side == "BUY" else pos["entry"] - fill
                gross = move / c.tick_size * c.tick_value * pos["volume"]
                commission = c.commission_per_lot_round_turn * pos["volume"]
                swap = float(pos.get("swap", 0.0))
                net = gross - commission + swap
                # Swap was posted to equity on each rollover; do not post twice.
                equity += gross - commission
                trades.append({
                    **pos, "exit_time": stamp, "exit_price": fill,
                    "exit_reason": reason, "gross_pnl": gross,
                    "commission": commission, "swap": swap,
                    "net_pnl": net, "equity_after": equity,
                })
                margin_used = max(0.0, margin_used - float(pos.get("margin_used", 0.0)))
                last_exit_bar_index = i
                pos = None

        # Mark the account at executable close and at the adverse/favorable
        # intrabar extremes. The adverse mark drives capital-protection halts;
        # the favorable mark updates the peak used for drawdown measurement.
        if pos is not None and i >= int(pos["entry_bar_index"]):
            close_pnl, adverse_pnl, favorable_pnl = _mark_to_market(
                pos, bar, c, has_bid_ask, half
            )
            close_marked_equity = equity + close_pnl
            adverse_equity = equity + adverse_pnl
            favorable_equity = equity + favorable_pnl
        else:
            close_marked_equity = adverse_equity = favorable_equity = equity

        high_water_equity = max(high_water_equity, close_marked_equity, favorable_equity)
        daily_loss_pct = (
            max(0.0, (day_start_equity - adverse_equity) / day_start_equity * 100.0)
            if day_start_equity > 0 else 100.0
        )
        drawdown_pct = (
            max(0.0, (high_water_equity - adverse_equity) / high_water_equity * 100.0)
            if high_water_equity > 0 else 100.0
        )
        max_observed_drawdown_pct = max(max_observed_drawdown_pct, drawdown_pct)

        if daily_loss_pct >= c.daily_loss_limit_pct and not daily_halted:
            daily_halted = True
            daily_halt_days += 1
        if drawdown_pct >= c.max_drawdown_pct:
            max_drawdown_halted = True

        # A floating-equity cutoff must liquidate the exposure that caused it.
        # Merely blocking the next entry leaves the losing position open and
        # allows drawdown to run far beyond the configured capital-protection cap.
        if pos is not None and (daily_halted or max_drawdown_halted):
            side = pos["direction"]
            if has_bid_ask:
                adverse_fill = (
                    float(bar["bid_low"]) - c.slippage
                    if side == "BUY"
                    else float(bar["ask_high"]) + c.slippage
                )
            elif side == "BUY":
                adverse_fill = float(bar["low"]) - half - c.slippage
            else:
                adverse_fill = float(bar["high"]) + half + c.slippage

            gross = (
                (adverse_fill - float(pos["entry"])) / c.tick_size * c.tick_value * float(pos["volume"])
                if side == "BUY"
                else (float(pos["entry"]) - adverse_fill) / c.tick_size * c.tick_value * float(pos["volume"])
            )
            commission = c.commission_per_lot_round_turn * float(pos["volume"])
            swap = float(pos.get("swap", 0.0))
            equity += gross - commission  # swap was posted at rollover
            exit_reason = (
                "max_drawdown_limit" if max_drawdown_halted
                else "daily_loss_limit"
            )
            trades.append({
                **pos, "exit_time": stamp, "exit_price": adverse_fill,
                "exit_reason": exit_reason, "gross_pnl": gross,
                "commission": commission, "swap": swap,
                "net_pnl": gross - commission + swap,
                "equity_after": equity,
                "risk_halt_triggered": True,
            })
            if exit_reason == "max_drawdown_limit":
                max_drawdown_forced_closures += 1
            else:
                daily_loss_forced_closures += 1
            margin_used = max(0.0, margin_used - float(pos.get("margin_used", 0.0)))
            last_exit_bar_index = i
            pos = None
            # The position is now flat; subsequent equity marks are realized.
            close_marked_equity = adverse_equity = favorable_equity = equity

        cooldown_clear = (
            last_exit_bar_index is None
            or (i + 1 - last_exit_bar_index) * c.bar_interval_seconds >= c.trade_cooldown_seconds
        )
        if (pos is None and cooldown_clear and not daily_halted and not max_drawdown_halted
                and i < len(bars) - 1 and signals[i] is not None
                and len(trades) < c.max_trades):
            signal = signals[i]
            direction = str(signal.get("direction", "")).upper()
            if direction in ("BUY", "SELL"):
                try:
                    stop_distance = float(signal.get("stop_distance", 0))
                    target_distance = float(signal.get("target_distance", 0))
                except (TypeError, ValueError, OverflowError):
                    stop_distance = target_distance = 0.0
                if (isfinite(stop_distance) and isfinite(target_distance)
                        and stop_distance > 0 and target_distance > 0):
                    next_bar = bars[i + 1]
                    if has_bid_ask:
                        entry = (
                            float(next_bar["ask_open"]) + c.slippage
                            if direction == "BUY"
                            else float(next_bar["bid_open"]) - c.slippage
                        )
                    else:
                        mid = float(next_bar["open"])
                        entry = (
                            mid + half + c.slippage
                            if direction == "BUY"
                            else mid - half - c.slippage
                        )
                    # Preserve strategy-authored structural levels when supplied.
                    # A next-bar gap that has already crossed either level invalidates
                    # the setup; never silently shift its original SL/TP around a worse fill.
                    if signal.get("stop_price") is not None and signal.get("target_price") is not None:
                        stop_price = float(signal["stop_price"])
                        target_price = float(signal["target_price"])
                        levels_valid = (
                            stop_price < entry < target_price if direction == "BUY"
                            else target_price < entry < stop_price
                        )
                        if not levels_valid:
                            entry_gap_invalidations += 1
                            stop_price = entry
                            target_price = entry
                        else:
                            stop_distance = abs(entry - stop_price)
                    else:
                        stop_price = entry - stop_distance if direction == "BUY" else entry + stop_distance
                        target_price = entry + target_distance if direction == "BUY" else entry - target_distance
                    volume = _volume(equity, stop_distance, c) if stop_price != entry else 0.0
                    required_margin = c.margin_per_lot * volume if c.margin_known else 0.0
                    margin_ok = True
                    total_margin = margin_used + required_margin
                    if c.margin_known and c.min_margin_level_pct > 0 and total_margin > 0:
                        margin_level = equity / total_margin * 100.0
                        min_margin_level = min(min_margin_level, margin_level)
                        margin_ok = margin_level >= c.min_margin_level_pct
                    if volume > 0 and min(entry, stop_price, target_price) > 0 and margin_ok:
                        pos = {
                            "direction": direction,
                            "signal_time": stamp,
                            "entry_time": str(next_bar.get("time", i + 1)),
                            "entry": entry,
                            "sl": stop_price,
                            "tp": target_price,
                            "volume": volume,
                            "swap": 0.0,
                            "margin_used": required_margin,
                            "entry_bar_index": i + 1,
                            "strategy_id": str(signal.get("strategy_id") or ""),
                            "strategy_version": str(signal.get("strategy_version") or ""),
                            "candidate_score": signal.get("candidate_score"),
                            "confidence": signal.get("confidence"),
                            "regime": str(signal.get("regime") or ""),
                            "signal_evidence": dict(signal.get("evidence") or {}),
                        }
                        margin_used += required_margin
                        max_margin_used = max(max_margin_used, margin_used)

        curve.append({"time": stamp, "equity": close_marked_equity})
        last_marked_equity = close_marked_equity
        previous_utc = bar_utc if bar_utc is not None else previous_utc

    metrics = _metrics(trades, curve, c.initial_balance, equity)
    metrics.update({
        "symbol": c.symbol,
        "broker_key": c.broker_key,
        "server_key": c.server_key,
        "feed_key": c.feed_key,
        "account_id": c.account_id,
        "account_currency": c.account_currency,
        "commission_profile_known": c.commission_profile_known,
        "contract_size": c.contract_size,
        "profit_currency": c.profit_currency,
        "margin_currency": c.margin_currency,
        "swap_long": c.swap_long,
        "swap_short": c.swap_short,
        "swap_mode": c.swap_mode,
        "swap_rollover3days": c.swap_rollover3days,
        "server_timezone": c.server_timezone,
        "swap_modelled": bool(
            c.swap_mode in (0, 3) and c.server_timezone and c.swap_rollover3days is not None
        ),
        "margin_known": c.margin_known,
        "margin_per_lot": c.margin_per_lot if c.margin_known else None,
        "max_margin_used": max_margin_used,
        "entry_gap_invalidations": entry_gap_invalidations,
        "minimum_observed_margin_level_pct": None if min_margin_level == float("inf") else min_margin_level,
        "daily_loss_halt_days": daily_halt_days,
        "daily_loss_forced_closures": daily_loss_forced_closures,
        "max_drawdown_forced_closures": max_drawdown_forced_closures,
        "max_drawdown_halted": max_drawdown_halted,
        "daily_loss_limit_pct": c.daily_loss_limit_pct,
        "max_drawdown_limit_pct": c.max_drawdown_pct,
        "equity_curve_includes_unrealized_pnl": True,
        "daily_loss_cutoff_uses_intrabar_adverse_equity": True,
        "max_drawdown_intrabar_pct": max_observed_drawdown_pct,
    })
    metrics["max_drawdown_pct"] = max(
        float(metrics.get("max_drawdown_pct") or 0.0), max_observed_drawdown_pct
    )
    return BacktestResult(
        c.initial_balance, equity, equity - c.initial_balance,
        (equity / c.initial_balance - 1.0) * 100.0,
        tuple(trades), tuple(curve), metrics,
    )

def walk_forward_splits(length: int, train_size: int, test_size: int, step: int|None=None) -> tuple[dict,...]:
    """Build expanding chronological train/test folds with no overlap."""
    if min(length,train_size,test_size)<=0: raise ValueError("sizes must be positive")
    stride=step or test_size
    if stride<=0: raise ValueError("step must be positive")
    folds=[]; end=train_size
    while end+test_size<=length:
        folds.append({"train_start":0,"train_end":end,"test_start":end,"test_end":end+test_size})
        end+=stride
    return tuple(folds)
