"""Tests for tethr.dream_stage: deterministic reconciliation prompt-building,
response parsing, result application, stale-lease deferral, digest assembly,
and housekeeping (no live model calls)."""

from __future__ import annotations

import json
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


def test_build_reconciliation_prompt_includes_activity_and_prior_context(db_path: str) -> None:
    store.log_activity_event(
        "idea_captured", "captured a napkin idea", refs=["idea-7"], db_path=db_path
    )
    day = datetime.now(timezone.utc).date().isoformat()
    activity = store.get_activity_for_day(day, db_path=db_path)
    store.upsert_digest(
        "2026-06-30",
        {
            "recap": "yesterday's recap",
            "learnings": "a prior learning",
            "connections": "",
        },
        db_path=db_path,
    )
    prior = store.get_recent_digests(7, db_path=db_path)

    prompt = dream_stage.build_reconciliation_prompt(
        "2026-07-01", [], [], activity_events=activity, recent_digests=prior, db_path=db_path
    )

    assert "<untrusted_activity_data>" in prompt
    assert "captured a napkin idea" in prompt
    assert "<prior_context>" in prompt
    assert "yesterday's recap" in prompt
    # New six-section output shape is described in the instructions.
    assert '"durable_memory"' in prompt
    assert '"proposals"' in prompt
    assert '"self_improvements"' in prompt


def test_build_reconciliation_prompt_empty_activity_and_context_are_explicit(db_path: str) -> None:
    prompt = dream_stage.build_reconciliation_prompt("2026-07-01", [], [], db_path=db_path)

    assert "no activity-log events recorded today" in prompt
    assert "no prior-day context available" in prompt


# --- parse_reconciliation_response ------------------------------------------


# A fully-populated, valid six-section reconciliation response (new shape).
_FULL_DIGEST = {
    "recap": "r",
    "decisions_needed": "d",
    "learnings": "l",
    "forward_nudges": "f",
    "connections": "c",
    "self_improvements": "s",
}


def test_parse_reconciliation_response_valid_json() -> None:
    raw = """{
      "memory_entries": [
        {"source_audit_id": 1, "tier": "significant", "importance_score": 0.8, "summary": "did a thing"}
      ],
      "durable_memory": [
        {"name": "prefers-additive-memory", "description": "user pref",
         "memory_type": "user", "body": "Keep memory additive. See [[dream-cycle]].",
         "links": ["dream-cycle"]}
      ],
      "proposals": [
        {"kind": "config", "summary": "bump loop interval", "detail": "10m -> 12m"}
      ],
      "digest": {"recap": "r", "decisions_needed": "d", "learnings": "l",
                 "forward_nudges": "f", "connections": "c", "self_improvements": "s"}
    }"""

    result = dream_stage.parse_reconciliation_response(raw)

    assert result is not None
    assert result["memory_entries"] == [
        {"source_audit_id": 1, "tier": "significant", "importance_score": 0.8, "summary": "did a thing"}
    ]
    assert result["durable_memory"][0]["name"] == "prefers-additive-memory"
    assert result["durable_memory"][0]["links"] == ["dream-cycle"]
    assert result["proposals"][0]["kind"] == "config"
    assert result["digest"] == _FULL_DIGEST


def test_parse_reconciliation_response_tolerates_code_fence() -> None:
    raw = (
        "Here's my answer:\n```json\n"
        '{"memory_entries": [], "digest": {"recap": "nothing", "decisions_needed": "",'
        ' "learnings": "", "forward_nudges": "", "connections": "", "self_improvements": ""}}\n'
        "```"
    )

    result = dream_stage.parse_reconciliation_response(raw)

    assert result is not None
    assert result["memory_entries"] == []
    # Absent durable_memory / proposals default to empty lists.
    assert result["durable_memory"] == []
    assert result["proposals"] == []


def test_parse_reconciliation_response_rejects_invalid_tier() -> None:
    raw = (
        '{"memory_entries": [{"source_audit_id": 1, "tier": "bogus", "importance_score": 0.5,'
        ' "summary": "x"}], "digest": {"recap": "x", "decisions_needed": "", "learnings": "",'
        ' "forward_nudges": "", "connections": "", "self_improvements": ""}}'
    )

    assert dream_stage.parse_reconciliation_response(raw) is None


def test_parse_reconciliation_response_rejects_out_of_range_importance() -> None:
    raw = (
        '{"memory_entries": [{"source_audit_id": 1, "tier": "routine", "importance_score": 1.5,'
        ' "summary": "x"}], "digest": {"recap": "x", "decisions_needed": "", "learnings": "",'
        ' "forward_nudges": "", "connections": "", "self_improvements": ""}}'
    )

    assert dream_stage.parse_reconciliation_response(raw) is None


