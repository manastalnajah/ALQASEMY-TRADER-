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


def test_deposit_currency_swap_is_charged_once_and_triple_rollover_applies():
    bars = [
        {"time":"2026-01-05T20:00:00Z","open":100,"high":101,"low":99.5,"close":100},
        {"time":"2026-01-05T21:00:00Z","open":100,"high":101,"low":99.5,"close":100},
        {"time":"2026-01-06T00:00:00Z","open":100,"high":101,"low":99.5,"close":100},
        {"time":"2026-01-06T01:00:00Z","open":100,"high":101,"low":99.5,"close":100},
    ]
    signals = [{"direction":"BUY","stop_distance":1,"target_distance":20},None,None,None]
    result = run_backtest(
        bars, signals,
        cfg(
            risk_pct=1, tick_size=0.01, tick_value=1, volume_min=0.01,
            volume_max=1, volume_step=0.01, max_volume=1,
            account_currency="USD", swap_long=-2, swap_short=-1,
            swap_mode=3, swap_rollover3days=1, server_timezone="UTC",
        ),
    )
    trade = result.trades[0]
    assert trade["volume"] == pytest.approx(1.0)
    assert trade["swap"] == pytest.approx(-6.0)
    assert trade["net_pnl"] == pytest.approx(-6.0)
    assert result.final_balance == pytest.approx(9994.0)



def test_missing_swap_contract_is_not_reported_as_modelled():
    bars = make_bars([(100,101,99,100), (100,101,99,100)])
    result = run_backtest(bars, [None, None], cfg())
    assert result.metrics["swap_modelled"] is False


def test_swap_modelled_requires_complete_rollover_contract():
    bars = make_bars([(100,101,99,100), (100,101,99,100)])
    result = run_backtest(
        bars, [None, None],
        cfg(swap_mode=3, server_timezone="UTC", swap_rollover3days=3),
    )
    assert result.metrics["swap_modelled"] is True


def test_floating_loss_marks_equity_and_triggers_daily_and_drawdown_halts():
    bars = [
        {"time":"2026-01-01T00:00:00Z","open":100,"high":101,"low":99,"close":100},
        {"time":"2026-01-01T00:05:00Z","open":100,"high":100.5,"low":98.5,"close":99.5},
        {"time":"2026-01-01T00:10:00Z","open":99.5,"high":101,"low":99,"close":100},
        {"time":"2026-01-01T00:15:00Z","open":100,"high":101,"low":99.5,"close":100.5},
    ]
    signals = [
        {"direction":"BUY","stop_distance":2,"target_distance":20},
        {"direction":"BUY","stop_distance":2,"target_distance":20},
        None,
        None,
    ]
    result = run_backtest(
        bars, signals,
        cfg(
            risk_pct=2, tick_size=0.01, tick_value=1,
            volume_min=0.01, volume_max=1, volume_step=0.01, max_volume=1,
            daily_loss_limit_pct=1, max_drawdown_pct=1,
        ),
    )
    assert result.equity_curve[2]["equity"] == pytest.approx(9850.0)
    assert result.metrics["daily_loss_halt_days"] == 1
    assert result.metrics["max_drawdown_halted"] is True
    assert result.metrics["max_drawdown_pct"] >= 1.5
    assert result.metrics["max_drawdown_forced_closures"] == 1
    assert len(result.trades) == 1
    assert result.trades[0]["exit_reason"] == "max_drawdown_limit"
    assert result.trades[0]["risk_halt_triggered"] is True
    assert result.final_balance < result.initial_balance


@pytest.mark.parametrize(
    ("daily_limit", "drawdown_limit", "expected_reason", "expected_counter"),
    [
        (1.0, 99.0, "daily_loss_limit", "daily_loss_forced_closures"),
        (99.0, 1.0, "max_drawdown_limit", "max_drawdown_forced_closures"),
    ],
)
def test_floating_equity_cutoff_liquidates_open_position(
    daily_limit, drawdown_limit, expected_reason, expected_counter
):
    bars = [
        {"time":"2026-01-01T00:00:00Z","open":100,"high":101,"low":99,"close":100},
        {"time":"2026-01-01T00:05:00Z","open":100,"high":100.5,"low":98.5,"close":99.5},
        {"time":"2026-01-01T00:10:00Z","open":99.5,"high":101,"low":99,"close":100},
    ]
    result = run_backtest(
        bars,
        [
            {"direction":"BUY","stop_distance":2,"target_distance":20},
            {"direction":"BUY","stop_distance":2,"target_distance":20},
            None,
        ],
        cfg(
            risk_pct=2, tick_size=0.01, tick_value=1,
            volume_min=0.01, volume_max=1, volume_step=0.01, max_volume=1,
            daily_loss_limit_pct=daily_limit,
            max_drawdown_pct=drawdown_limit,
        ),
    )
    assert len(result.trades) == 1
    assert result.trades[0]["exit_reason"] == expected_reason
    assert result.trades[0]["risk_halt_triggered"] is True
    assert result.metrics[expected_counter] == 1
    assert result.trades[0]["exit_price"] == pytest.approx(98.5)
    assert result.final_balance == pytest.approx(9850.0)


