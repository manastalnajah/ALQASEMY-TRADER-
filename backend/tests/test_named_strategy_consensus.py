from app.services.named_strategy_consensus import evaluate_named_strategy_consensus


class FakeManager:
    def __init__(self, results):
        self.results = results
        self.called = []

    def execute(self, name, market):
        self.called.append(name)
        return self.results[name]


def test_all_enabled_named_strategies_must_agree():
    manager = FakeManager({
        "golden_setup": {"decision": "BUY"},
        "rsi_reversion": {"signal": "BUY"},
    })
    result = evaluate_named_strategy_consensus(manager, {"symbol": "EURUSD"},
                                               ("golden_setup", "rsi_reversion"))
    assert result.approved and result.direction == "BUY"
    assert manager.called == ["golden_setup", "rsi_reversion"]


def test_hold_or_missing_strategy_vote_vetoes():
    manager = FakeManager({"golden_setup": {"decision": "BUY"},
                           "rsi_reversion": {"signal": "HOLD"}})
    result = evaluate_named_strategy_consensus(manager, {}, ("golden_setup", "rsi_reversion"))
    assert not result.approved and result.reason == "strategy_veto:rsi_reversion"


def test_direction_conflict_vetoes():
    manager = FakeManager({"golden_setup": {"decision": "BUY"},
                           "rsi_reversion": {"signal": "SELL"}})
    result = evaluate_named_strategy_consensus(manager, {}, ("golden_setup", "rsi_reversion"))
    assert not result.approved and result.reason == "strategy_direction_conflict"


def test_pending_order_direction_is_normalized_without_losing_type():
    manager = FakeManager({"smart_limits": {"decision": "BUY_LIMIT", "entry_price": 1.1,
                                            "sl": 1.09, "tp": 1.12}})
    result = evaluate_named_strategy_consensus(manager, {}, ("smart_limits",))
    assert result.approved and result.direction == "BUY"
    assert result.order_type == "BUY_LIMIT"


def test_empty_strategy_set_fails_closed():
    result = evaluate_named_strategy_consensus(FakeManager({}), {}, ())
    assert not result.approved and result.reason == "no_enabled_strategies"


def test_invalid_strategy_protection_fails_closed():
    manager = FakeManager({"smart_limits": {"decision": "SELL_LIMIT", "sl": -1}})
    result = evaluate_named_strategy_consensus(manager, {}, ("smart_limits",))
    assert not result.approved and result.reason == "invalid_sl:smart_limits"



def test_collects_all_strategy_votes_after_first_hold_for_diagnostics():
    manager = FakeManager({
        "golden_setup": {"decision": "HOLD", "message": "trend not confirmed"},
        "rsi_reversion": {"decision": "SELL", "message": "oversold reversal"},
    })
    result = evaluate_named_strategy_consensus(
        manager, {"symbol": "EURUSD"}, ("golden_setup", "rsi_reversion")
    )
    assert not result.approved
    assert result.reason == "strategy_veto:golden_setup"
    assert manager.called == ["golden_setup", "rsi_reversion"]
    assert set(result.results) == {"golden_setup", "rsi_reversion"}