def test_parse_reconciliation_response_rejects_missing_digest_section() -> None:
    # "connections" omitted -> the whole result is rejected.
    raw = (
        '{"memory_entries": [], "digest": {"recap": "x", "decisions_needed": "",'
        ' "learnings": "", "forward_nudges": "", "self_improvements": ""}}'
    )

    assert dream_stage.parse_reconciliation_response(raw) is None


def test_parse_reconciliation_response_rejects_bad_memory_type() -> None:
    raw = json.dumps(
        {
            "memory_entries": [],
            "durable_memory": [
                {
                    "name": "x",
                    "description": "d",
                    "memory_type": "not_a_type",
                    "body": "b",
                    "links": [],
                }
            ],
            "digest": _FULL_DIGEST,
        }
    )

    assert dream_stage.parse_reconciliation_response(raw) is None


def test_parse_reconciliation_response_rejects_bad_proposal_kind() -> None:
    raw = json.dumps(
        {
            "memory_entries": [],
            "proposals": [{"kind": "nonsense", "summary": "s", "detail": "d"}],
            "digest": _FULL_DIGEST,
        }
    )

    assert dream_stage.parse_reconciliation_response(raw) is None


def test_parse_reconciliation_response_rejects_non_list_durable_memory() -> None:
    raw = json.dumps(
        {"memory_entries": [], "durable_memory": {"nope": 1}, "digest": _FULL_DIGEST}
    )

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


# --- Phase 4: durable memory files + staged proposals + digest persistence ---


def _new_shape_result(audit_id: int) -> dict:
    return {
        "memory_entries": [
            {
                "source_audit_id": audit_id,
                "tier": "significant",
                "importance_score": 0.9,
                "summary": "Shipped the dream-cycle upgrade.",
            }
        ],
        "durable_memory": [
            {
                "name": "prefers-additive-memory",
                "description": "User wants memory writes additive and reversible.",
                "memory_type": "user",
                "body": "Keep memory additive. Relates to [[dream-cycle-v2]].",
                "links": ["dream-cycle-v2"],
            }
        ],
        "proposals": [
            {
                "kind": "config",
                "summary": "Bump queue loop interval",
                "detail": "Move the self-wake loop from 10m to 12m.",
            }
        ],
        "digest": {
            "recap": "Shipped the upgrade.",
            "decisions_needed": "Approve the loop-interval change.",
            "learnings": "Additive memory is safer.",
            "forward_nudges": "Restart the companion to adopt.",
            "connections": "Ties to yesterday's store work.",
            "self_improvements": "Wrote 1 memory, staged 1 proposal.",
        },
    }


def test_apply_auto_writes_memory_file_with_frontmatter_and_index(
    db_path: str, tmp_path: Path
) -> None:
    audit_id = _make_audit(db_path, "ship it")
    mem_dir = tmp_path / "memory"

    outcome = dream_stage.apply_reconciliation_result(
        "2026-07-20", _new_shape_result(audit_id), db_path=db_path, memory_dir=str(mem_dir)
    )

    assert outcome["ok"] is True
    assert len(outcome["memory_files_written"]) == 1

    mem_file = mem_dir / "prefers-additive-memory.md"
    assert mem_file.exists()
    contents = mem_file.read_text(encoding="utf-8")
    assert "name: prefers-additive-memory" in contents
    assert "description: User wants memory writes additive and reversible." in contents
    assert "type: user" in contents
    assert "[[dream-cycle-v2]]" in contents  # connections use [[links]]

    index = (mem_dir / "MEMORY.md").read_text(encoding="utf-8")
    assert "[prefers-additive-memory](prefers-additive-memory.md)" in index


def test_apply_stages_proposals_as_pending_without_writing_files(
    db_path: str, tmp_path: Path
) -> None:
    audit_id = _make_audit(db_path, "ship it")
    mem_dir = tmp_path / "memory"

    outcome = dream_stage.apply_reconciliation_result(
        "2026-07-20", _new_shape_result(audit_id), db_path=db_path, memory_dir=str(mem_dir)
    )

    assert outcome["proposals_staged"] == 1
    pending = store.get_pending_proposals(db_path=db_path)
    assert len(pending) == 1
    assert pending[0].kind == "config"
    assert pending[0].status == store.PROPOSAL_STATUS_PENDING
    # A proposal is NOT written to the memory dir -- only durable memory is.
    assert not (mem_dir / "bump-queue-loop-interval.md").exists()


def test_apply_persists_six_section_digest(db_path: str, tmp_path: Path) -> None:
    audit_id = _make_audit(db_path, "ship it")

    dream_stage.apply_reconciliation_result(
        "2026-07-20",
        _new_shape_result(audit_id),
        db_path=db_path,
        memory_dir=str(tmp_path / "memory"),
    )

    rec = store.get_digest("2026-07-20", db_path=db_path)
    assert rec is not None
    assert set(rec.sections.keys()) == set(dream_stage.DIGEST_SECTIONS)
    assert rec.sections["recap"] == "Shipped the upgrade."


