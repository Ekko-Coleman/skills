"""SQLite-backed queue and audit store.

Single source of truth for Tethr's durable state: the intake queue (raw
captures through triage through completion) and the audit trail for
completed processing runs. Every writer (intake listener, chat capture,
the companion/orchestrator session, dream-stage) and reader goes through
this module.

Concurrency model: SQLite in WAL mode, one writer at a time. Writes go
through a shared retry-with-backoff wrapper that absorbs expected lock
contention between the intake listener and the companion/orchestrator
session. Reads use a shorter busy-timeout and do NOT retry indefinitely --
a caller like a status lookup gets ``StoreUnavailableError`` instead of
hanging, and can degrade to "can't check right now."

Claiming a queue item (``claim_next_pending``) increments a per-item
lease generation. ``reclaim_expired`` reverts items whose lease has
lapsed back to pending and bumps the generation again at reclaim time
(not at the next claim) -- so a stale run's generation is invalidated
the moment its lease expires, whether or not anyone has re-claimed the
item yet. ``record_audit`` checks the generation it was handed against
the current generation on the row and rejects (without writing anything)
if they no longer match, which is what stops a slow-but-not-crashed run
from clobbering whoever reclaimed the item.
"""

from __future__ import annotations

import functools
import json
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar

from tethr import config

STATUS_PENDING = "pending"
STATUS_NEEDS_REVIEW = "needs_review"
STATUS_IN_PROGRESS = "in_progress"
STATUS_DONE = "done"
STATUS_FAILED = "failed"

OUTCOME_SUCCESS = "success"
OUTCOME_FAILED = "failed"

DEFAULT_LEASE_MINUTES = 10.0
WRITE_CONNECT_TIMEOUT_SECONDS = 5.0
READ_CONNECT_TIMEOUT_SECONDS = 2.0
MAX_WRITE_RETRIES = 5
INITIAL_RETRY_DELAY_SECONDS = 0.05

QUEUE_TABLE = config.QUEUE_TABLE
AUDIT_TABLE = config.AUDIT_TABLE
MEMORY_TABLE = "memory"
RECONCILIATION_TABLE = "reconciliation"
ACTIVITY_TABLE = "activity_log"
PROPOSAL_TABLE = "proposal"
DIGEST_TABLE = "digest"

RECONCILIATION_STATUS_COMPLETE = "complete"
RECONCILIATION_STATUS_PARTIAL = "partial"

PROPOSAL_STATUS_PENDING = "pending"
PROPOSAL_STATUS_APPROVED = "approved"
PROPOSAL_STATUS_REJECTED = "rejected"

F = TypeVar("F", bound=Callable[..., Any])


class StoreUnavailableError(Exception):
    """A read could not complete because the store was locked/busy."""


@dataclass
class QueueItem:
    id: int
    payload: str
    source: str
    status: str
    triage_metadata: Optional[dict[str, Any]]
    created_ts: str
    claim_ts: Optional[str]
    lease_expiry_ts: Optional[str]
    lease_generation: int


@dataclass
class AuditRecord:
    id: int
    item_id: int
    lease_generation: int
    started_ts: Optional[str]
    completed_ts: Optional[str]
    token_usage: Optional[dict[str, Any]]
    transcript_ref: Optional[str]
    model_info: Optional[dict[str, Any]]
    runtime_info: Optional[dict[str, Any]]
    files_changed: list[str]
    outcome: str
    loopita_run_id: Optional[str]


@dataclass
class AuditWriteResult:
    ok: bool
    reason: Optional[str] = None
    audit_id: Optional[int] = None
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoryRecord:
    id: int
    source_audit_id: int
    day: str
    tier: str
    summary: str
    importance_score: float
    created_ts: str


@dataclass
class ActivityEvent:
    """One structured companion-side action captured for reconciliation.

    The reliable backbone of the "what actually happened today" signal:
    the live session appends one of these per meaningful action (file
    created, idea captured, decision made, correction received, skill
    changed, task audited, external action) via ``companion.log_activity``.
    """

    id: int
    ts: str
    kind: str
    summary: str
    refs: list[str]
    source: str


@dataclass
class Proposal:
    """A staged self-improvement that changes behavior/config/permission/code.

    Never auto-applied -- surfaced in the morning digest and applied only on
    explicit user approval (``set_proposal_status``). Durable, additive
    memory (learnings/prefs/connections) is NOT staged this way; it is
    auto-written as memory files instead.
    """

    id: int
    day: str
    kind: str
    summary: str
    detail: str
    status: str
    created_ts: str


