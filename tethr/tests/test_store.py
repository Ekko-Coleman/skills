"""Tests for tethr.store: the SQLite-backed queue and audit store."""

from __future__ import annotations

import multiprocessing
import sqlite3
import threading
from pathlib import Path

import pytest

from tethr import store


def _claim_once_in_subprocess(
    db_path: str, barrier: "multiprocessing.synchronize.Barrier", queue: "multiprocessing.Queue"
) -> None:
    """Top-level (spawn-safe) worker: claim exactly one item, report its id.

    Runs in a separate OS process -- the real deployment shape, where the
    intake listener and companion session are distinct processes sharing the
    SQLite file. The barrier makes every process attempt the claim at the
    same instant to maximize genuine cross-process write contention.
    """
    from tethr import store as store_mod

    barrier.wait()
    item = store_mod.claim_next_pending(db_path=db_path)
    queue.put(item.id if item is not None else None)


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "tethr-test.db")


def _backdate_lease(db_path: str, item_id: int, iso_ts: str) -> None:
    """Directly manipulate lease_expiry_ts to simulate an expired lease."""
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        conn.execute(
            f"UPDATE {store.QUEUE_TABLE} SET lease_expiry_ts = ? WHERE id = ?",
            (iso_ts, item_id),
        )
        conn.commit()
    finally:
        conn.close()


def _bump_generation(db_path: str, item_id: int) -> None:
    """Directly bump lease_generation to simulate another caller reclaiming."""
    conn = sqlite3.connect(db_path, timeout=5.0)
    try:
        conn.execute(
            f"UPDATE {store.QUEUE_TABLE} SET lease_generation = lease_generation + 1 WHERE id = ?",
            (item_id,),
        )
        conn.commit()
    finally:
        conn.close()


# --- happy paths -------------------------------------------------------


def test_enqueue_item_roundtrips_with_no_metadata(db_path: str) -> None:
    item_id = store.enqueue_item("buy milk", "chat", db_path=db_path)

    item = store.get_item(item_id, db_path=db_path)

    assert item is not None
    assert item.payload == "buy milk"
    assert item.source == "chat"
    assert item.status == store.STATUS_PENDING
    assert item.triage_metadata is None
    assert item.claim_ts is None
    assert item.lease_expiry_ts is None
    assert item.lease_generation == 0
    assert item.created_ts


def test_record_audit_success_roundtrips_all_fields(db_path: str) -> None:
    item_id = store.enqueue_item("ship the feature", "chat", db_path=db_path)
    claimed = store.claim_next_pending(db_path=db_path)
    assert claimed is not None
    assert claimed.id == item_id

    result = store.record_audit(
        item_id,
        claimed.lease_generation,
        outcome=store.OUTCOME_SUCCESS,
        files_changed=["tethr/store.py"],
        started_ts="2026-07-01T10:00:00+00:00",
        completed_ts="2026-07-01T10:05:00+00:00",
        token_usage={"input": 100, "output": 50},
        transcript_ref="transcripts/abc123.jsonl",
        model_info={"model": "claude-sonnet-5"},
        runtime_info={"host": "mac-mini"},
        loopita_run_id="run-20260701-001",
        db_path=db_path,
    )

    assert result.ok is True
    assert result.audit_id is not None

    audit = store.get_audit(result.audit_id, db_path=db_path)
    assert audit is not None
    assert audit.item_id == item_id
    assert audit.lease_generation == claimed.lease_generation
    assert audit.started_ts == "2026-07-01T10:00:00+00:00"
    assert audit.completed_ts == "2026-07-01T10:05:00+00:00"
    assert audit.token_usage == {"input": 100, "output": 50}
    assert audit.transcript_ref == "transcripts/abc123.jsonl"
    assert audit.model_info == {"model": "claude-sonnet-5"}
    assert audit.runtime_info == {"host": "mac-mini"}
    assert audit.files_changed == ["tethr/store.py"]
    assert audit.outcome == store.OUTCOME_SUCCESS
    assert audit.loopita_run_id == "run-20260701-001"

    item = store.get_item(item_id, db_path=db_path)
    assert item is not None
    assert item.status == store.STATUS_DONE