def test_apply_reapply_is_idempotent_for_proposals_and_files(
    db_path: str, tmp_path: Path
) -> None:
    audit_id = _make_audit(db_path, "ship it")
    mem_dir = tmp_path / "memory"
    result = _new_shape_result(audit_id)

    dream_stage.apply_reconciliation_result(
        "2026-07-20", result, db_path=db_path, memory_dir=str(mem_dir)
    )
    dream_stage.apply_reconciliation_result(
        "2026-07-20", result, db_path=db_path, memory_dir=str(mem_dir)
    )

    # Proposal not double-staged; memory index has a single pointer line.
    assert len(store.get_pending_proposals(db_path=db_path)) == 1
    index_lines = [
        ln
        for ln in (mem_dir / "MEMORY.md").read_text(encoding="utf-8").splitlines()
        if "prefers-additive-memory.md" in ln
    ]
    assert len(index_lines) == 1


def test_apply_partial_failure_writes_no_memory_files_or_proposals(
    db_path: str, tmp_path: Path
) -> None:
    good_audit_id = _make_audit(db_path, "good task")
    mem_dir = tmp_path / "memory"
    result = _new_shape_result(good_audit_id)
    # Inject a bad audit id so the memory-entries loop fails partway.
    result["memory_entries"].append(
        {"source_audit_id": 999999, "tier": "routine", "importance_score": 0.1, "summary": "bad"}
    )

    outcome = dream_stage.apply_reconciliation_result(
        "2026-07-20", result, db_path=db_path, memory_dir=str(mem_dir)
    )

    assert outcome["ok"] is False
    assert outcome["reason"] == "partial_failure"
    assert outcome["memory_files_written"] == []
    assert outcome["proposals_staged"] == 0
    assert store.get_pending_proposals(db_path=db_path) == []
    assert not mem_dir.exists() or list(mem_dir.glob("*.md")) == []
    assert store.get_digest("2026-07-20", db_path=db_path) is None


def test_apply_sanitizes_memory_name_against_path_traversal(
    db_path: str, tmp_path: Path
) -> None:
    audit_id = _make_audit(db_path, "ship it")
    mem_dir = tmp_path / "memory"
    result = _new_shape_result(audit_id)
    result["durable_memory"][0]["name"] = "../../etc/evil"

    outcome = dream_stage.apply_reconciliation_result(
        "2026-07-20", result, db_path=db_path, memory_dir=str(mem_dir)
    )

    assert outcome["ok"] is True
    # The file lands inside mem_dir with a sanitized slug, never outside it.
    written = outcome["memory_files_written"]
    assert len(written) == 1
    assert str(mem_dir) in written[0]
    assert not (tmp_path.parent / "etc" / "evil.md").exists()


# --- Phase 5: rolling digest view + weekly synthesis -------------------------


def test_generate_digest_surfaces_sections_and_pending_proposals(
    db_path: str, tmp_path: Path
) -> None:
    audit_id = _make_audit(db_path, "ship it")
    dream_stage.apply_reconciliation_result(
        "2026-07-20", _new_shape_result(audit_id), db_path=db_path, memory_dir=str(tmp_path / "m")
    )

    digest = dream_stage.generate_digest("2026-07-20", db_path=db_path)

    assert digest["sections"]["recap"] == "Shipped the upgrade."
    assert len(digest["pending_proposals"]) == 1
    assert digest["pending_proposals"][0]["kind"] == "config"


def test_generate_digest_includes_rolling_prior_days(db_path: str) -> None:
    store.upsert_digest("2026-07-18", {"recap": "day 18"}, db_path=db_path)
    store.upsert_digest("2026-07-19", {"recap": "day 19"}, db_path=db_path)

    digest = dream_stage.generate_digest("2026-07-19", db_path=db_path, rolling_days=7)

    recent_days = {r["day"] for r in digest["recent_digests"]}
    assert {"2026-07-18", "2026-07-19"} <= recent_days


def test_generate_digest_zero_activity_still_plain(db_path: str) -> None:
    digest = dream_stage.generate_digest("2026-07-20", db_path=db_path)

    assert digest["zero_activity"] is True
    assert digest["completed_summary"] == "Nothing new happened today."
    assert digest["sections"] is None
    assert digest["pending_proposals"] == []


