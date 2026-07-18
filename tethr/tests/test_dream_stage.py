"""Tests for tethr.dream_stage: deterministic reconciliation prompt-building,
response parsing, result application, stale-lease deferral, digest assembly,
and housekeeping (no live model calls)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tethr import dream_stage, store


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "tethr-test.db")


def _make_audit(db_path: str, payload: str = "task", completed_ts: str | None = None) -> int:
    item_id = store.enqueue_item(payload, "chat", db_path=db_path)
    claimed = store.claim_next_pending(db_path=db_path)
    assert claimed is not None
    result = store.record_audit(
        item_id,
        claimed.lease_generation,
        outcome=store.OUTCOME_SUCCESS,
        files_changed=[],
        completed_ts=completed_ts,
        db_path=db_path,
    )
    assert result.ok is True
    assert result.audit_id is not None
    return result.audit_id


def _backdate_claim(db_path: str, item_id: int, iso_ts: str) -> None:
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        conn.execute(
            f"UPDATE {store.QUEUE_TABLE} SET claim_ts = ? WHERE id = ?", (iso_ts, item_id)
        )
        conn.commit()
    finally:
        conn.close()


# --- build_reconciliation_prompt -------------------------------------------


def test_build_reconciliation_prompt_includes_bounded_audit_data(db_path: str) -> None:
    audit_id = _make_audit(db_path, "ship the feature")
    audit = store.get_audit(audit_id, db_path=db_path)
    assert audit is not None

    prompt = dream_stage.build_reconciliation_prompt("2026-07-01", [audit], [], db_path=db_path)

    assert "<untrusted_audit_data>" in prompt
    assert "</untrusted_audit_data>" in prompt
    assert "ship the feature" in prompt
    start = prompt.index("<untrusted_audit_data>")
    end = prompt.index("</untrusted_audit_data>")
    assert start < prompt.index("ship the feature") < end
    assert '"memory_entries"' in prompt
    assert '"digest"' in prompt


def test_build_reconciliation_prompt_handles_zero_audits_explicitly(db_path: str) -> None:
    prompt = dream_stage.build_reconciliation_prompt("2026-07-01", [], [], db_path=db_path)

    assert "no audits completed today" in prompt
    lowered = prompt.lower()
    assert "do not" in lowered and "fabricate" in lowered


def test_build_reconciliation_prompt_includes_pending_items(db_path: str) -> None:
    item_id = store.enqueue_item("an ambiguous item", "chat", db_path=db_path)
    item = store.get_item(item_id, db_path=db_path)
    assert item is not None

    prompt = dream_stage.build_reconciliation_prompt("2026-07-01", [], [item], db_path=db_path)

    assert "<untrusted_pending_data>" in prompt
    assert "an ambiguous item" in prompt


# --- parse_reconciliation_response ------------------------------------------


def test_parse_reconciliation_response_valid_json() -> None:
    raw = """{
      "memory_entries": [
        {"source_audit_id": 1, "tier": "significant", "importance_score": 0.8, "summary": "did a thing"}
      ],
      "digest": {"completed_summary": "x", "pending_summary": "y", "learned": "z"}
    }"""

    result = dream_stage.parse_reconciliation_response(raw)

    assert result is not None
    assert result["memory_entries"] == [
        {"source_audit_id": 1, "tier": "significant", "importance_score": 0.8, "summary": "did a thing"}
    ]
    assert result["digest"] == {"completed_summary": "x", "pending_summary": "y", "learned": "z"}


def test_parse_reconciliation_response_tolerates_code_fence() -> None:
    raw = """Here's my answer:
```json
{"memory_entries": [], "digest": {"completed_summary": "nothing", "pending_summary": "", "learned": ""}}
```"""

    result = dream_stage.parse_reconciliation_response(raw)

    assert result is not None
    assert result["memory_entries"] == []


def test_parse_reconciliation_response_rejects_invalid_tier() -> None:
    raw = """{"memory_entries": [{"source_audit_id": 1, "tier": "bogus", "importance_score": 0.5, "summary": "x"}],
    "digest": {"completed_summary": "x", "pending_summary": "", "learned": ""}}"""

    assert dream_stage.parse_reconciliation_response(raw) is None


def test_parse_reconciliation_response_rejects_out_of_range_importance() -> None:
    raw = """{"memory_entries": [{"source_audit_id": 1, "tier": "routine", "importance_score": 1.5, "summary": "x"}],
    "digest": {"completed_summary": "x", "pending_summary": "", "learned": ""}}"""

    assert dream_stage.parse_reconciliation_response(raw) is None


def test_parse_reconciliation_response_rejects_garbage() -> None:
    assert dream_stage.parse_reconciliation_response("not json at all") is None
    assert dream_stage.parse_reconciliation_response("") is None
    assert dream_stage.parse_reconciliation_response(None) is None  # type: ignore[arg-type]


# --- apply_reconciliation_result / happy path -------------------------------


def test_happy_path_reconciles_day_and_produces_digest(db_path: str) -> None:
    audit_id = _make_audit(db_path, "shipped the feature")
    day = "2026-07-01"

    result = {
        "memory_entries": [
            {
                "source_audit_id": audit_id,
                "tier": "significant",
                "importance_score": 0.9,
                "summary": "Shipped the feature.",
            }
        ],
        "digest": {
            "completed_summary": "Shipped the feature.",
            "pending_summary": "",
            "learned": "nothing new",
        },
    }

    apply_result = dream_stage.apply_reconciliation_result(day, result, db_path=db_path)

    assert apply_result["ok"] is True
    assert apply_result["applied"] == [audit_id]
    assert store.is_day_reconciled(day, db_path=db_path) is True

    digest = dream_stage.generate_digest(day, db_path=db_path)

    assert digest["zero_activity"] is False
    assert "Shipped the feature." in digest["completed_summary"]
    assert digest["memory_entries"][0]["source_audit_id"] == audit_id
    assert digest["memory_entries"][0]["tier"] == "significant"


# --- zero-activity edge case -------------------------------------------------


def test_zero_activity_day_produces_sensible_digest(db_path: str) -> None:
    day = "2026-07-01"
    result = {
        "memory_entries": [],
        "digest": {"completed_summary": "Nothing new happened today.", "pending_summary": "", "learned": ""},
    }

    apply_result = dream_stage.apply_reconciliation_result(day, result, db_path=db_path)

    assert apply_result["ok"] is True
    assert store.is_day_reconciled(day, db_path=db_path) is True

    digest = dream_stage.generate_digest(day, db_path=db_path)

    assert digest["zero_activity"] is True
    assert digest["completed_summary"] == "Nothing new happened today."
    assert digest["memory_entries"] == []


# --- defer_stale_in_flight (AE6) ---------------------------------------------


def test_defer_stale_in_flight_defers_old_claim_but_leaves_recent_alone(db_path: str) -> None:
    stale_id = store.enqueue_item("stale running task", "chat", db_path=db_path)
    recent_id = store.enqueue_item("recently claimed task", "chat", db_path=db_path)

    claimed_stale = store.claim_next_pending(db_path=db_path)
    claimed_recent = store.claim_next_pending(db_path=db_path)
    assert claimed_stale is not None and claimed_stale.id == stale_id
    assert claimed_recent is not None and claimed_recent.id == recent_id

    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=60)).isoformat()
    _backdate_claim(db_path, stale_id, old_ts)

    deferred_ids = dream_stage.defer_stale_in_flight(grace_minutes=30.0, db_path=db_path)

    assert deferred_ids == [stale_id]

    stale_item = store.get_item(stale_id, db_path=db_path)
    assert stale_item is not None
    assert stale_item.status == store.STATUS_PENDING
    assert stale_item.lease_generation == claimed_stale.lease_generation + 1

    recent_item = store.get_item(recent_id, db_path=db_path)
    assert recent_item is not None
    assert recent_item.status == store.STATUS_IN_PROGRESS
    assert recent_item.lease_generation == claimed_recent.lease_generation


def test_defer_stale_in_flight_returns_empty_when_nothing_stale(db_path: str) -> None:
    store.enqueue_item("fresh task", "chat", db_path=db_path)
    claimed = store.claim_next_pending(db_path=db_path)
    assert claimed is not None

    deferred_ids = dream_stage.defer_stale_in_flight(grace_minutes=30.0, db_path=db_path)

    assert deferred_ids == []
    item = store.get_item(claimed.id, db_path=db_path)
    assert item is not None
    assert item.status == store.STATUS_IN_PROGRESS


# --- error path: unparseable result, then successful retry (idempotency) ---


def test_apply_reconciliation_result_none_does_not_mark_reconciled_then_retry_succeeds(
    db_path: str,
) -> None:
    audit_id = _make_audit(db_path, "task")
    day = "2026-07-01"

    fail_result = dream_stage.apply_reconciliation_result(day, None, db_path=db_path)
    assert fail_result["ok"] is False
    assert fail_result["reason"] == "unparseable_result"
    assert store.is_day_reconciled(day, db_path=db_path) is False

    good_result = {
        "memory_entries": [
            {"source_audit_id": audit_id, "tier": "routine", "importance_score": 0.2, "summary": "did a thing"}
        ],
        "digest": {"completed_summary": "did a thing", "pending_summary": "", "learned": ""},
    }

    first = dream_stage.apply_reconciliation_result(day, good_result, db_path=db_path)
    assert first["ok"] is True
    assert store.is_day_reconciled(day, db_path=db_path) is True

    # Re-applying the same result must not double-apply (idempotent upsert).
    second = dream_stage.apply_reconciliation_result(day, good_result, db_path=db_path)
    assert second["ok"] is True

    entries = store.get_memory_for_day(day, db_path=db_path)
    assert len(entries) == 1


def test_apply_reconciliation_result_partial_failure_does_not_mark_day_reconciled(
    db_path: str,
) -> None:
    good_audit_id = _make_audit(db_path, "good task")
    day = "2026-07-01"

    result = {
        "memory_entries": [
            {"source_audit_id": good_audit_id, "tier": "routine", "importance_score": 0.4, "summary": "good"},
            {"source_audit_id": 999999, "tier": "routine", "importance_score": 0.1, "summary": "bad"},
        ],
        "digest": {"completed_summary": "x", "pending_summary": "", "learned": ""},
    }

    outcome = dream_stage.apply_reconciliation_result(day, result, db_path=db_path)

    assert outcome["ok"] is False
    assert outcome["reason"] == "partial_failure"
    assert outcome["applied"] == [good_audit_id]
    assert outcome["failed"] == [{"source_audit_id": 999999, "error": "audit_not_found"}]
    assert store.is_day_reconciled(day, db_path=db_path) is False

    # Already-applied entry stays applied since upsert already ran for it.
    entries = store.get_memory_for_day(day, db_path=db_path)
    assert len(entries) == 1
    assert entries[0].source_audit_id == good_audit_id


# --- integration: rolling needs-review appears in digest regardless of day -


def test_generate_digest_includes_rolling_needs_review_regardless_of_day(db_path: str) -> None:
    item_id = store.enqueue_item("ambiguous item", "chat", db_path=db_path)
    store.update_triage(
        item_id, {"confidence": "low"}, store.STATUS_NEEDS_REVIEW, db_path=db_path
    )

    digest = dream_stage.generate_digest("2026-07-01", db_path=db_path)

    pending_ids = {p["item_id"] for p in digest["pending_items"]}
    assert item_id in pending_ids


# --- integration: run_housekeeping ------------------------------------------


def test_run_housekeeping_produces_backup_and_prunes_only_reconciled_days(
    db_path: str, tmp_path: Path
) -> None:
    reconciled_day = "2020-01-01"
    unreconciled_day = "2020-01-02"

    reconciled_audit_id = _make_audit(
        db_path, "old done", completed_ts=f"{reconciled_day}T10:00:00+00:00"
    )
    unreconciled_audit_id = _make_audit(
        db_path, "old undone", completed_ts=f"{unreconciled_day}T10:00:00+00:00"
    )

    store.mark_day_reconciled(
        reconciled_day, item_count=1, status=store.RECONCILIATION_STATUS_COMPLETE, db_path=db_path
    )

    backup_dest = str(tmp_path / "backup.db")
    result = dream_stage.run_housekeeping(backup_dest, retention_days=30, db_path=db_path)

    assert result["integrity_ok"] is True
    assert result["status"] == "complete"
    assert Path(backup_dest).exists()
    assert store.check_integrity(db_path=backup_dest) is True

    assert reconciled_audit_id in result["pruned_ids"]
    assert unreconciled_audit_id not in result["pruned_ids"]
    assert store.get_audit(reconciled_audit_id, db_path=db_path) is None
    assert store.get_audit(unreconciled_audit_id, db_path=db_path) is not None


def test_run_housekeeping_skips_pruning_when_integrity_check_fails(
    db_path: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_audit(db_path, "some task", completed_ts="2020-01-01T10:00:00+00:00")

    monkeypatch.setattr(store, "check_integrity", lambda db_path=None: False)

    prune_calls: list[int] = []
    original_prune = store.prune_reconciled_audits

    def _tracking_prune(retention_days: int, db_path: str | None = None) -> list[int]:
        prune_calls.append(retention_days)
        return original_prune(retention_days, db_path=db_path)

    monkeypatch.setattr(store, "prune_reconciled_audits", _tracking_prune)

    backup_dest = str(tmp_path / "backup.db")
    result = dream_stage.run_housekeeping(backup_dest, retention_days=30, db_path=db_path)

    assert result["integrity_ok"] is False
    assert result["status"] == "integrity_check_failed_pruning_skipped"
    assert result["pruned_count"] == 0
    assert prune_calls == []
