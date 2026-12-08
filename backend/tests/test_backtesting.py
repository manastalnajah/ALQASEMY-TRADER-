import pytest
from app.services.backtesting import BacktestConfig, run_backtest, walk_forward_splits

def make_bars(rows):
    return [{"time":f"2026-01-{i+1:02d}T00:00:00Z","open":o,"high":h,"low":l,"close":c}
            for i,(o,h,l,c) in enumerate(rows)]

def cfg(**kw):
    d=dict(initial_balance=10000,risk_pct=1,tick_size=.01,tick_value=1,
      volume_min=.01,volume_max=10,volume_step=.01,max_volume=10)
    d.update(kw); return BacktestConfig(**d)

def test_next_bar_entry_and_target_exit():
    b=make_bars([(100,101,99,100),(100,104,99,103),(103,104,102,103)])
    r=run_backtest(b,[{"direction":"BUY","stop_distance":2,"target_distance":3},None,None],cfg())
    assert r.trades[0]["entry_time"]==b[1]["time"]
    assert r.trades[0]["exit_reason"]=="take_profit" and r.net_profit>0

def test_stop_wins_if_both_levels_hit():
    b=make_bars([(100,101,99,100),(100,105,95,100),(100,101,99,100)])
    r=run_backtest(b,[{"direction":"BUY","stop_distance":2,"target_distance":3},None,None],cfg())
    assert r.trades[0]["exit_reason"]=="stop_loss" and r.net_profit<0

def test_bid_ask_bars_use_executable_sides_without_double_charging_spread():
    bars = [
        {"time":"2026-01-01T00:00:00Z","open":100,"high":101,"low":99,"close":100,
         "bid_open":100,"bid_high":101,"bid_low":99,"bid_close":100,
         "ask_open":100.2,"ask_high":101.2,"ask_low":99.2,"ask_close":100.2},
        {"time":"2026-01-01T00:05:00Z","open":100,"high":102.5,"low":99.5,"close":102,
         "bid_open":100,"bid_high":102.5,"bid_low":99.5,"bid_close":102,
         "ask_open":100.2,"ask_high":102.7,"ask_low":99.7,"ask_close":102.2},
        {"time":"2026-01-01T00:10:00Z","open":102,"high":103,"low":101,"close":102,
         "bid_open":102,"bid_high":103,"bid_low":101,"bid_close":102,
         "ask_open":102.2,"ask_high":103.2,"ask_low":101.2,"ask_close":102.2},
    ]
    signals = [{"direction":"BUY","stop_distance":1,"target_distance":2},None,None]
    result = run_backtest(bars, signals, cfg(spread=0.5, tick_size=0.01, tick_value=1))
    trade = result.trades[0]
    assert trade["entry"] == pytest.approx(100.2)  # next-bar ASK open
    assert trade["exit_price"] == pytest.approx(102.2)  # BID-side target fill
    assert trade["net_pnl"] == pytest.approx(200.0)


def test_backtest_rejects_incomplete_bid_ask_quote_coverage():
    bars = [
        {"time":"2026-01-01T00:00:00Z","open":100,"high":101,"low":99,"close":100,
         "bid_open":100,"bid_high":101,"bid_low":99,"bid_close":100,
         "ask_open":100.2,"ask_high":101.2,"ask_low":99.2,"ask_close":100.2},
        {"time":"2026-01-01T00:05:00Z","open":100,"high":101,"low":99,"close":100},
    ]
    with pytest.raises(ValueError, match="BID/ASK OHLC coverage"):
        run_backtest(bars, [None,None], cfg())


def test_costs_reduce_profit():
    b=make_bars([(100,101,99,100),(100,106,99,105),(105,106,104,105)])
    s=[{"direction":"BUY","stop_distance":2,"target_distance":4},None,None]
    clean=run_backtest(b,s,cfg()); costly=run_backtest(b,s,cfg(spread=.2,slippage=.05,commission_per_lot_round_turn=1))
    assert costly.net_profit<clean.net_profit

def test_volume_is_risk_sized_and_step_aligned():
    b=make_bars([(100,101,99,100),(100,104,99,103),(103,104,102,103)])
    r=run_backtest(b,[{"direction":"BUY","stop_distance":2,"target_distance":3},None,None],cfg())
    assert r.trades[0]["volume"]==.5

def test_end_of_data_closes_position():
    b=make_bars([(100,101,99,100),(100,101,99,100)])
    r=run_backtest(b,[{"direction":"BUY","stop_distance":5,"target_distance":10},None],cfg())
    assert r.trades[0]["exit_reason"]=="end_of_data"

