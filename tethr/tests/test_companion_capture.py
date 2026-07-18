"""Tests for tethr.companion: direct chat capture path."""

from __future__ import annotations

from pathlib import Path

import pytest

from tethr import companion, store


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "tethr-test.db")


def test_capture_from_chat_creates_queue_item_with_chat_source(db_path: str) -> None:
    """Verify chat-captured item has source='chat' and is otherwise identical
    to a Shortcut-captured item except for the source field."""

    # Capture via chat and via shortcut for comparison
    chat_item_id = companion.capture_from_chat("buy milk", db_path=db_path)
    shortcut_item_id = store.enqueue_item("organize desk", "shortcut", db_path=db_path)

    chat_item = store.get_item(chat_item_id, db_path=db_path)
    shortcut_item = store.get_item(shortcut_item_id, db_path=db_path)

    assert chat_item is not None
    assert shortcut_item is not None

    # Verify chat item has correct source
    assert chat_item.source == "chat"
    assert shortcut_item.source == "shortcut"

    # Verify both have identical schema except for source and payload
    assert chat_item.payload == "buy milk"
    assert shortcut_item.payload == "organize desk"

    # Both should have default pending status
    assert chat_item.status == store.STATUS_PENDING
    assert shortcut_item.status == store.STATUS_PENDING

    # Both should have no triage metadata initially
    assert chat_item.triage_metadata is None
    assert shortcut_item.triage_metadata is None

    # Both should have no claim-related fields initially
    assert chat_item.claim_ts is None
    assert shortcut_item.claim_ts is None

    assert chat_item.lease_expiry_ts is None
    assert shortcut_item.lease_expiry_ts is None

    # Both should have initial lease generation of 0
    assert chat_item.lease_generation == 0
    assert shortcut_item.lease_generation == 0

    # Both should have a created_ts
    assert chat_item.created_ts
    assert shortcut_item.created_ts


def test_capture_from_chat_returns_item_id(db_path: str) -> None:
    """Verify capture_from_chat returns the created item's id."""
    item_id = companion.capture_from_chat("some task", db_path=db_path)

    assert isinstance(item_id, int)
    assert item_id > 0

    # Verify we can retrieve the item by returned id
    item = store.get_item(item_id, db_path=db_path)
    assert item is not None
    assert item.payload == "some task"


# --- get_status -----------------------------------------------------------


def test_get_status_returns_fields_for_existing_item_with_audit(db_path: str) -> None:
    """An item that exists (with an audit record) reports its state + history."""
    item_id = store.enqueue_item("ship the thing", "chat", db_path=db_path)
    claimed = store.claim_next_pending(db_path=db_path)
    assert claimed is not None and claimed.id == item_id

    result = store.record_audit(
        item_id,
        claimed.lease_generation,
        outcome=store.OUTCOME_SUCCESS,
        files_changed=["a.py", "b.py"],
        loopita_run_id="run-xyz",
        db_path=db_path,
    )
    assert result.ok

    status = companion.get_status(item_id, db_path=db_path)

    assert status["found"] is True
    assert status["item_id"] == item_id
    assert status["status"] == store.STATUS_DONE
    assert status["source"] == "chat"
    assert status["payload"] == "ship the thing"
    assert len(status["audits"]) == 1
    audit = status["audits"][0]
    assert audit["outcome"] == store.OUTCOME_SUCCESS
    assert audit["files_changed"] == ["a.py", "b.py"]
    assert audit["loopita_run_id"] == "run-xyz"


def test_get_status_nonexistent_item_returns_not_found(db_path: str) -> None:
    """A missing item id degrades to a found=False shape, not an exception."""
    status = companion.get_status(99999, db_path=db_path)

    assert status["found"] is False
    assert status["item_id"] == 99999


def test_get_status_store_busy_returns_unavailable(
    db_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A busy store surfaces as 'can't check right now', not a raised error."""

    def _boom(*args: object, **kwargs: object) -> None:
        raise store.StoreUnavailableError("database is locked")

    monkeypatch.setattr(store, "get_item", _boom)

    status = companion.get_status(1, db_path=db_path)

    assert status["available"] is False
    assert "can't check right now" in status["message"]


# --- verify_loopita_ran ---------------------------------------------------


def test_verify_loopita_ran_true_when_run_json_exists(tmp_path: Path) -> None:
    """A well-formed run.json under runs/<id>/ confirms the run executed."""
    run_id = "run-20260701-abc"
    run_dir = tmp_path / "runs" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text('{"run_id": "run-20260701-abc"}')

    assert companion.verify_loopita_ran(run_id, loopita_home=str(tmp_path)) is True


def test_verify_loopita_ran_false_when_absent(tmp_path: Path) -> None:
    """No run directory at all -> the run did not execute."""
    assert (
        companion.verify_loopita_ran("run-missing", loopita_home=str(tmp_path))
        is False
    )


def test_verify_loopita_ran_false_when_dir_exists_but_no_run_json(
    tmp_path: Path,
) -> None:
    """The run directory exists but run.json is missing -> not a real run."""
    run_id = "run-partial"
    (tmp_path / "runs" / run_id).mkdir(parents=True)

    assert companion.verify_loopita_ran(run_id, loopita_home=str(tmp_path)) is False