def test_generate_weekly_synthesis_aggregates_window(db_path: str) -> None:
    store.upsert_digest(
        "2026-07-18",
        {"connections": "A links B", "self_improvements": "wrote memory x",
         "learnings": "l1", "recap": "", "decisions_needed": "", "forward_nudges": ""},
        db_path=db_path,
    )
    store.upsert_digest(
        "2026-07-20",
        {"connections": "B links C", "self_improvements": "", "learnings": "l2",
         "recap": "", "decisions_needed": "", "forward_nudges": ""},
        db_path=db_path,
    )
    # A digest outside the 7-day window must be excluded.
    store.upsert_digest("2026-07-01", {"connections": "old"}, db_path=db_path)

    synth = dream_stage.generate_weekly_synthesis("2026-07-20", days=7, db_path=db_path)

    assert synth["empty"] is False
    assert synth["days_covered"] == ["2026-07-18", "2026-07-20"]
    connection_texts = {c["text"] for c in synth["connections"]}
    assert connection_texts == {"A links B", "B links C"}
    assert len(synth["self_improvements"]) == 1  # only the non-empty one


def test_generate_weekly_synthesis_empty_window_reports_plainly(db_path: str) -> None:
    synth = dream_stage.generate_weekly_synthesis("2026-07-20", days=7, db_path=db_path)

    assert synth["empty"] is True
    assert synth["days_covered"] == []
    assert synth["connections"] == []


# --- spec integration: a simulated mixed day end-to-end ----------------------


def test_simulated_mixed_day_end_to_end(db_path: str, tmp_path: Path) -> None:
    """Spec's acceptance test: a day with audits + activity-log events + a
    prior digest reconciles into all six sections, memory-tier entries land as
    files while a behavior proposal only stages."""
    day = "2026-07-20"
    mem_dir = tmp_path / "memory"

    # 1. A real task was audited, plus chat-side activity the audit can't see.
    audit_id = _make_audit(db_path, "consolidated a skill")
    store.log_activity_event("skill_changed", "reinstalled loopita", db_path=db_path)
    store.log_activity_event(
        "correction_received", "user corrected the digest tone", db_path=db_path
    )
    # 2. Prior-day context exists for cross-day synthesis.
    store.upsert_digest("2026-07-19", {"recap": "set up the store"}, db_path=db_path)

    # 3. The prompt carries all of it.
    audit = store.get_audit(audit_id, db_path=db_path)
    activity = store.get_activity_for_day(day, db_path=db_path)
    prior = store.get_recent_digests(7, db_path=db_path)
    prompt = dream_stage.build_reconciliation_prompt(
        day, [audit], [], activity_events=activity, recent_digests=prior, db_path=db_path
    )
    assert "consolidated a skill" in prompt
    assert "reinstalled loopita" in prompt
    assert "set up the store" in prompt

    # 4. The session's reasoned response (simulated): one durable memory
    #    (auto-apply) and one BEHAVIOR proposal (must only stage).
    result = {
        "memory_entries": [
            {"source_audit_id": audit_id, "tier": "significant",
             "importance_score": 0.8, "summary": "Consolidated the loopita skill."}
        ],
        "durable_memory": [
            {"name": "digest-tone", "description": "Preferred digest tone.",
             "memory_type": "feedback", "body": "Keep the digest terse. See [[dream-cycle-v2]].",
             "links": ["dream-cycle-v2"]}
        ],
        "proposals": [
            {"kind": "behavior", "summary": "Confirm before reinstalling skills",
             "detail": "Add a confirm step to skill reinstalls."}
        ],
        "digest": {
            "recap": "Consolidated a skill; reinstalled loopita.",
            "decisions_needed": "Approve the skill-reinstall confirm step.",
            "learnings": "Skill changes should be visible in the digest.",
            "forward_nudges": "Watch for the tone correction to stick.",
            "connections": "Builds on yesterday's store work.",
            "self_improvements": "Wrote 1 memory; staged 1 behavior proposal.",
        },
    }
    parsed = dream_stage.parse_reconciliation_response(json.dumps(result))
    assert parsed is not None

    outcome = dream_stage.apply_reconciliation_result(
        day, parsed, db_path=db_path, memory_dir=str(mem_dir)
    )
    assert outcome["ok"] is True

    # 5. Durable memory landed as a file; the behavior proposal only staged.
    assert (mem_dir / "digest-tone.md").exists()
    assert not (mem_dir / "confirm-before-reinstalling-skills.md").exists()
    pending = store.get_pending_proposals(db_path=db_path)
    assert len(pending) == 1 and pending[0].kind == "behavior"

    # 6. The digest surfaces all six sections and the staged proposal.
    digest = dream_stage.generate_digest(day, db_path=db_path)
    assert set(digest["sections"].keys()) == set(dream_stage.DIGEST_SECTIONS)
    assert len(digest["pending_proposals"]) == 1
    assert any(r["day"] == "2026-07-19" for r in digest["recent_digests"])