def test_record_audit_failed_outcome_has_empty_files_changed(db_path: str) -> None:
    item_id = store.enqueue_item("risky task", "shortcut", db_path=db_path)
    claimed = store.claim_next_pending(db_path=db_path)
    assert claimed is not None

    result = store.record_audit(
        item_id,
        claimed.lease_generation,
        outcome=store.OUTCOME_FAILED,
        files_changed=[],
        db_path=db_path,
    )

    assert result.ok is True
    audit = store.get_audit(result.audit_id, db_path=db_path)
    assert audit is not None
    assert audit.outcome == store.OUTCOME_FAILED
    assert audit.files_changed == []

    item = store.get_item(item_id, db_path=db_path)
    assert item is not None
    assert item.status == store.STATUS_FAILED


# --- filtered queries ----------------------------------------------------


def test_query_pending_and_needs_review_filters_correctly(db_path: str) -> None:
    pending_id = store.enqueue_item("a pending item", "chat", db_path=db_path)
    review_id = store.enqueue_item("an ambiguous item", "chat", db_path=db_path)
    store.enqueue_item("another pending item", "shortcut", db_path=db_path)

    store.update_triage(
        review_id, {"confidence": "low"}, store.STATUS_NEEDS_REVIEW, db_path=db_path
    )

    pending = store.get_pending_items(db_path=db_path)
    needs_review = store.get_needs_review_items(db_path=db_path)

    pending_ids = {item.id for item in pending}
    review_ids = {item.id for item in needs_review}

    assert pending_id in pending_ids
    assert review_id not in pending_ids
    assert review_ids == {review_id}
    needs_review_item = next(i for i in needs_review if i.id == review_id)
    assert needs_review_item.triage_metadata == {"confidence": "low"}


# --- lease expiry / reclaim ------------------------------------------------


def test_reclaim_expired_reverts_lapsed_lease_but_not_active_one(
    db_path: str,
) -> None:
    expired_id = store.enqueue_item("crashed run item", "chat", db_path=db_path)
    active_id = store.enqueue_item("still running item", "chat", db_path=db_path)

    claimed_expired = store.claim_next_pending(db_path=db_path)
    claimed_active = store.claim_next_pending(db_path=db_path)
    assert claimed_expired is not None and claimed_expired.id == expired_id
    assert claimed_active is not None and claimed_active.id == active_id

    _backdate_lease(db_path, expired_id, "2000-01-01T00:00:00+00:00")

    reclaimed_ids = store.reclaim_expired(db_path=db_path)

    assert reclaimed_ids == [expired_id]

    reverted = store.get_item(expired_id, db_path=db_path)
    assert reverted is not None
    assert reverted.status == store.STATUS_PENDING
    assert reverted.claim_ts is None
    assert reverted.lease_expiry_ts is None
    assert reverted.lease_generation == claimed_expired.lease_generation + 1

    still_active = store.get_item(active_id, db_path=db_path)
    assert still_active is not None
    assert still_active.status == store.STATUS_IN_PROGRESS
    assert still_active.lease_generation == claimed_active.lease_generation


# --- stale generation rejection --------------------------------------------


def test_record_audit_rejects_stale_generation(db_path: str) -> None:
    item_id = store.enqueue_item("slow task", "chat", db_path=db_path)
    claimed = store.claim_next_pending(db_path=db_path)
    assert claimed is not None
    stale_generation = claimed.lease_generation

    # Simulate another caller reclaiming the item (generation moves on).
    _bump_generation(db_path, item_id)

    result = store.record_audit(
        item_id,
        stale_generation,
        outcome=store.OUTCOME_SUCCESS,
        files_changed=["should-not-land.txt"],
        db_path=db_path,
    )

    assert result.ok is False
    assert result.reason == "stale_generation"

    assert store.get_audits_for_item(item_id, db_path=db_path) == []

    item = store.get_item(item_id, db_path=db_path)
    assert item is not None
    assert item.status == store.STATUS_IN_PROGRESS


def test_record_audit_rejects_duplicate_at_same_generation(db_path: str) -> None:
    """A second record_audit() at the SAME still-current generation must not
    write a second audit row -- this isn't reachable via the normal claim
    state machine, but is enforced at the schema level (UNIQUE(item_id,
    lease_generation) on the audit table) as defense-in-depth."""
    item_id = store.enqueue_item("double-reported task", "chat", db_path=db_path)
    claimed = store.claim_next_pending(db_path=db_path)
    assert claimed is not None

    first = store.record_audit(
        item_id,
        claimed.lease_generation,
        outcome=store.OUTCOME_SUCCESS,
        files_changed=["a.txt"],
        db_path=db_path,
    )
    assert first.ok is True

    second = store.record_audit(
        item_id,
        claimed.lease_generation,
        outcome=store.OUTCOME_SUCCESS,
        files_changed=["b.txt"],
        db_path=db_path,
    )
    assert second.ok is False
    assert second.reason == "duplicate_audit"

    audits = store.get_audits_for_item(item_id, db_path=db_path)
    assert len(audits) == 1
    assert audits[0].files_changed == ["a.txt"]


