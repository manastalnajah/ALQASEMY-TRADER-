from app.services.candidate_calibration import (
    apply_candidate_calibration,
    fit_candidate_calibration,
)


def _trade(i, *, direction="BUY", hour=9, score=72, pnl=10):
    return {
        "direction": direction,
        "entry_time": f"2025-01-02T{hour:02d}:00:00+00:00",
        "candidate_score": score,
        "net_pnl": pnl,
    }


def _signal(*, direction="BUY", hour=9, score=72):
    return {
        "direction": direction,
        "candidate_score": score,
        "entry_time": f"2025-01-03T{hour:02d}:00:00+00:00",
    }


def test_empirical_calibration_uses_direction_session_and_score_bucket():
    trades = [_trade(i, pnl=12 if i < 9 else -2) for i in range(10)]
    trades += [_trade(i, direction="SELL", hour=18, score=82, pnl=-5) for i in range(10)]
    calibration = fit_candidate_calibration(trades, min_samples=8)

    long_bucket = calibration["buckets"]["BUY|london|70-74"]
    short_bucket = calibration["buckets"]["SELL|new_york|80-84"]
    assert long_bucket["sample_count"] == 10
    assert long_bucket["eligible"] is True
    assert long_bucket["expectancy"] > 0
    assert short_bucket["eligible"] is False


def test_sparse_or_unseen_cohorts_fail_closed():
    calibration = fit_candidate_calibration([_trade(1), _trade(2)], min_samples=8)
    filtered, stats = apply_candidate_calibration(
        [_signal(), _signal(direction="SELL", hour=18, score=82)], calibration
    )
    assert filtered == [None, None]
    assert stats["rejected_signals"] == 2
    assert stats["unseen_cohort_rejections"] == 2


def test_calibrated_signal_carries_train_only_empirical_metrics():
    calibration = fit_candidate_calibration([_trade(i) for i in range(10)], min_samples=8)
    filtered, stats = apply_candidate_calibration([_signal(hour=11)], calibration)
    assert filtered[0]["calibration_eligible"] is True
    assert filtered[0]["calibration_sample_count"] == 10
    assert filtered[0]["calibration_level"] == "exact"
    assert filtered[0]["empirical_expectancy"] > 0
    assert stats["accepted_signals"] == 1


def test_sparse_score_bucket_backs_off_to_profitable_direction_session():
    # Each score bucket is too sparse by itself, but the same directional
    # London setup has enough completed evidence when pooled at the parent level.
    trades = [
        _trade(i, score=72 if i < 6 else 82, pnl=8)
        for i in range(12)
    ]
    calibration = fit_candidate_calibration(trades, min_samples=8)
    filtered, stats = apply_candidate_calibration([_signal(score=72)], calibration)
    assert filtered[0]["calibration_eligible"] is True
    assert filtered[0]["calibration_level"] == "direction_session"
    assert filtered[0]["calibration_sample_count"] == 12
    assert stats["accepted_by_calibration_level"] == {"direction_session": 1}


def test_sufficiently_sampled_losing_exact_bucket_cannot_be_rescued_by_parent():
    trades = [_trade(i, score=72, pnl=-10) for i in range(8)]
    trades += [_trade(i, score=82, pnl=50) for i in range(4)]
    calibration = fit_candidate_calibration(trades, min_samples=8)
    filtered, stats = apply_candidate_calibration([_signal(score=72)], calibration)
    assert filtered == [None]
    assert stats["rejection_reasons"]["observed_cohort_not_profitable"] == 1


def test_calibration_rejects_naive_timestamps_and_nonfinite_training_values():
    trades = [
        {**_trade(1), "entry_time": "2025-01-02T09:00:00"},
        {**_trade(2), "net_pnl": float("nan")},
    ]
    calibration = fit_candidate_calibration(trades, min_samples=1)
    assert calibration["training_trade_count"] == 0



def test_profitable_buy_history_never_calibrates_an_unseen_sell_candidate():
    training = [_trade(i, direction="BUY", pnl=20) for i in range(25)]
    calibration = fit_candidate_calibration(training, min_samples=8)
    filtered, stats = apply_candidate_calibration(
        [_signal(direction="SELL")], calibration
    )
    assert filtered == [None]
    assert stats["rejection_reasons"]["insufficient_training_evidence"] == 1
