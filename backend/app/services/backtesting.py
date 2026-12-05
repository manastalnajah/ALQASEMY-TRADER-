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

def _bars(bars):
    if len(bars) < 2: raise ValueError("at least two OHLC bars are required")
    previous = None
    for i,b in enumerate(bars):
        try: o,h,l,c = (float(b[k]) for k in ("open","high","low","close"))
        except (KeyError,TypeError,ValueError) as e: raise ValueError(f"invalid OHLC bar {i}") from e
        if not all(isfinite(x) and x > 0 for x in (o,h,l,c)) or h < max(o,c,l) or l > min(o,c,h):
            raise ValueError(f"inconsistent OHLC bar {i}")
        stamp=str(b.get("time",i))
        if previous is not None and stamp <= previous: raise ValueError("bars must be chronological with unique times")
        previous=stamp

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

def run_backtest(bars: Sequence[Mapping], signals: Sequence[Mapping|None], config: BacktestConfig|None=None) -> BacktestResult:
    """signals[i] is known after bar i closes; entry occurs at bar i+1 open.
    Each signal needs direction, stop_distance and target_distance in price units.
    """
    c=config or BacktestConfig(); _validate(c); _bars(bars)
    if len(signals)!=len(bars): raise ValueError("signals length must equal bars length")
    equity=c.initial_balance; trades=[]; curve=[{"time":str(bars[0].get("time",0)),"equity":equity}]
    pos=None; half=c.spread/2
    for i,b in enumerate(bars):
        stamp=str(b.get("time",i))
        if pos is not None:
            if pos["direction"]=="BUY":
                stop=float(b["low"])-half <= pos["sl"]; target=float(b["high"])-half >= pos["tp"]
            else:
                stop=float(b["high"])+half >= pos["sl"]; target=float(b["low"])+half <= pos["tp"]
            reason=level=None
            if stop: reason,level="stop_loss",pos["sl"]
            elif target: reason,level="take_profit",pos["tp"]
            elif i==len(bars)-1: reason,level="end_of_data",float(b["close"])
            if reason:
                side=pos["direction"]
                if reason == "end_of_data":
                    fill=level-half-c.slippage if side=="BUY" else level+half+c.slippage
                else:
                    # SL/TP levels are executable-side prices; do not charge spread twice.
                    fill=level-c.slippage if side=="BUY" else level+c.slippage
                move=fill-pos["entry"] if side=="BUY" else pos["entry"]-fill
                gross=move/c.tick_size*c.tick_value*pos["volume"]
                commission=c.commission_per_lot_round_turn*pos["volume"]
                net=gross-commission; equity+=net
                trades.append({**pos,"exit_time":stamp,"exit_price":fill,"exit_reason":reason,
                  "gross_pnl":gross,"commission":commission,"net_pnl":net,"equity_after":equity})
                pos=None
        if pos is None and i<len(bars)-1 and signals[i] is not None and len(trades)<c.max_trades:
            s=signals[i]; direction=str(s.get("direction","")).upper()
            if direction in ("BUY","SELL"):
                sd=float(s.get("stop_distance",0)); td=float(s.get("target_distance",0))
                if _valid(sd) and _valid(td):
                    nb=bars[i+1]; mid=float(nb["open"])
                    entry=mid+half+c.slippage if direction=="BUY" else mid-half-c.slippage
                    sl=entry-sd if direction=="BUY" else entry+sd
                    tp=entry+td if direction=="BUY" else entry-td
                    vol=_volume(equity,sd,c)
                    if vol>0 and min(entry,sl,tp)>0:
                        pos={"direction":direction,"signal_time":stamp,"entry_time":str(nb.get("time",i+1)),
                             "entry":entry,"sl":sl,"tp":tp,"volume":vol}
        curve.append({"time":stamp,"equity":equity})
    return BacktestResult(c.initial_balance,equity,equity-c.initial_balance,
      (equity/c.initial_balance-1)*100,tuple(trades),tuple(curve),
      _metrics(trades,curve,c.initial_balance,equity))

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