@dataclass
class DigestRecord:
    """The persisted six-section reconciliation prose for a single day.

    Fixes the v1 limitation where digest prose was parsed then discarded --
    persisting it is what makes a rolling multi-day synthesis possible.
    """

    day: str
    sections: dict[str, Any]
    created_ts: str


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_lock_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _with_write_retry(func: F) -> F:
    """Retry a write function with backoff on lock/busy contention.

    Each retry re-invokes the whole function, which opens a fresh
    connection -- this is the single shared retry policy every write
    function in this module applies.
    """

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        delay = INITIAL_RETRY_DELAY_SECONDS
        last_exc: Optional[sqlite3.OperationalError] = None
        for _ in range(MAX_WRITE_RETRIES):
            try:
                return func(*args, **kwargs)
            except sqlite3.OperationalError as exc:
                if not _is_lock_error(exc):
                    raise
                last_exc = exc
                time.sleep(delay)
                delay *= 2
        assert last_exc is not None
        raise last_exc

    return wrapper  # type: ignore[return-value]


def _with_read_guard(func: F) -> F:
    """Convert a lock/busy timeout on a read into StoreUnavailableError."""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except sqlite3.OperationalError as exc:
            if _is_lock_error(exc):
                raise StoreUnavailableError(str(exc)) from exc
            raise

    return wrapper  # type: ignore[return-value]


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {QUEUE_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            payload TEXT NOT NULL,
            source TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '{STATUS_PENDING}',
            triage_metadata TEXT,
            created_ts TEXT NOT NULL,
            claim_ts TEXT,
            lease_expiry_ts TEXT,
            lease_generation INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{QUEUE_TABLE}_status ON {QUEUE_TABLE}(status)"
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{QUEUE_TABLE}_lease "
        f"ON {QUEUE_TABLE}(status, lease_expiry_ts)"
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {AUDIT_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL REFERENCES {QUEUE_TABLE}(id),
            lease_generation INTEGER NOT NULL,
            started_ts TEXT,
            completed_ts TEXT,
            token_usage TEXT,
            transcript_ref TEXT,
            model_info TEXT,
            runtime_info TEXT,
            files_changed TEXT NOT NULL,
            outcome TEXT NOT NULL,
            loopita_run_id TEXT
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{AUDIT_TABLE}_item_id ON {AUDIT_TABLE}(item_id)"
    )
    # Defense-in-depth: a duplicate record_audit() call for the same item at
    # the same still-current generation isn't reachable via the normal claim
    # state machine (a successful audit write flips status away from
    # in_progress, so the item can't be re-claimed at that generation), but
    # this closes the gap at the schema level rather than relying solely on
    # callers behaving correctly.
    conn.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{AUDIT_TABLE}_item_gen "
        f"ON {AUDIT_TABLE}(item_id, lease_generation)"
    )
    # Canonical, tiered memory. source_audit_id is deliberately a plain
    # UNIQUE idempotency key rather than a FOREIGN KEY REFERENCES audit(id):
    # dream-stage's own housekeeping (prune_reconciled_audits) intentionally
    # deletes raw audit rows once they've been distilled into a memory row,
    # and a hard FK would make that deletion fail under foreign_keys=ON.
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {MEMORY_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_audit_id INTEGER NOT NULL UNIQUE,
            day TEXT NOT NULL,
            tier TEXT NOT NULL,
            summary TEXT NOT NULL,
            importance_score REAL NOT NULL,
            created_ts TEXT NOT NULL
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{MEMORY_TABLE}_day ON {MEMORY_TABLE}(day)"
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {RECONCILIATION_TABLE} (
            day TEXT PRIMARY KEY,
            completed_ts TEXT NOT NULL,
            item_count INTEGER NOT NULL,
            status TEXT NOT NULL
        )
        """
    )
    # Append-only structured activity log: the reliable "what happened today"
    # backbone that reconciliation reads alongside audits. refs is a JSON list.
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ACTIVITY_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL,
            refs TEXT NOT NULL,
            source TEXT NOT NULL
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{ACTIVITY_TABLE}_ts ON {ACTIVITY_TABLE}(ts)"
    )
    # Staged self-improvement proposals (behavior/config/permission/code).
    # Human-gated: written pending, applied only on explicit approval.
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {PROPOSAL_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            day TEXT NOT NULL,
            kind TEXT NOT NULL,
            summary TEXT NOT NULL,
            detail TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '{PROPOSAL_STATUS_PENDING}',
            created_ts TEXT NOT NULL
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{PROPOSAL_TABLE}_status ON {PROPOSAL_TABLE}(status)"
    )
    # Persisted six-section reconciliation prose, one row per day, so a
    # rolling multi-day synthesis can read prior days back.
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {DIGEST_TABLE} (
            day TEXT PRIMARY KEY,
            sections TEXT NOT NULL,
            created_ts TEXT NOT NULL
        )
        """
    )