# --- concurrency stress -----------------------------------------------------


def test_concurrent_enqueue_from_many_writers_does_not_corrupt_store(
    db_path: str,
) -> None:
    num_threads = 10
    items_per_thread = 15
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(thread_idx: int) -> None:
        try:
            for i in range(items_per_thread):
                store.enqueue_item(
                    f"item-{thread_idx}-{i}", "chat", db_path=db_path
                )
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []

    all_items: list[store.QueueItem] = []
    for status in (store.STATUS_PENDING,):
        all_items.extend(store.get_items_by_status(status, db_path=db_path))

    assert len(all_items) == num_threads * items_per_thread
    payloads = {item.payload for item in all_items}
    assert len(payloads) == num_threads * items_per_thread


def test_concurrent_claim_next_pending_never_double_claims(db_path: str) -> None:
    num_items = 20
    ids = [
        store.enqueue_item(f"claimable-{i}", "chat", db_path=db_path)
        for i in range(num_items)
    ]

    claims: list[store.QueueItem] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            item = store.claim_next_pending(db_path=db_path)
            if item is not None:
                with lock:
                    claims.append(item)
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(num_items)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    claimed_ids = [item.id for item in claims]
    assert sorted(claimed_ids) == sorted(ids)
    assert len(set(claimed_ids)) == num_items

    assert store.claim_next_pending(db_path=db_path) is None


def test_concurrent_claim_across_separate_processes_never_double_claims(
    db_path: str,
) -> None:
    """Prove claim atomicity in the real deployment shape: separate OS
    processes (not just threads) racing to claim from the shared SQLite file.

    Thread-based contention already exercises distinct connections, but the
    production topology is multiple processes (intake listener, companion
    session). This uses the 'spawn' start method explicitly so the guarantee
    is shown to rest on SQLite's OS-level file locking, independent of Python's
    GIL, and holds across process boundaries.
    """
    num_items = 20
    ids = [
        store.enqueue_item(f"proc-claimable-{i}", "chat", db_path=db_path)
        for i in range(num_items)
    ]

    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(num_items)
    queue: multiprocessing.Queue = ctx.Queue()
    procs = [
        ctx.Process(
            target=_claim_once_in_subprocess, args=(db_path, barrier, queue)
        )
        for _ in range(num_items)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=30)
        assert p.exitcode == 0

    results = [queue.get() for _ in range(num_items)]

    claimed_ids = [r for r in results if r is not None]
    assert sorted(claimed_ids) == sorted(ids)
    assert len(set(claimed_ids)) == num_items

    assert store.claim_next_pending(db_path=db_path) is None


# --- dream-stage support: memory, reconciliation marker, housekeeping ------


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


def test_upsert_memory_record_is_idempotent_on_replay(db_path: str) -> None:
    audit_id = _make_audit(db_path)

    first_id = store.upsert_memory_record(
        audit_id, "2026-07-01", "significant", "did the thing", 0.8, db_path=db_path
    )
    second_id = store.upsert_memory_record(
        audit_id, "2026-07-01", "routine", "did the thing, updated", 0.3, db_path=db_path
    )

    assert first_id == second_id
    day_entries = store.get_memory_for_day("2026-07-01", db_path=db_path)
    assert len(day_entries) == 1
    assert day_entries[0].tier == "routine"
    assert day_entries[0].summary == "did the thing, updated"
    assert day_entries[0].importance_score == 0.3


def test_get_memory_for_day_filters_correctly(db_path: str) -> None:
    audit1 = _make_audit(db_path, "t1")
    audit2 = _make_audit(db_path, "t2")

    store.upsert_memory_record(
        audit1, "2026-07-01", "significant", "day one thing", 0.9, db_path=db_path
    )
    store.upsert_memory_record(
        audit2, "2026-07-02", "routine", "day two thing", 0.2, db_path=db_path
    )

    day1_entries = store.get_memory_for_day("2026-07-01", db_path=db_path)
    day2_entries = store.get_memory_for_day("2026-07-02", db_path=db_path)

    assert [e.source_audit_id for e in day1_entries] == [audit1]
    assert [e.source_audit_id for e in day2_entries] == [audit2]