def test_stop_loss_gap_fills_at_worse_executable_open():
    bars = [
        {"time":"2026-01-01T00:00:00Z","open":100,"high":101,"low":99,"close":100},
        {"time":"2026-01-01T00:05:00Z","open":100,"high":101,"low":99,"close":100},
        {"time":"2026-01-01T00:10:00Z","open":95,"high":97,"low":94,"close":96},
        {"time":"2026-01-01T00:15:00Z","open":96,"high":97,"low":95,"close":96},
    ]
    result = run_backtest(
        bars,
        [{"direction":"BUY","stop_distance":2,"target_distance":10},None,None,None],
        cfg(tick_size=1, tick_value=1, volume_min=0.01, volume_max=1,
            volume_step=0.01, max_volume=1),
    )
    trade = result.trades[0]
    assert trade["exit_reason"] == "stop_loss"
    assert trade["sl"] == pytest.approx(98.0)
    assert trade["exit_price"] == pytest.approx(95.0)
    assert trade["gross_pnl"] == pytest.approx(-5.0)


@pytest.mark.parametrize("override", [
    {"spread": float("nan")},
    {"slippage": float("inf")},
    {"commission_per_lot_round_turn": float("nan")},
    {"daily_loss_limit_pct": float("nan")},
    {"max_drawdown_pct": float("inf")},
])
def test_non_finite_costs_and_risk_limits_are_rejected(override):
    bars = make_bars([(100,101,99,100), (100,101,99,100)])
    with pytest.raises(ValueError):
        run_backtest(bars, [None,None], cfg(**override))


def test_structural_stop_and_target_are_preserved_at_next_bar_execution():
    bars = make_bars([
        (100, 100.5, 99.5, 100),
        (101, 103.5, 100.5, 103),
        (103, 103.5, 102.5, 103),
    ])
    signal = {
        "direction": "BUY", "stop_distance": 1, "target_distance": 4,
        "stop_price": 98, "target_price": 103,
    }
    result = run_backtest(bars, [signal, None, None], cfg())
    trade = result.trades[0]
    assert trade["entry"] == pytest.approx(101)
    assert trade["sl"] == pytest.approx(98)
    assert trade["tp"] == pytest.approx(103)
    assert trade["exit_price"] == pytest.approx(103)
    assert trade["exit_reason"] == "take_profit"


def test_next_bar_gap_that_crosses_original_target_invalidates_entry():
    bars = make_bars([
        (100, 100.5, 99.5, 100),
        (102, 103, 101.5, 102.5),
        (102.5, 103, 102, 102.5),
    ])
    signal = {
        "direction": "BUY", "stop_distance": 1, "target_distance": 1,
        "stop_price": 99, "target_price": 101,
    }
    result = run_backtest(bars, [signal, None, None], cfg())
    assert result.trades == ()
    assert result.metrics["entry_gap_invalidations"] == 1


def test_backtest_enforces_five_minute_reentry_cooldown():
    from app.services.backtesting import BacktestConfig, run_backtest
    bars = [
        {"time": f"2025-01-01T00:{minute:02d}:00+00:00", "open": 1.0,
         "high": 1.01, "low": 0.99, "close": 1.0}
        for minute in (0, 5, 10, 15, 20)
    ]
    signals = [
        {"direction": "BUY", "stop_distance": 0.001, "target_distance": 0.001},
        {"direction": "BUY", "stop_distance": 0.001, "target_distance": 0.001},
        {"direction": "BUY", "stop_distance": 0.001, "target_distance": 0.001},
        None, None,
    ]
    result = run_backtest(bars, signals, BacktestConfig(
        initial_balance=10000, risk_pct=0.5, tick_size=0.00001,
        tick_value=1.0, volume_min=0.01, volume_max=1.0,
        volume_step=0.01, max_volume=1.0, trade_cooldown_seconds=600,
        bar_interval_seconds=300,
    ))
    # First trade exits on bar 1. The signal at bar 1 would re-enter only
    # 300 seconds later and is blocked; the signal at bar 2 is 600 seconds
    # after exit and is eligible.
    assert len(result.trades) == 2
    assert result.trades[0]["signal_time"] == bars[0]["time"]
    assert result.trades[1]["signal_time"] == bars[2]["time"]