def test_bad_ordering_rejected():
    b=make_bars([(100,101,99,100),(100,101,99,100)])
    with pytest.raises(ValueError): run_backtest(b[::-1],[None,None],cfg())

def test_signal_length_must_match():
    b=make_bars([(100,101,99,100),(100,101,99,100)])
    with pytest.raises(ValueError): run_backtest(b,[None],cfg())

def test_walk_forward_is_disjoint():
    f=walk_forward_splits(100,50,10,10)
    assert f[0]=={"train_start":0,"train_end":50,"test_start":50,"test_end":60}
    assert f[-1]["test_end"]==100
    assert all(x["train_end"]==x["test_start"] for x in f)

def test_invalid_risk_rejected():
    b=make_bars([(100,101,99,100),(100,101,99,100)])
    with pytest.raises(ValueError): run_backtest(b,[None,None],cfg(risk_pct=0))


def test_daily_loss_cutoff_blocks_entries_until_next_utc_day():
    bars = [
        {"time":"2026-01-01T00:00:00Z","open":100,"high":101,"low":99,"close":100},
        {"time":"2026-01-01T00:05:00Z","open":100,"high":101,"low":97,"close":100},
        {"time":"2026-01-01T00:10:00Z","open":100,"high":101,"low":97,"close":100},
        {"time":"2026-01-02T00:00:00Z","open":100,"high":101,"low":99,"close":100},
        {"time":"2026-01-02T00:05:00Z","open":100,"high":101,"low":99,"close":100},
    ]
    signals = [
        {"direction":"BUY","stop_distance":2,"target_distance":10},
        {"direction":"BUY","stop_distance":2,"target_distance":10},
        {"direction":"BUY","stop_distance":2,"target_distance":10},
        {"direction":"BUY","stop_distance":2,"target_distance":10},
        None,
    ]
    result = run_backtest(
        bars, signals,
        cfg(risk_pct=2, daily_loss_limit_pct=3, max_drawdown_pct=10),
    )
    assert result.metrics["daily_loss_halt_days"] == 1
    assert len(result.trades) == 3
    assert result.trades[2]["signal_time"] == bars[3]["time"]


def test_max_drawdown_halt_prevents_further_entries():
    bars = make_bars([
        (100,101,99,100), (100,101,97,100), (100,101,97,100),
        (100,101,99,100), (100,101,99,100),
    ])
    signals = [
        {"direction":"BUY","stop_distance":2,"target_distance":10},
        {"direction":"BUY","stop_distance":2,"target_distance":10},
        {"direction":"BUY","stop_distance":2,"target_distance":10},
        {"direction":"BUY","stop_distance":2,"target_distance":10},
        None,
    ]
    result = run_backtest(
        bars, signals,
        cfg(risk_pct=2, daily_loss_limit_pct=100, max_drawdown_pct=3),
    )
    assert result.metrics["max_drawdown_halted"] is True
    assert len(result.trades) == 2


def test_invalid_capital_protection_thresholds_are_rejected():
    bars = make_bars([(100,101,99,100), (100,101,99,100)])
    with pytest.raises(ValueError, match="daily loss"):
        run_backtest(bars, [None,None], cfg(daily_loss_limit_pct=0))


def test_long_stop_loss_gap_fills_at_executable_open_not_stale_stop():
    # Bar 0 emits the signal; bar 1 is the actual entry; bar 2 gaps through SL.
    bars = make_bars([
        (100,101,99,100),
        (100,101,99,100),
        (95,96,94,95),
        (95,96,94,95),
    ])
    result = run_backtest(
        bars,
        [{"direction":"BUY","stop_distance":2,"target_distance":10},None,None,None],
        cfg(slippage=0.1),
    )
    trade = result.trades[0]
    assert trade["entry"] == pytest.approx(100.1)  # entry slippage is charged
    assert trade["sl"] == pytest.approx(98.1)
    assert trade["exit_reason"] == "stop_loss"
    assert trade["exit_price"] == pytest.approx(94.9)


def test_short_stop_loss_gap_fills_at_executable_open_not_stale_stop():
    bars = make_bars([
        (100,101,99,100),
        (100,101,99,100),
        (104,105,103,104),
        (104,105,103,104),
    ])
    result = run_backtest(
        bars,
        [{"direction":"SELL","stop_distance":2,"target_distance":10},None,None,None],
        cfg(slippage=0.1),
    )
    trade = result.trades[0]
    assert trade["entry"] == pytest.approx(99.9)  # entry slippage is charged
    assert trade["sl"] == pytest.approx(101.9)
    assert trade["exit_reason"] == "stop_loss"
    assert trade["exit_price"] == pytest.approx(104.1)