def test_mark_day_reconciled_and_is_day_reconciled(db_path: str) -> None:
    assert store.is_day_reconciled("2026-07-01", db_path=db_path) is False

    store.mark_day_reconciled(
        "2026-07-01", item_count=3, status=store.RECONCILIATION_STATUS_COMPLETE, db_path=db_path
    )
    assert store.is_day_reconciled("2026-07-01", db_path=db_path) is True

    # Upserting the marker with a non-complete status flips it back to False.
    store.mark_day_reconciled(
        "2026-07-01", item_count=0, status=store.RECONCILIATION_STATUS_PARTIAL, db_path=db_path
    )
    assert store.is_day_reconciled("2026-07-01", db_path=db_path) is False


def test_get_audits_for_day_filters_by_completed_date(db_path: str) -> None:
    item1 = _make_audit(db_path, "t1", completed_ts="2026-07-01T09:00:00+00:00")
    item2 = _make_audit(db_path, "t2", completed_ts="2026-07-02T09:00:00+00:00")

    day1_audits = store.get_audits_for_day("2026-07-01", db_path=db_path)
    day2_audits = store.get_audits_for_day("2026-07-02", db_path=db_path)

    assert [a.id for a in day1_audits] == [item1]
    assert [a.id for a in day2_audits] == [item2]


def test_force_expire_lease_pushes_item_into_reclaim_path(db_path: str) -> None:
    item_id = store.enqueue_item("running task", "chat", db_path=db_path)
    claimed = store.claim_next_pending(db_path=db_path)
    assert claimed is not None

    ok = store.force_expire_lease(item_id, db_path=db_path)
    assert ok is True

    reclaimed_ids = store.reclaim_expired(db_path=db_path)
    assert reclaimed_ids == [item_id]

    item = store.get_item(item_id, db_path=db_path)
    assert item is not None
    assert item.status == store.STATUS_PENDING
    assert item.lease_generation == claimed.lease_generation + 1


def test_force_expire_lease_returns_false_for_non_in_progress_or_missing(
    db_path: str,
) -> None:
    pending_id = store.enqueue_item("still pending", "chat", db_path=db_path)

    assert store.force_expire_lease(pending_id, db_path=db_path) is False
    assert store.force_expire_lease(999999, db_path=db_path) is False


def test_checkpoint_wal_runs_without_error(db_path: str) -> None:
    store.enqueue_item("checkpoint me", "chat", db_path=db_path)
    store.checkpoint_wal(db_path=db_path)


def test_check_integrity_returns_true_for_healthy_db(db_path: str) -> None:
    store.enqueue_item("healthy", "chat", db_path=db_path)
    assert store.check_integrity(db_path=db_path) is True


def test_backup_database_produces_valid_backup(db_path: str, tmp_path: Path) -> None:
    store.enqueue_item("backup me", "chat", db_path=db_path)
    dest = str(tmp_path / "backups" / "backup.db")

    store.backup_database(dest, db_path=db_path)

    assert Path(dest).exists()
    conn = sqlite3.connect(dest)
    try:
        row = conn.execute(f"SELECT payload FROM {store.QUEUE_TABLE}").fetchone()
        assert row[0] == "backup me"
    finally:
        conn.close()


def test_prune_reconciled_audits_only_removes_confirmed_reconciled_days(
    db_path: str,
) -> None:
    reconciled_day = "2020-01-01"
    unreconciled_day = "2020-01-02"

    reconciled_audit_id = _make_audit(
        db_path, "old reconciled task", completed_ts=f"{reconciled_day}T10:00:00+00:00"
    )
    unreconciled_audit_id = _make_audit(
        db_path, "old unreconciled task", completed_ts=f"{unreconciled_day}T10:00:00+00:00"
    )

    store.mark_day_reconciled(
        reconciled_day, item_count=1, status=store.RECONCILIATION_STATUS_COMPLETE, db_path=db_path
    )

    pruned_ids = store.prune_reconciled_audits(retention_days=30, db_path=db_path)

    assert pruned_ids == [reconciled_audit_id]
    assert store.get_audit(reconciled_audit_id, db_path=db_path) is None
    assert store.get_audit(unreconciled_audit_id, db_path=db_path) is not None


# --- activity log ------------------------------------------------------


