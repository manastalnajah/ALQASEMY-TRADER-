from app.services.consensus_engine import REQUIRED_LAYERS, StrategyVote, evaluate_consensus

def make_votes(direction="BUY"):
    return [StrategyVote(layer=x, direction=direction, symbol="EURUSD", timeframe="M5",
        snapshot_id="EURUSD:M5:2026-12-05T10:00:00Z", candle_time="2026-12-05T10:00:00Z",
        ready=True) for x in REQUIRED_LAYERS]

def test_unanimous_buy_and_sell_are_approved():
    for direction in ("BUY", "SELL"):
        result = evaluate_consensus(make_votes(direction))
        assert result.approved and result.direction == direction

def test_missing_layer_blocks():
    result = evaluate_consensus(make_votes()[:-1])
    assert not result.approved and result.reason.startswith("missing_layers:")

def test_hold_vetoes():
    votes = make_votes()
    votes[0] = StrategyVote(**{**votes[0].__dict__, "direction": "HOLD"})
    result = evaluate_consensus(votes)
    assert not result.approved and result.reason == "abstention_veto"

def test_direction_conflict_blocks():
    votes = make_votes()
    votes[1] = StrategyVote(**{**votes[1].__dict__, "direction": "SELL"})
    assert evaluate_consensus(votes).reason == "direction_conflict"

def test_snapshot_mismatch_blocks():
    votes = make_votes()
    votes[0] = StrategyVote(**{**votes[0].__dict__, "snapshot_id": "other"})
    assert evaluate_consensus(votes).reason == "snapshot_mismatch_or_incomplete"

def test_unready_layer_blocks():
    votes = make_votes()
    votes[0] = StrategyVote(**{**votes[0].__dict__, "ready": False})
    assert evaluate_consensus(votes).reason == "layer_not_ready"

def test_duplicate_layer_blocks():
    votes = make_votes()
    assert evaluate_consensus(votes + [votes[0]]).reason == "duplicate_vote:regime"

def test_order_type_is_not_direction():
    votes = make_votes()
    votes[3] = StrategyVote(**{**votes[3].__dict__, "order_type": "BUY_LIMIT", "entry_price": 1.05})
    result = evaluate_consensus(votes)
    assert result.approved and result.direction == "BUY"

def test_incomplete_identity_blocks():
    votes = make_votes()
    votes[0] = StrategyVote(**{**votes[0].__dict__, "candle_time": ""})
    assert evaluate_consensus(votes).reason == "snapshot_mismatch_or_incomplete"


def test_optional_momentum_or_quant_may_abstain():
    for index in (2, 4):
        votes = make_votes()
        votes[index] = StrategyVote(**{**votes[index].__dict__, "direction": "HOLD"})
        result = evaluate_consensus(votes)
        assert result.approved and result.direction == "BUY"


def test_optional_unready_confirmation_is_treated_as_abstention():
    votes = make_votes()
    votes[4] = StrategyVote(**{**votes[4].__dict__, "direction": "HOLD", "ready": False})
    result = evaluate_consensus(votes)
    assert result.approved and result.direction == "BUY"


def test_optional_opposite_direction_still_vetoes():
    votes = make_votes()
    votes[2] = StrategyVote(**{**votes[2].__dict__, "direction": "SELL"})
    assert evaluate_consensus(votes).reason == "direction_conflict"


def test_each_core_layer_is_mandatory():
    for index in (0, 1, 3):
        votes = make_votes()
        votes[index] = StrategyVote(**{**votes[index].__dict__, "direction": "HOLD"})
        assert not evaluate_consensus(votes).approved
