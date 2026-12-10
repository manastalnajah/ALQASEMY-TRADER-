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
    signals = [
        {
            "direction": "BUY", "candidate_score": 72,
            "entry_time": "2025-01-02T10:00:00+00:00",
        },
        {
            "direction": "SELL", "candidate_score": 82,
            "entry_time": "2025-01-02T18:00:00+00:00",
        },
    ]
    filtered, stats = apply_candidate_calibration(signals, calibration)
    assert filtered == [None, None]
    assert stats["rejected_signals"] == 2
    assert stats["unseen_cohort_rejections"] == 1


def test_calibrated_signal_carries_train_only_empirical_metrics():
    calibration = fit_candidate_calibration([_trade(i) for i in range(10)], min_samples=8)
    signal = {
        "direction": "BUY", "candidate_score": 72,
        "entry_time": "2025-01-02T11:00:00+00:00",
    }
    filtered, stats = apply_candidate_calibration([signal], calibration)
    assert filtered[0]["calibration_eligible"] is True
    assert filtered[0]["calibration_sample_count"] == 10
    assert filtered[0]["empirical_expectancy"] > 0
    assert stats["accepted_signals"] == 1
