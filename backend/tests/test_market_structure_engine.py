from app.services.market_structure_engine import MarketStructureEngine


def _frames(m15="TREND_UP", m5="TREND_UP", m5_bos="NONE", m5_choch="NONE"):
    return {
        "H1": {"trend": "TREND_UP", "bos": "BULLISH_BOS", "choch": "NONE"},
        "M15": {"trend": m15, "bos": "NONE", "choch": "NONE"},
        "M5": {"trend": m5, "bos": m5_bos, "choch": m5_choch},
    }


def _quant(**overrides):
    report = {
        "status": "success",
        "market_regime": "TRENDING",
        "hurst_exponent": 0.63,
        "suggested_signal": "NEUTRAL",
    }
    report.update(overrides)
    return report


def test_entry_passes_only_when_quant_and_all_three_timeframes_align():
    engine = MarketStructureEngine()
    result = engine.evaluate_candidate(
        {"signal": "BUY"}, _frames(), _quant()
    )
    assert result["approved"] is True
    assert result["reason"] == (
        "confirmed_h1_m15_trend_m5_trigger_and_quant_persistence"
    )


def test_entry_rejects_quantitative_direction_conflict():
    engine = MarketStructureEngine()
    result = engine.evaluate_candidate(
        {"signal": "BUY"}, _frames(), _quant(suggested_signal="SELL")
    )
    assert result["approved"] is False
    assert result["reason"] == "quant_direction_conflicts_with_candidate"


def test_entry_requires_quantitative_trend_confirmation():
    engine = MarketStructureEngine()
    result = engine.evaluate_candidate(
        {"signal": "BUY"}, _frames(), _quant(market_regime="RANDOM")
    )
    assert result["approved"] is False
    assert result["reason"].startswith("quant_regime_not_trending")


def test_entry_rejects_neutral_or_unknown_m15_instead_of_treating_it_as_consent():
    engine = MarketStructureEngine()
    for neutral in ("RANGE", "NEUTRAL"):
        frames = _frames(m15=neutral)
        result = engine.evaluate_candidate({"signal": "BUY"}, frames, _quant())
        assert result["approved"] is False
        assert result["reason"] == "m15_confirmation_missing_or_opposed"

    unknown = engine.evaluate_candidate(
        {"signal": "BUY"}, _frames(m15="UNKNOWN"), _quant()
    )
    assert unknown["approved"] is False
    assert unknown["reason"] == "m15_structure_unavailable"

    result = engine.evaluate_candidate(
        {"signal": "BUY"}, _frames(m15=None), _quant()
    )
    assert result["approved"] is False
    assert result["reason"] == "m15_structure_unavailable"


def test_entry_rejects_countertrend_m5_change_of_character():
    engine = MarketStructureEngine()
    result = engine.evaluate_candidate(
        {"signal": "BUY"},
        _frames(m5="TREND_UP", m5_choch="BEARISH_CHOCH"),
        _quant(),
    )
    assert result["approved"] is False
    assert result["reason"] == "m5_countertrend_change_of_character"


def test_entry_accepts_same_direction_m5_change_of_character_as_trigger():
    engine = MarketStructureEngine()
    result = engine.evaluate_candidate(
        {"signal": "BUY"},
        _frames(m5="TRANSITION_UP", m5_choch="BULLISH_CHOCH"),
        _quant(),
    )
    assert result["approved"] is True
    assert result["reason"] == (
        "confirmed_h1_m15_trend_m5_trigger_and_quant_persistence"
    )


def test_sell_entry_rejects_bullish_countertrend_m5_change_of_character():
    engine = MarketStructureEngine()
    frames = {
        "H1": {"trend": "TREND_DOWN", "bos": "BEARISH_BOS", "choch": "NONE"},
        "M15": {"trend": "TREND_DOWN", "bos": "NONE", "choch": "NONE"},
        "M5": {"trend": "TREND_DOWN", "bos": "NONE", "choch": "BULLISH_CHOCH"},
    }
    result = engine.evaluate_candidate({"signal": "SELL"}, frames, _quant())
    assert result["approved"] is False
    assert result["reason"] == "m5_countertrend_change_of_character"


def test_entry_requires_h1_and_m15_directional_alignment():
    engine = MarketStructureEngine()
    frames = _frames()
    frames["H1"]["trend"] = "TRANSITION_UP"
    result = engine.evaluate_candidate({"signal": "BUY"}, frames, _quant())
    assert result["approved"] is False
    assert result["reason"] == "h1_primary_direction_not_aligned"


def test_entry_fails_closed_when_quant_report_is_missing_or_incomplete():
    engine = MarketStructureEngine()
    for report in ({}, {"status": "insufficient_data"}):
        result = engine.evaluate_candidate({"signal": "BUY"}, _frames(), report)
        assert result["approved"] is False


def test_swing_points_require_right_hand_confirmation_and_ignore_equal_ties():
    engine = MarketStructureEngine()
    candles = [
        {"high": h, "low": l, "close": (h + l) / 2}
        for h, l in [
            (1.0, .8), (1.1, .9), (1.3, 1.0), (1.2, .95),
            (1.1, .9), (1.2, .85), (1.2, .8), (1.0, .7),
        ]
    ]
    swings = engine._find_swings(candles, left=1, right=1)
    # Index 2 is a confirmed high; equal highs at 5 and 6 are not pivots.
    assert {"index": 2, "price": 1.3} in swings["highs"]
    assert {"index": 5, "price": 1.2} not in swings["highs"]
    assert {"index": 6, "price": 1.2} not in swings["highs"]


def test_structure_returns_unknown_when_confirmed_history_is_insufficient():
    engine = MarketStructureEngine()
    report = engine._analyze_timeframe_structure(
        [{"high": 1.1, "low": 1.0, "close": 1.05}] * 20, "M5"
    )
    assert report["trend"] == "UNKNOWN"
    assert report["reason"] == "insufficient_closed_candles"