def _connect(db_path: str, timeout: float) -> sqlite3.Connection:
    parent = Path(db_path).parent
    if str(parent) not in ("", "."):
        parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=timeout, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={int(timeout * 1000)}")
    conn.execute("PRAGMA foreign_keys=ON")
    _ensure_schema(conn)
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    """Create the schema if it doesn't already exist."""
    conn = _connect(db_path or config.DB_PATH, WRITE_CONNECT_TIMEOUT_SECONDS)
    conn.close()


def _row_to_queue_item(row: sqlite3.Row) -> QueueItem:
    raw_meta = row["triage_metadata"]
    return QueueItem(
        id=row["id"],
        payload=row["payload"],
        source=row["source"],
        status=row["status"],
        triage_metadata=json.loads(raw_meta) if raw_meta is not None else None,
        created_ts=row["created_ts"],
        claim_ts=row["claim_ts"],
        lease_expiry_ts=row["lease_expiry_ts"],
        lease_generation=row["lease_generation"],
    )


def _row_to_audit_record(row: sqlite3.Row) -> AuditRecord:
    def _load(col: str) -> Optional[dict[str, Any]]:
        raw = row[col]
        return json.loads(raw) if raw is not None else None

    return AuditRecord(
        id=row["id"],
        item_id=row["item_id"],
        lease_generation=row["lease_generation"],
        started_ts=row["started_ts"],
        completed_ts=row["completed_ts"],
        token_usage=_load("token_usage"),
        transcript_ref=row["transcript_ref"],
        model_info=_load("model_info"),
        runtime_info=_load("runtime_info"),
        files_changed=json.loads(row["files_changed"]),
        outcome=row["outcome"],
        loopita_run_id=row["loopita_run_id"],
    )


def _row_to_memory_record(row: sqlite3.Row) -> MemoryRecord:
    return MemoryRecord(
        id=row["id"],
        source_audit_id=row["source_audit_id"],
        day=row["day"],
        tier=row["tier"],
        summary=row["summary"],
        importance_score=row["importance_score"],
        created_ts=row["created_ts"],
    )


def _row_to_activity_event(row: sqlite3.Row) -> ActivityEvent:
    return ActivityEvent(
        id=row["id"],
        ts=row["ts"],
        kind=row["kind"],
        summary=row["summary"],
        refs=json.loads(row["refs"]),
        source=row["source"],
    )


def _row_to_proposal(row: sqlite3.Row) -> Proposal:
    return Proposal(
        id=row["id"],
        day=row["day"],
        kind=row["kind"],
        summary=row["summary"],
        detail=row["detail"],
        status=row["status"],
        created_ts=row["created_ts"],
    )


def _row_to_digest_record(row: sqlite3.Row) -> DigestRecord:
    return DigestRecord(
        day=row["day"],
        sections=json.loads(row["sections"]),
        created_ts=row["created_ts"],
    )


# --- writes ---------------------------------------------------------------


@_with_write_retry
def _enqueue_item_impl(db_path: str, payload: str, source: str, status: str) -> int:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        cur = conn.execute(
            f"""
            INSERT INTO {QUEUE_TABLE}
                (payload, source, status, triage_metadata, created_ts,
                 claim_ts, lease_expiry_ts, lease_generation)
            VALUES (?, ?, ?, NULL, ?, NULL, NULL, 0)
            """,
            (payload, source, status, _now_iso()),
        )
        return cur.lastrowid
    finally:
        conn.close()


def enqueue_item(
    payload: str,
    source: str,
    status: str = STATUS_PENDING,
    db_path: Optional[str] = None,
) -> int:
    """Append a raw captured item to the queue. Returns the new item id."""
    return _enqueue_item_impl(db_path or config.DB_PATH, payload, source, status)


@_with_write_retry
def _update_triage_impl(
    db_path: str, item_id: int, triage_metadata: dict[str, Any], status: str
) -> bool:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        cur = conn.execute(
            f"UPDATE {QUEUE_TABLE} SET triage_metadata = ?, status = ? WHERE id = ?",
            (json.dumps(triage_metadata), status, item_id),
        )
        return cur.rowcount > 0
    finally:
        conn.close()


