"""Tests for tethr.companion.log_activity: the activity-log capture helper."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from tethr import companion, store


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "tethr-test.db")


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def test_log_activity_writes_event_readable_from_store(db_path: str) -> None:
    event_id = companion.log_activity(
        "idea_captured",
        "captured a dream-cycle idea",
        refs=["idea-42"],
        db_path=db_path,
    )

    events = store.get_activity_for_day(_today(), db_path=db_path)

    assert len(events) == 1
    ev = events[0]
    assert ev.id == event_id
    assert ev.kind == "idea_captured"
    assert ev.summary == "captured a dream-cycle idea"
    assert ev.refs == ["idea-42"]
    assert ev.source == "companion"


def test_log_activity_defaults_source_and_refs(db_path: str) -> None:
    companion.log_activity("decision_made", "chose additive memory", db_path=db_path)

    ev = store.get_activity_for_day(_today(), db_path=db_path)[0]

    assert ev.source == "companion"
    assert ev.refs == []


def test_log_activity_rejects_unknown_kind(db_path: str) -> None:
    with pytest.raises(ValueError, match="unknown activity kind"):
        companion.log_activity("not_a_real_kind", "nope", db_path=db_path)

    # Nothing should have been written on the rejected call.
    assert store.get_activity_for_day(_today(), db_path=db_path) == []


def test_all_valid_kinds_are_accepted(db_path: str) -> None:
    for kind in sorted(companion.VALID_ACTIVITY_KINDS):
        companion.log_activity(kind, f"a {kind} event", db_path=db_path)

    events = store.get_activity_for_day(_today(), db_path=db_path)
    assert {e.kind for e in events} == set(companion.VALID_ACTIVITY_KINDS)