def test_activity_event_roundtrips_with_refs(db_path: str) -> None:
    from datetime import datetime, timezone

    event_id = store.log_activity_event(
        "file_created",
        "wrote plan.md",
        refs=["/tmp/plan.md", "note-1"],
        source="companion",
        db_path=db_path,
    )

    today = datetime.now(timezone.utc).date().isoformat()
    events = store.get_activity_for_day(today, db_path=db_path)

    assert len(events) == 1
    ev = events[0]
    assert ev.id == event_id
    assert ev.kind == "file_created"
    assert ev.summary == "wrote plan.md"
    assert ev.refs == ["/tmp/plan.md", "note-1"]
    assert ev.source == "companion"


def test_activity_event_defaults_empty_refs_and_source(db_path: str) -> None:
    from datetime import datetime, timezone

    store.log_activity_event("decision_made", "chose SQLite", db_path=db_path)

    today = datetime.now(timezone.utc).date().isoformat()
    events = store.get_activity_for_day(today, db_path=db_path)

    assert len(events) == 1
    assert events[0].refs == []
    assert events[0].source == "companion"


def test_get_activity_for_day_filters_by_day(db_path: str) -> None:
    from datetime import datetime, timezone

    store.log_activity_event("idea_captured", "an idea", db_path=db_path)

    today = datetime.now(timezone.utc).date().isoformat()
    assert len(store.get_activity_for_day(today, db_path=db_path)) == 1
    assert store.get_activity_for_day("1999-12-31", db_path=db_path) == []


# --- proposals ---------------------------------------------------------


def test_stage_proposal_defaults_to_pending(db_path: str) -> None:
    pid = store.stage_proposal(
        "2026-07-20",
        "behavior",
        "Ask before archiving ideas",
        "Add an explicit confirm step to the idea-archive flow.",
        db_path=db_path,
    )

    pending = store.get_pending_proposals(db_path=db_path)

    assert len(pending) == 1
    p = pending[0]
    assert p.id == pid
    assert p.day == "2026-07-20"
    assert p.kind == "behavior"
    assert p.summary == "Ask before archiving ideas"
    assert p.detail == "Add an explicit confirm step to the idea-archive flow."
    assert p.status == store.PROPOSAL_STATUS_PENDING


def test_set_proposal_status_removes_from_pending(db_path: str) -> None:
    pid = store.stage_proposal(
        "2026-07-20", "config", "bump loop to 12m", "detail", db_path=db_path
    )

    assert store.set_proposal_status(pid, store.PROPOSAL_STATUS_APPROVED, db_path=db_path)
    assert store.get_pending_proposals(db_path=db_path) == []


def test_set_proposal_status_missing_id_returns_false(db_path: str) -> None:
    assert not store.set_proposal_status(999, store.PROPOSAL_STATUS_REJECTED, db_path=db_path)


# --- digest persistence ------------------------------------------------


def test_upsert_digest_roundtrips_sections(db_path: str) -> None:
    sections = {
        "recap": "did things",
        "decisions_needed": "none",
        "learnings": "learned things",
        "forward_nudges": "keep going",
        "connections": "x relates to y",
        "self_improvements": "wrote a memory",
    }
    store.upsert_digest("2026-07-20", sections, db_path=db_path)

    rec = store.get_digest("2026-07-20", db_path=db_path)

    assert rec is not None
    assert rec.day == "2026-07-20"
    assert rec.sections == sections


def test_upsert_digest_overwrites_same_day(db_path: str) -> None:
    store.upsert_digest("2026-07-20", {"recap": "v1"}, db_path=db_path)
    store.upsert_digest("2026-07-20", {"recap": "v2"}, db_path=db_path)

    rec = store.get_digest("2026-07-20", db_path=db_path)

    assert rec is not None
    assert rec.sections == {"recap": "v2"}
    assert len(store.get_recent_digests(10, db_path=db_path)) == 1


def test_get_digest_missing_day_returns_none(db_path: str) -> None:
    assert store.get_digest("2000-01-01", db_path=db_path) is None


def test_get_recent_digests_orders_most_recent_first_and_limits(db_path: str) -> None:
    for day in ["2026-07-18", "2026-07-19", "2026-07-20"]:
        store.upsert_digest(day, {"recap": day}, db_path=db_path)

    recent = store.get_recent_digests(2, db_path=db_path)

    assert [r.day for r in recent] == ["2026-07-20", "2026-07-19"]