def update_triage(
    item_id: int,
    triage_metadata: dict[str, Any],
    status: str,
    db_path: Optional[str] = None,
) -> bool:
    """Write triage classification/enrichment metadata and a new status."""
    return _update_triage_impl(
        db_path or config.DB_PATH, item_id, triage_metadata, status
    )


@_with_write_retry
def _claim_next_pending_impl(
    db_path: str, lease_minutes: float
) -> Optional[QueueItem]:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        now = datetime.now(timezone.utc)
        claim_ts = now.isoformat()
        lease_expiry_ts = (now + timedelta(minutes=lease_minutes)).isoformat()
        row = conn.execute(
            f"""
            UPDATE {QUEUE_TABLE}
            SET status = ?, claim_ts = ?, lease_expiry_ts = ?,
                lease_generation = lease_generation + 1
            WHERE id = (
                SELECT id FROM {QUEUE_TABLE}
                WHERE status = ?
                ORDER BY created_ts ASC, id ASC
                LIMIT 1
            )
            RETURNING id, payload, source, status, triage_metadata,
                      created_ts, claim_ts, lease_expiry_ts, lease_generation
            """,
            (STATUS_IN_PROGRESS, claim_ts, lease_expiry_ts, STATUS_PENDING),
        ).fetchone()
        return _row_to_queue_item(row) if row is not None else None
    finally:
        conn.close()


def claim_next_pending(
    lease_minutes: float = DEFAULT_LEASE_MINUTES, db_path: Optional[str] = None
) -> Optional[QueueItem]:
    """Atomically claim the oldest pending item, or None if none pending.

    Sets status to in-progress, sets claim/lease-expiry timestamps, and
    increments the item's lease generation. The single UPDATE...RETURNING
    statement is atomic under SQLite's single-writer semantics, so
    concurrent callers cannot double-claim the same row.
    """
    return _claim_next_pending_impl(db_path or config.DB_PATH, lease_minutes)


@_with_write_retry
def _reclaim_expired_impl(db_path: str) -> list[int]:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        now = _now_iso()
        rows = conn.execute(
            f"""
            UPDATE {QUEUE_TABLE}
            SET status = ?, claim_ts = NULL, lease_expiry_ts = NULL,
                lease_generation = lease_generation + 1
            WHERE status = ? AND lease_expiry_ts IS NOT NULL AND lease_expiry_ts < ?
            RETURNING id
            """,
            (STATUS_PENDING, STATUS_IN_PROGRESS, now),
        ).fetchall()
        return [row["id"] for row in rows]
    finally:
        conn.close()


def reclaim_expired(db_path: Optional[str] = None) -> list[int]:
    """Revert items whose lease has expired back to pending.

    Bumps each reclaimed item's lease generation immediately (at reclaim
    time, not at the next claim), so a still-running-but-actually-stale
    run's generation is invalidated the moment its lease lapses, even
    before anyone re-claims the item. Returns the ids reclaimed.
    """
    return _reclaim_expired_impl(db_path or config.DB_PATH)