def test_bid_ask_long_stop_gap_uses_bid_open_and_does_not_double_charge_spread():
    bars = [
        {"time":"2026-01-01T00:00:00Z","open":100,"high":101,"low":99,"close":100,
         "bid_open":100,"bid_high":101,"bid_low":99,"bid_close":100,
         "ask_open":100.2,"ask_high":101.2,"ask_low":99.2,"ask_close":100.2},
        {"time":"2026-01-01T00:05:00Z","open":100,"high":101,"low":99.5,"close":100,
         "bid_open":100,"bid_high":101,"bid_low":99.5,"bid_close":100,
         "ask_open":100.2,"ask_high":101.2,"ask_low":99.7,"ask_close":100.2},
        {"time":"2026-01-01T00:10:00Z","open":97.1,"high":98,"low":96,"close":97,
         "bid_open":97,"bid_high":98,"bid_low":96,"bid_close":97,
         "ask_open":97.2,"ask_high":98.2,"ask_low":96.2,"ask_close":97.2},
        {"time":"2026-01-01T00:15:00Z","open":97,"high":98,"low":96,"close":97,
         "bid_open":97,"bid_high":98,"bid_low":96,"bid_close":97,
         "ask_open":97.2,"ask_high":98.2,"ask_low":96.2,"ask_close":97.2},
    ]
    result = run_backtest(
        bars,
        [{"direction":"BUY","stop_distance":2,"target_distance":10},None,None,None],
        cfg(slippage=0.1),
    )
    trade = result.trades[0]
    assert trade["entry"] == pytest.approx(100.3)  # ASK entry plus slippage
    assert trade["sl"] == pytest.approx(98.3)
    assert trade["exit_reason"] == "stop_loss"
    assert trade["exit_price"] == pytest.approx(96.9)  # BID open - slippage, no extra spread



def test_floating_loss_marks_to_market_and_blocks_new_entries_without_forced_close():
    bars = make_bars([
        (100,101,99,100),
        (100,101,95,96),
        (96,97,95,96),
    ])
    signals = [
        {"direction":"BUY","stop_distance":10,"target_distance":20},
        {"direction":"BUY","stop_distance":10,"target_distance":20},
        None,
    ]
    result = run_backtest(
        bars, signals,
        cfg(risk_pct=1, daily_loss_limit_pct=0.3, max_drawdown_pct=10),
    )
    floating_bar = result.equity_curve[2]
    assert floating_bar["balance"] == pytest.approx(10000)
    assert floating_bar["unrealized_pnl"] < 0
    assert floating_bar["equity"] < floating_bar["balance"]
    assert floating_bar["daily_halted"] is True
    assert len(result.trades) == 1
    assert result.trades[0]["exit_reason"] == "end_of_data"
    assert result.metrics["risk_limits_force_liquidation"] is False


def test_floating_drawdown_is_included_in_max_drawdown_and_halts_entries():
    bars = make_bars([
        (100,101,99,100),
        (100,101,95,96),
        (96,101,95,100),
        (100,101,99,100),
    ])
    signals = [
        {"direction":"BUY","stop_distance":10,"target_distance":20},
        {"direction":"BUY","stop_distance":10,"target_distance":20},
        {"direction":"BUY","stop_distance":10,"target_distance":20},
        None,
    ]
    result = run_backtest(
        bars, signals,
        cfg(risk_pct=1, daily_loss_limit_pct=100, max_drawdown_pct=0.3),
    )
    assert result.equity_curve[2]["drawdown_pct"] >= 0.3
    assert result.equity_curve[2]["max_drawdown_halted"] is True
    assert result.metrics["max_drawdown_halted"] is True
    assert len(result.trades) == 1


def test_intrabar_adverse_excursion_triggers_daily_loss_even_if_bar_closes_recovered():
    bars = make_bars([
        (100,101,99,100),
        (100,101,95,100),
        (100,101,99,100),
    ])
    signals = [
        {"direction":"BUY","stop_distance":10,"target_distance":20},
        {"direction":"BUY","stop_distance":10,"target_distance":20},
        None,
    ]
    result = run_backtest(
        bars, signals,
        cfg(risk_pct=1, daily_loss_limit_pct=0.3, max_drawdown_pct=10),
    )
    bar = result.equity_curve[2]
    assert bar["equity"] == pytest.approx(bar["balance"])
    assert bar["intrabar_worst_equity"] < bar["equity"]
    assert bar["daily_loss_pct"] >= 0.3
    assert bar["daily_halted"] is True
    assert result.metrics["max_drawdown_pct"] >= 0.3
