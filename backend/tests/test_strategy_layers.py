from datetime import datetime, timedelta, timezone
from app.services.consensus_engine import REQUIRED_LAYERS, evaluate_consensus
from app.services.strategy_layers import evaluate_strategy_layers

def test_all_five_layers_share_one_snapshot():
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = []
    for i in range(100):
        price = 1.10 + i * 0.0002
        candles.append({"open_time": start + timedelta(minutes=5*i),
            "open": price-0.00005, "high": price+0.00015,
            "low": price-0.00015, "close": price})
    h1, m15 = [], []
    for i in range(100):
        price = 1.08 + i * 0.0008
        row = {"open": price-0.0001, "high": price+0.0003,
               "low": price-0.0002, "close": price}
        h1.append(row); m15.append(row.copy())
    market = {"symbol":"EURUSD","timeframe":"M5","candles":candles,
        "candles_h1":h1,"candles_m15":m15,"spread_points":10,"max_spread_points":350}
    structure = {k:{"trend":"TREND_UP","bos":"BULLISH_BOS"} for k in ("H1","M15","M5")}
    quant = {"status":"success","market_regime":"TRENDING","hurst_exponent":0.61,
             "z_score":0.2,"suggested_signal":"NEUTRAL"}
    votes = evaluate_strategy_layers(market,structure,quant,"EURUSD|M5|snapshot-1","snapshot-1")
    assert tuple(v.layer for v in votes) == REQUIRED_LAYERS
    assert {v.snapshot_id for v in votes} == {"EURUSD|M5|snapshot-1"}
    assert {v.candle_time for v in votes} == {"snapshot-1"}
    result = evaluate_consensus(votes)
    assert result.approved is False or result.direction in {"BUY","SELL"}

def test_missing_market_data_fails_closed():
    votes = evaluate_strategy_layers(
        {"symbol":"EURUSD","timeframe":"M5","candles":[],"candles_h1":[],"candles_m15":[]},
        {}, {"status":"insufficient_data"}, "EURUSD|M5|snapshot-2", "snapshot-2")
    assert tuple(v.layer for v in votes) == REQUIRED_LAYERS
    assert all(v.direction == "HOLD" for v in votes)
    assert not evaluate_consensus(votes).approved