@_with_write_retry
def _record_audit_impl(
    db_path: str,
    item_id: int,
    lease_generation: int,
    started_ts: Optional[str],
    completed_ts: Optional[str],
    token_usage: Optional[dict[str, Any]],
    transcript_ref: Optional[str],
    model_info: Optional[dict[str, Any]],
    runtime_info: Optional[dict[str, Any]],
    files_changed: list[str],
    outcome: str,
    loopita_run_id: Optional[str],
) -> AuditWriteResult:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            f"SELECT lease_generation FROM {QUEUE_TABLE} WHERE id = ?", (item_id,)
        ).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            return AuditWriteResult(ok=False, reason="item_not_found")
        current_generation = row["lease_generation"]
        if current_generation != lease_generation:
            conn.execute("ROLLBACK")
            return AuditWriteResult(
                ok=False,
                reason="stale_generation",
                fields={"current_generation": current_generation},
            )
        cur = conn.execute(
            f"""
            INSERT INTO {AUDIT_TABLE}
                (item_id, lease_generation, started_ts, completed_ts,
                 token_usage, transcript_ref, model_info, runtime_info,
                 files_changed, outcome, loopita_run_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item_id,
                lease_generation,
                started_ts,
                completed_ts,
                json.dumps(token_usage) if token_usage is not None else None,
                transcript_ref,
                json.dumps(model_info) if model_info is not None else None,
                json.dumps(runtime_info) if runtime_info is not None else None,
                json.dumps(files_changed),
                outcome,
                loopita_run_id,
            ),
        )
        new_status = STATUS_DONE if outcome == OUTCOME_SUCCESS else STATUS_FAILED
        conn.execute(
            f"UPDATE {QUEUE_TABLE} SET status = ? WHERE id = ?", (new_status, item_id)
        )
        conn.execute("COMMIT")
        return AuditWriteResult(ok=True, audit_id=cur.lastrowid)
    except sqlite3.IntegrityError:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return AuditWriteResult(ok=False, reason="duplicate_audit")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()


def record_audit(
    item_id: int,
    lease_generation: int,
    *,
    outcome: str,
    files_changed: list[str],
    started_ts: Optional[str] = None,
    completed_ts: Optional[str] = None,
    token_usage: Optional[dict[str, Any]] = None,
    transcript_ref: Optional[str] = None,
    model_info: Optional[dict[str, Any]] = None,
    runtime_info: Optional[dict[str, Any]] = None,
    loopita_run_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> AuditWriteResult:
    """Write a completion audit record for a claimed run.

    Rejected (no audit row written, no queue row modified) if
    ``lease_generation`` no longer matches the item's current generation
    -- i.e. the item was reclaimed by someone else while this caller was
    still running. Check ``result.ok`` and ``result.reason`` rather than
    catching an exception.
    """
    return _record_audit_impl(
        db_path or config.DB_PATH,
        item_id,
        lease_generation,
        started_ts,
        completed_ts,
        token_usage,
        transcript_ref,
        model_info,
        runtime_info,
        files_changed,
        outcome,
        loopita_run_id,
    )


@_with_write_retry
def _upsert_memory_record_impl(
    db_path: str,
    source_audit_id: int,
    day: str,
    tier: str,
    summary: str,
    importance_score: float,
) -> int:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        cur = conn.execute(
            f"""
            INSERT INTO {MEMORY_TABLE}
                (source_audit_id, day, tier, summary, importance_score, created_ts)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_audit_id) DO UPDATE SET
                day = excluded.day,
                tier = excluded.tier,
                summary = excluded.summary,
                importance_score = excluded.importance_score
            RETURNING id
            """,
            (source_audit_id, day, tier, summary, importance_score, _now_iso()),
        )
        return cur.fetchone()["id"]
    finally:
        conn.close()


def upsert_memory_record(
    source_audit_id: int,
    day: str,
    tier: str,
    summary: str,
    importance_score: float,
    db_path: Optional[str] = None,
) -> int:
    """Idempotently upsert a canonical memory record keyed on source_audit_id.

    Replaying the same audit id (e.g. a retried dream-stage reconciliation)
    updates the existing row rather than inserting a duplicate. Returns the
    memory row id.
    """
    return _upsert_memory_record_impl(
        db_path or config.DB_PATH, source_audit_id, day, tier, summary, importance_score
    )


@_with_write_retry
def _mark_day_reconciled_impl(
    db_path: str, day: str, item_count: int, status: str
) -> None:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        conn.execute(
            f"""
            INSERT INTO {RECONCILIATION_TABLE} (day, completed_ts, item_count, status)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(day) DO UPDATE SET
                completed_ts = excluded.completed_ts,
                item_count = excluded.item_count,
                status = excluded.status
            """,
            (day, _now_iso(), item_count, status),
        )
    finally:
        conn.close()


def mark_day_reconciled(
    day: str, item_count: int, status: str, db_path: Optional[str] = None
) -> None:
    """Write/upsert the day's reconciliation marker row.

    Callers MUST only call this AFTER all of that day's canonical memory
    writes (``upsert_memory_record``) for the day are confirmed -- this
    function itself does not enforce that ordering; the caller
    (``dream_stage.apply_reconciliation_result``) does.
    """
    _mark_day_reconciled_impl(db_path or config.DB_PATH, day, item_count, status)


@_with_write_retry
def _force_expire_lease_impl(db_path: str, item_id: int) -> bool:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        past_ts = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        cur = conn.execute(
            f"""
            UPDATE {QUEUE_TABLE}
            SET lease_expiry_ts = ?
            WHERE id = ? AND status = ?
            """,
            (past_ts, item_id, STATUS_IN_PROGRESS),
        )
        return cur.rowcount > 0
    finally:
        conn.close()


def force_expire_lease(item_id: int, db_path: Optional[str] = None) -> bool:
    """Push an in-progress item's lease into the past.

    Exists only so dream-stage can push an item whose lease is still
    technically valid, but has been running past the grace period, into the
    SAME reclaim path ``reclaim_expired()`` already handles correctly --
    this does not itself revert the item or bump its generation; callers
    must still call ``reclaim_expired()`` afterward. Returns False if the
    item doesn't exist or isn't currently in-progress.
    """
    return _force_expire_lease_impl(db_path or config.DB_PATH, item_id)


@_with_write_retry
def _checkpoint_wal_impl(db_path: str) -> None:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


def checkpoint_wal(db_path: Optional[str] = None) -> None:
    """Run a WAL checkpoint(TRUNCATE) so the WAL file doesn't grow unboundedly."""
    _checkpoint_wal_impl(db_path or config.DB_PATH)


