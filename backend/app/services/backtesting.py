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
    if not all(_valid(x) for x in (c.initial_balance,c.risk_pct,c.tick_size,c.tick_value,c.volume_min,c.volume_max,c.volume_step,c.max_volume)):
        raise ValueError("risk and contract values must be positive and finite")
    if c.volume_max < c.volume_min or c.spread < 0 or c.slippage < 0 or c.commission_per_lot_round_turn < 0 or c.max_trades <= 0:
        raise ValueError("invalid execution configuration")
    if not (0 < c.daily_loss_limit_pct <= 100) or not (0 < c.max_drawdown_pct <= 100):
        raise ValueError("daily loss and maximum drawdown limits must be in (0, 100]")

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
    loss=(distance/c.tick_size)*c.tick_value
    if not _valid(loss): return 0.0
    raw=min(cash/loss,c.volume_max,c.max_volume)
    v=floor((raw+1e-12)/c.volume_step)*c.volume_step
    return round(v,8) if v+1e-12 >= c.volume_min else 0.0

def _metrics(trades, curve, initial, final):
    pnl=[t["net_pnl"] for t in trades]
    wins=[x for x in pnl if x>0]; losses=[x for x in pnl if x<0]
    gp=sum(wins); gl=abs(sum(losses)); peak=initial; dd=0.0
    for point in curve:
        peak = max(peak, point.get("intrabar_peak_equity", point["equity"]))
        trough = point.get("intrabar_worst_equity", point["equity"])
        if peak > 0:
            dd = max(dd, (peak - trough) / peak * 100)
    n=len(pnl)
    return {"trade_count":n,"win_rate_pct":len(wins)/n*100 if n else 0.0,
      "profit_factor":gp/gl if gl else (float("inf") if gp else 0.0),
      "expectancy":sum(pnl)/n if n else 0.0,"gross_profit":gp,"gross_loss":gl,
      "max_drawdown_pct":dd,"average_win":gp/len(wins) if wins else 0.0,
      "average_loss":sum(losses)/len(losses) if losses else 0.0,
      "largest_win":max(wins) if wins else 0.0,"largest_loss":min(losses) if losses else 0.0,
      "return_pct":(final/initial-1)*100}

