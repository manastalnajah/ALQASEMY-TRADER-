from datetime import datetime, timedelta, timezone

from app.repositories.trade_repo import (
    ALLOWED_TRANSITIONS,
    FINAL_STATUSES,
    command_recovery_transition,
)


NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
MAX_AGE = timedelta(minutes=60)
LEASE = timedelta(seconds=300)


def test_unacknowledged_pending_command_expires_after_ea_ttl():
    created = NOW - timedelta(minutes=61)
    assert command_recovery_transition("pending", created, created, NOW, MAX_AGE, LEASE) == (
        "expired", "EXPIRED_BEFORE_EA_ACK"
    )


def test_processing_command_inside_history_window_is_requeued_after_lease():
    created = NOW - timedelta(minutes=10)
    updated = NOW - timedelta(minutes=6)
    assert command_recovery_transition("processing", created, updated, NOW, MAX_AGE, LEASE) == (
        "pending", "REQUEUED_AFTER_PROCESSING_LEASE_TIMEOUT"
    )


def test_processing_command_outside_history_window_is_quarantined_not_replayed():
    created = NOW - timedelta(minutes=61)
    updated = NOW - timedelta(minutes=61)
    assert command_recovery_transition("processing", created, updated, NOW, MAX_AGE, LEASE) == (
        "execution_unknown", "EXECUTION_STATUS_UNKNOWN_AFTER_COMMAND_TTL"
    )


def test_recent_processing_command_is_not_requeued():
    created = NOW - timedelta(minutes=2)
    updated = NOW - timedelta(seconds=30)
    assert command_recovery_transition("processing", created, updated, NOW, MAX_AGE, LEASE) is None


def test_execution_unknown_is_unresolved_and_can_be_reconciled():
    assert "execution_unknown" not in FINAL_STATUSES
    assert "executed" in ALLOWED_TRANSITIONS["execution_unknown"]
    assert "failed" in ALLOWED_TRANSITIONS["execution_unknown"]
    assert "pending" in ALLOWED_TRANSITIONS["processing"]


def test_requeued_pending_command_accepts_late_execution_report():
    assert "executed" in ALLOWED_TRANSITIONS["pending"]
    assert "partial" in ALLOWED_TRANSITIONS["pending"]
    assert "execution_unknown" in ALLOWED_TRANSITIONS["processing"]