@_with_write_retry
def _backup_database_impl(db_path: str, dest_path: str) -> None:
    parent = Path(dest_path).parent
    if str(parent) not in ("", "."):
        parent.mkdir(parents=True, exist_ok=True)
    src_conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        dest_conn = sqlite3.connect(dest_path)
        try:
            src_conn.backup(dest_conn)
        finally:
            dest_conn.close()
    finally:
        src_conn.close()


def backup_database(dest_path: str, db_path: Optional[str] = None) -> None:
    """Back up the database to dest_path using SQLite's online backup API.

    Uses ``sqlite3.Connection.backup()`` rather than a naive file copy, so
    the WAL/shared-memory sidecar state is folded into a single, consistent
    destination file rather than left inconsistent across separate copies.
    """
    _backup_database_impl(db_path or config.DB_PATH, dest_path)


@_with_write_retry
def _prune_reconciled_audits_impl(db_path: str, retention_days: int) -> list[int]:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        cutoff = (
            datetime.now(timezone.utc) - timedelta(days=retention_days)
        ).date().isoformat()
        rows = conn.execute(
            f"""
            DELETE FROM {AUDIT_TABLE}
            WHERE completed_ts IS NOT NULL
              AND date(completed_ts) < date(?)
              AND date(completed_ts) IN (
                  SELECT day FROM {RECONCILIATION_TABLE} WHERE status = ?
              )
            RETURNING id
            """,
            (cutoff, RECONCILIATION_STATUS_COMPLETE),
        ).fetchall()
        return [row["id"] for row in rows]
    finally:
        conn.close()


def prune_reconciled_audits(retention_days: int, db_path: Optional[str] = None) -> list[int]:
    """Delete audit rows older than retention_days whose day is confirmed reconciled.

    Never prunes a day that isn't already marked ``complete`` in the
    reconciliation-marker table, even if it's past the retention window --
    per the plan's explicit ordering requirement that raw audit rows are
    only pruned once safely distilled into canonical memory. Returns the
    deleted audit ids.
    """
    return _prune_reconciled_audits_impl(db_path or config.DB_PATH, retention_days)


@_with_write_retry
def _log_activity_event_impl(
    db_path: str, kind: str, summary: str, refs: list[str], source: str
) -> int:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        cur = conn.execute(
            f"""
            INSERT INTO {ACTIVITY_TABLE} (ts, kind, summary, refs, source)
            VALUES (?, ?, ?, ?, ?)
            """,
            (_now_iso(), kind, summary, json.dumps(refs), source),
        )
        return cur.lastrowid
    finally:
        conn.close()


def log_activity_event(
    kind: str,
    summary: str,
    refs: Optional[list[str]] = None,
    source: str = "companion",
    db_path: Optional[str] = None,
) -> int:
    """Append one structured activity event. Returns the new event id.

    This store layer does not validate ``kind`` -- callers
    (``companion.log_activity``) own the enum, mirroring how the store
    accepts tier/status strings without judging them.
    """
    return _log_activity_event_impl(
        db_path or config.DB_PATH, kind, summary, refs or [], source
    )