def run_backtest(bars: Sequence[Mapping], signals: Sequence[Mapping|None], config: BacktestConfig|None=None) -> BacktestResult:
    """Signals are known after bar close; entries fill at the following bar open.

    Open positions are marked to market on each bar's executable close side.
    Daily-loss and maximum-drawdown limits block new entries; they do not
    forcibly liquidate an existing position (its SL/TP/end-of-data rules remain).
    """
    c=config or BacktestConfig()
    _validate(c)
    has_bid_ask = _bars(bars)
    if len(signals) != len(bars):
        raise ValueError("signals length must equal bars length")

    equity = c.initial_balance  # realized balance
    trades = []
    pos = None
    half = c.spread / 2
    day_key = None
    day_start_equity = equity
    high_water_equity = equity
    daily_halted = False
    max_drawdown_halted = False
    daily_halt_days = 0
    curve = [{"time": str(bars[0].get("time", 0)), "equity": equity,
              "balance": equity, "unrealized_pnl": 0.0,
              "daily_loss_pct": 0.0, "drawdown_pct": 0.0,
              "daily_halted": False, "max_drawdown_halted": False}]

    def marked_pnl(position, bar, at_open=False, excursion=None):
        if position is None:
            return 0.0
        side = position["direction"]
        if at_open:
            suffix = "open"
        elif excursion == "adverse":
            suffix = "low" if side == "BUY" else "high"
        elif excursion == "favorable":
            suffix = "high" if side == "BUY" else "low"
        else:
            suffix = "close"
        if has_bid_ask:
            mark = float(bar[f"bid_{suffix}"]) if side == "BUY" else float(bar[f"ask_{suffix}"])
        else:
            mid = float(bar[suffix])
            mark = mid - half if side == "BUY" else mid + half
        move = mark - position["entry"] if side == "BUY" else position["entry"] - mark
        return move / c.tick_size * c.tick_value * position["volume"]

    for i, b in enumerate(bars):
        stamp = str(b.get("time", i))
        current_day = stamp[:10] if len(stamp) >= 10 and stamp[4:5] == "-" else "UNKNOWN"

        if current_day != day_key:
            day_key = current_day
            # Establish the UTC-day baseline at this bar's executable open,
            # including any overnight floating PnL on an existing position.
            day_start_equity = equity + marked_pnl(pos, b, at_open=True)
            daily_halted = False

        position_during_bar = pos
        balance_before_bar_exit = equity
        bar_exit_reason = None
        if pos is not None:
            if has_bid_ask:
                if pos["direction"] == "BUY":
                    stop = float(b["bid_low"]) <= pos["sl"]
                    target = float(b["bid_high"]) >= pos["tp"]
                else:
                    stop = float(b["ask_high"]) >= pos["sl"]
                    target = float(b["ask_low"]) <= pos["tp"]
            elif pos["direction"] == "BUY":
                stop = float(b["low"]) - half <= pos["sl"]
                target = float(b["high"]) - half >= pos["tp"]
            else:
                stop = float(b["high"]) + half >= pos["sl"]
                target = float(b["low"]) + half <= pos["tp"]

            reason = level = None
            if stop:
                reason, level = "stop_loss", pos["sl"]
            elif target:
                reason, level = "take_profit", pos["tp"]
            elif i == len(bars) - 1:
                reason, level = "end_of_data", float(b["close"])

            if reason:
                bar_exit_reason = reason
                side = pos["direction"]
                if reason == "end_of_data":
                    if has_bid_ask:
                        fill = float(b["bid_close"]) - c.slippage if side == "BUY" else float(b["ask_close"]) + c.slippage
                    else:
                        fill = level - half - c.slippage if side == "BUY" else level + half + c.slippage
                elif reason == "stop_loss":
                    if has_bid_ask:
                        executable_open = float(b["bid_open"]) if side == "BUY" else float(b["ask_open"])
                    else:
                        executable_open = float(b["open"]) - half if side == "BUY" else float(b["open"]) + half
                    if side == "BUY":
                        fill = min(level, executable_open) - c.slippage
                    else:
                        fill = max(level, executable_open) + c.slippage
                else:
                    # TP is a resting limit fill at its price; retain the
                    # configured conservative adverse execution adjustment.
                    fill = level - c.slippage if side == "BUY" else level + c.slippage

                move = fill - pos["entry"] if side == "BUY" else pos["entry"] - fill
                gross = move / c.tick_size * c.tick_value * pos["volume"]
                commission = c.commission_per_lot_round_turn * pos["volume"]
                net = gross - commission
                equity += net
                trades.append({**pos, "exit_time": stamp, "exit_price": fill,
                    "exit_reason": reason, "gross_pnl": gross,
                    "commission": commission, "net_pnl": net, "equity_after": equity})
                pos = None

        # Mark remaining exposure to the executable close. This includes
        # floating losses/profits in the curve and both protection thresholds.
        unrealized = marked_pnl(pos, b, at_open=False)
        marked_equity = equity + unrealized
        # OHLC cannot reveal the intrabar path. Preserve the original position
        # and pre-exit balance so an intrabar adverse excursion is not erased
        # merely because TP/SL also filled somewhere inside this same candle.
        if position_during_bar is not None and pos is None:
            # A stop-market exit already has a modeled executable fill (including
            # gaps); do not replace it with the candle's lower/higher extreme.
            adverse_equity = (
                equity if bar_exit_reason == "stop_loss"
                else balance_before_bar_exit + marked_pnl(position_during_bar, b, excursion="adverse")
            )
            favorable_equity = max(
                equity,
                balance_before_bar_exit + marked_pnl(position_during_bar, b, excursion="favorable")
            )
        else:
            adverse_equity = equity + marked_pnl(pos, b, excursion="adverse")
            favorable_equity = equity + marked_pnl(pos, b, excursion="favorable")
        risk_equity = min(marked_equity, adverse_equity)
        high_water_equity = max(high_water_equity, marked_equity, favorable_equity)
        daily_loss_pct = (
            max(0.0, (day_start_equity - risk_equity) / day_start_equity * 100.0)
            if day_start_equity > 0 else 100.0
        )
        drawdown_pct = (
            max(0.0, (high_water_equity - risk_equity) / high_water_equity * 100.0)
            if high_water_equity > 0 else 100.0
        )
        if daily_loss_pct >= c.daily_loss_limit_pct and not daily_halted:
            daily_halted = True
            daily_halt_days += 1
        if drawdown_pct >= c.max_drawdown_pct:
            max_drawdown_halted = True

        curve.append({
            "time": stamp, "equity": marked_equity, "balance": equity,
            "unrealized_pnl": unrealized, "intrabar_worst_equity": risk_equity,
            "intrabar_peak_equity": high_water_equity,
            "daily_loss_pct": daily_loss_pct, "drawdown_pct": drawdown_pct,
            "daily_halted": daily_halted,
            "max_drawdown_halted": max_drawdown_halted,
        })

        if (pos is None and not daily_halted and not max_drawdown_halted
                and i < len(bars) - 1 and signals[i] is not None
                and len(trades) < c.max_trades):
            signal = signals[i]
            direction = str(signal.get("direction", "")).upper()
            if direction in ("BUY", "SELL"):
                stop_distance = float(signal.get("stop_distance", 0))
                target_distance = float(signal.get("target_distance", 0))
                if _valid(stop_distance) and _valid(target_distance):
                    next_bar = bars[i + 1]
                    if has_bid_ask:
                        entry = (float(next_bar["ask_open"]) + c.slippage if direction == "BUY"
                                 else float(next_bar["bid_open"]) - c.slippage)
                    else:
                        mid = float(next_bar["open"])
                        entry = mid + half + c.slippage if direction == "BUY" else mid - half - c.slippage
                    sl = entry - stop_distance if direction == "BUY" else entry + stop_distance
                    tp = entry + target_distance if direction == "BUY" else entry - target_distance
                    volume = _volume(marked_equity, stop_distance, c)
                    if volume > 0 and min(entry, sl, tp) > 0:
                        pos = {"direction": direction, "signal_time": stamp,
                               "entry_time": str(next_bar.get("time", i + 1)),
                               "entry": entry, "sl": sl, "tp": tp, "volume": volume}

    metrics = _metrics(trades, curve, c.initial_balance, equity)
    metrics.update({
        "daily_loss_halt_days": daily_halt_days,
        "max_drawdown_halted": max_drawdown_halted,
        "daily_loss_limit_pct": c.daily_loss_limit_pct,
        "max_drawdown_limit_pct": c.max_drawdown_pct,
        "mark_to_market": True,
        "risk_limits_force_liquidation": False,
    })
    return BacktestResult(c.initial_balance, equity, equity - c.initial_balance,
        (equity / c.initial_balance - 1) * 100, tuple(trades), tuple(curve), metrics)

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
