from datetime import datetime, timedelta, timezone

from app.repositories.position_command_repo import (
    ACTIVE_STATUSES,
    ALLOWED_TRANSITIONS,
    FINAL_STATUSES,
    position_command_timeout_transition,
)


NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def test_unacknowledged_position_command_expires():
    created = NOW - timedelta(minutes=6)
    assert position_command_timeout_transition(
        "pending", created, created, NOW - timedelta(seconds=1),
        NOW, timedelta(minutes=5), timedelta(minutes=5),
    ) == ("expired", "POSITION_COMMAND_EXPIRED_BEFORE_ACK")


def test_ambiguous_processing_position_command_is_quarantined_not_replayed():
    created = NOW - timedelta(minutes=10)
    updated = NOW - timedelta(minutes=6)
    assert position_command_timeout_transition(
        "processing", created, updated, None,
        NOW, timedelta(minutes=5), timedelta(minutes=5),
    ) == ("execution_unknown", "POSITION_COMMAND_EXECUTION_STATUS_UNKNOWN")


def test_unknown_position_command_blocks_new_management_until_reconciled():
    assert "execution_unknown" in ACTIVE_STATUSES
    assert "execution_unknown" not in FINAL_STATUSES
    assert "executed" in ALLOWED_TRANSITIONS["execution_unknown"]
    assert "partial" in ALLOWED_TRANSITIONS["execution_unknown"]



def test_position_manager_does_not_hide_open_positions_by_symbol():
    from pathlib import Path

    source = (Path(__file__).parents[1] / "app" / "services" / "position_manager.py").read_text(encoding="utf-8")
    fetch_source = source[source.index("async def _fetch_open_positions"):source.index("# معالجة صفقة واحدة")]
    assert "symbol IN" not in fetch_source
    assert "blocked:CONTRACT_UNAVAILABLE" in source
    assert 'summary["errors"].append(f"ticket={pos.ticket}: {result[8:]}")' in source