@_with_write_retry
def _stage_proposal_impl(
    db_path: str, day: str, kind: str, summary: str, detail: str
) -> int:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        cur = conn.execute(
            f"""
            INSERT INTO {PROPOSAL_TABLE} (day, kind, summary, detail, status, created_ts)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (day, kind, summary, detail, PROPOSAL_STATUS_PENDING, _now_iso()),
        )
        return cur.lastrowid
    finally:
        conn.close()


def stage_proposal(
    day: str, kind: str, summary: str, detail: str, db_path: Optional[str] = None
) -> int:
    """Stage a self-improvement proposal as pending. Returns the new id.

    Never applies anything -- it only records the proposal so the digest can
    surface it and the user can approve or reject it later.
    """
    return _stage_proposal_impl(db_path or config.DB_PATH, day, kind, summary, detail)


@_with_write_retry
def _set_proposal_status_impl(db_path: str, proposal_id: int, status: str) -> bool:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        cur = conn.execute(
            f"UPDATE {PROPOSAL_TABLE} SET status = ? WHERE id = ?",
            (status, proposal_id),
        )
        return cur.rowcount > 0
    finally:
        conn.close()


def set_proposal_status(
    proposal_id: int, status: str, db_path: Optional[str] = None
) -> bool:
    """Transition a staged proposal (e.g. to approved/rejected on user action).

    Returns False if no proposal with that id exists.
    """
    return _set_proposal_status_impl(db_path or config.DB_PATH, proposal_id, status)


@_with_write_retry
def _clear_pending_proposals_for_day_impl(db_path: str, day: str) -> int:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        cur = conn.execute(
            f"DELETE FROM {PROPOSAL_TABLE} WHERE day = ? AND status = ?",
            (day, PROPOSAL_STATUS_PENDING),
        )
        return cur.rowcount
    finally:
        conn.close()


def clear_pending_proposals_for_day(day: str, db_path: Optional[str] = None) -> int:
    """Delete a day's still-pending proposals so re-reconciliation is idempotent.

    Only ``pending`` proposals for the given day are removed -- ones the user
    has already ``approved``/``rejected`` are left untouched. Returns the count
    deleted. Callers re-stage the day's proposals immediately after, so a
    retried reconciliation never accumulates duplicates.
    """
    return _clear_pending_proposals_for_day_impl(db_path or config.DB_PATH, day)


@_with_write_retry
def _upsert_digest_impl(db_path: str, day: str, sections: dict[str, Any]) -> None:
    conn = _connect(db_path, WRITE_CONNECT_TIMEOUT_SECONDS)
    try:
        conn.execute(
            f"""
            INSERT INTO {DIGEST_TABLE} (day, sections, created_ts)
            VALUES (?, ?, ?)
            ON CONFLICT(day) DO UPDATE SET
                sections = excluded.sections,
                created_ts = excluded.created_ts
            """,
            (day, json.dumps(sections), _now_iso()),
        )
    finally:
        conn.close()


def upsert_digest(
    day: str, sections: dict[str, Any], db_path: Optional[str] = None
) -> None:
    """Idempotently persist a day's six-section digest prose.

    Re-running reconciliation for the same day overwrites the row rather
    than duplicating it, mirroring ``mark_day_reconciled``'s upsert shape.
    """
    _upsert_digest_impl(db_path or config.DB_PATH, day, sections)


# --- reads ------------------------------------------------------------------


@_with_read_guard
def get_item(item_id: int, db_path: Optional[str] = None) -> Optional[QueueItem]:
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        row = conn.execute(
            f"SELECT * FROM {QUEUE_TABLE} WHERE id = ?", (item_id,)
        ).fetchone()
        return _row_to_queue_item(row) if row is not None else None
    finally:
        conn.close()


@_with_read_guard
def get_items_by_status(
    status: str, db_path: Optional[str] = None
) -> list[QueueItem]:
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        rows = conn.execute(
            f"SELECT * FROM {QUEUE_TABLE} WHERE status = ? ORDER BY created_ts ASC, id ASC",
            (status,),
        ).fetchall()
        return [_row_to_queue_item(row) for row in rows]
    finally:
        conn.close()


def get_pending_items(db_path: Optional[str] = None) -> list[QueueItem]:
    return get_items_by_status(STATUS_PENDING, db_path=db_path)


def get_needs_review_items(db_path: Optional[str] = None) -> list[QueueItem]:
    return get_items_by_status(STATUS_NEEDS_REVIEW, db_path=db_path)


@_with_read_guard
def get_audit(audit_id: int, db_path: Optional[str] = None) -> Optional[AuditRecord]:
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        row = conn.execute(
            f"SELECT * FROM {AUDIT_TABLE} WHERE id = ?", (audit_id,)
        ).fetchone()
        return _row_to_audit_record(row) if row is not None else None
    finally:
        conn.close()


@_with_read_guard
def get_audits_for_item(
    item_id: int, db_path: Optional[str] = None
) -> list[AuditRecord]:
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        rows = conn.execute(
            f"SELECT * FROM {AUDIT_TABLE} WHERE item_id = ? ORDER BY id ASC",
            (item_id,),
        ).fetchall()
        return [_row_to_audit_record(row) for row in rows]
    finally:
        conn.close()


@_with_read_guard
def get_audits_for_day(day: str, db_path: Optional[str] = None) -> list[AuditRecord]:
    """Audits whose completed_ts falls on the given day (SQLite's date())."""
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        rows = conn.execute(
            f"SELECT * FROM {AUDIT_TABLE} WHERE date(completed_ts) = ? ORDER BY id ASC",
            (day,),
        ).fetchall()
        return [_row_to_audit_record(row) for row in rows]
    finally:
        conn.close()


@_with_read_guard
def get_memory_for_day(day: str, db_path: Optional[str] = None) -> list[MemoryRecord]:
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        rows = conn.execute(
            f"SELECT * FROM {MEMORY_TABLE} WHERE day = ? ORDER BY id ASC",
            (day,),
        ).fetchall()
        return [_row_to_memory_record(row) for row in rows]
    finally:
        conn.close()


@_with_read_guard
def is_day_reconciled(day: str, db_path: Optional[str] = None) -> bool:
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        row = conn.execute(
            f"SELECT status FROM {RECONCILIATION_TABLE} WHERE day = ?",
            (day,),
        ).fetchone()
        return row is not None and row["status"] == RECONCILIATION_STATUS_COMPLETE
    finally:
        conn.close()


@_with_read_guard
def check_integrity(db_path: Optional[str] = None) -> bool:
    """Run PRAGMA integrity_check and report whether it returned "ok"."""
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return row is not None and row[0] == "ok"
    finally:
        conn.close()


@_with_read_guard
def get_activity_for_day(day: str, db_path: Optional[str] = None) -> list[ActivityEvent]:
    """Activity events whose ts falls on the given day (SQLite's date())."""
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        rows = conn.execute(
            f"SELECT * FROM {ACTIVITY_TABLE} WHERE date(ts) = ? ORDER BY id ASC",
            (day,),
        ).fetchall()
        return [_row_to_activity_event(row) for row in rows]
    finally:
        conn.close()


@_with_read_guard
def get_pending_proposals(db_path: Optional[str] = None) -> list[Proposal]:
    """All staged proposals still awaiting a decision, oldest first."""
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        rows = conn.execute(
            f"SELECT * FROM {PROPOSAL_TABLE} WHERE status = ? ORDER BY id ASC",
            (PROPOSAL_STATUS_PENDING,),
        ).fetchall()
        return [_row_to_proposal(row) for row in rows]
    finally:
        conn.close()


@_with_read_guard
def get_digest(day: str, db_path: Optional[str] = None) -> Optional[DigestRecord]:
    """The persisted digest for a single day, or None if not reconciled yet."""
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        row = conn.execute(
            f"SELECT * FROM {DIGEST_TABLE} WHERE day = ?", (day,)
        ).fetchone()
        return _row_to_digest_record(row) if row is not None else None
    finally:
        conn.close()


@_with_read_guard
def get_recent_digests(n_days: int, db_path: Optional[str] = None) -> list[DigestRecord]:
    """The most recent ``n_days`` persisted digests, most-recent day first.

    Feeds the rolling multi-day synthesis window. Ordered by ``day`` DESC so
    the caller can take a window ending "today"; reverse it for chronological
    presentation.
    """
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        rows = conn.execute(
            f"SELECT * FROM {DIGEST_TABLE} ORDER BY day DESC LIMIT ?",
            (n_days,),
        ).fetchall()
        return [_row_to_digest_record(row) for row in rows]
    finally:
        conn.close()


@_with_read_guard
def get_digests_in_range(
    start_day: str, end_day: str, db_path: Optional[str] = None
) -> list[DigestRecord]:
    """Persisted digests with ``start_day <= day <= end_day``, chronological.

    The date-windowed primitive the weekly synthesis needs -- unlike
    ``get_recent_digests`` (a plain most-recent-N), this bounds a specific
    week regardless of any later days already reconciled.
    """
    conn = _connect(db_path or config.DB_PATH, READ_CONNECT_TIMEOUT_SECONDS)
    try:
        rows = conn.execute(
            f"SELECT * FROM {DIGEST_TABLE} WHERE day >= ? AND day <= ? ORDER BY day ASC",
            (start_day, end_day),
        ).fetchall()
        return [_row_to_digest_record(row) for row in rows]
    finally:
        conn.close()
