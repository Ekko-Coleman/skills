---
title: "feat: Tethr v1 — companion, queue, and memory pipeline"
type: feat
status: active
date: 2026-07-01
origin: docs/brainstorms/2026-07-01-tethr-requirements.md
deepened: 2026-07-01
revised: 2026-07-01
---

# feat: Tethr v1 — companion, queue, and memory pipeline

## Summary

Tethr's v1 pipeline is built as a Python-based, SQLite-backed local system: **one persistent companion/orchestrator session** handles chat, capture, and task processing — invoking the `loopita` skill by name for complex work, whose disposable sub-agent contexts do the heavy lifting and report back minimal signal, keeping the main session's own context small. A durable SQLite queue is fed by direct chat and an iOS Shortcut; triage classifies and enriches queued items; a nightly dream-stage pass (run inside the same session on a self-scheduled wake) reconciles the day into tiered memory and a morning digest. It resolves the requirements doc's deferred technical questions (backing store, memory-sharing mechanism, subagent invocation contract) using current Claude Code capabilities rather than the assumptions in the original spec.

> **Revision note (2026-07-01):** this plan originally called for a *separate, detached, headless* (`claude -p`) processor process invoking `loopita`, distinct from the companion session — see the Problem Frame below for that research. During implementation kickoff the user corrected this: the intended design is a single persistent, interactive session that is simultaneously the companion and the processing orchestrator. This is reflected throughout the doc below (Key Technical Decisions, the flow diagram, Requirements, Actors, Key Flows, Acceptance Examples, and Implementation Units U6/U7, which now merge the old U6 "detached processor" and U7 "companion runtime" into one unit). One direct consequence: the headless-loopita risk named in the original Risks & Dependencies and Open Questions sections is **moot, not resolved empirically** — loopita now only ever runs interactively, exactly as its own documentation describes, so that uncertainty no longer applies. A new, smaller uncertainty replaces it: whether Claude Code's own `/loop` + `ScheduleWakeup` self-pacing reliably wakes a `claude --bg`-launched, long-idle, terminal-detached session (see the updated Open Questions).

---

## Problem Frame

The requirements doc (see origin) established Tethr's product shape but explicitly deferred several technical questions to planning: the queue backing store, the task metadata schema, how the companion session and detached processor actually share memory, and how a headless processor reliably invokes `loopita`. Research during this planning pass also surfaced that one of the origin doc's stated mechanisms — invoking `loopita` via a `/loopita` slash command — does not exist; `loopita` is a plain Claude Code skill activated by description-matching, with no bundled command. Left unresolved, these gaps would leave an implementer guessing at exactly the pieces that determine whether Tethr's core reliability bet ("tasks pushed in actually get processed correctly") holds up in practice.

---

## Key Technical Decisions

- **Queue and audit backing store: SQLite, single file, WAL mode.** At personal single-user scale, SQLite gives durability and queryability with no additional infrastructure to run or maintain, and doubles as the audit-record store. Community consensus research found no credible case for Redis/a database server at this scale; file-based queues without SQL were rejected because triage's enrichment metadata (R4) needs to be queryable, not just stored.
- **Shortcut intake goes through a durable local listener, not Claude Code's Channels feature.** Channels can push events into an already-running session, but Anthropic's own documentation confirms events are dropped silently with no error if the target session isn't listening at delivery time. That directly conflicts with the "nothing gets lost" reliability bet, so v1 uses a small local HTTP listener that synchronously writes to the SQLite queue before acknowledging the Shortcut. Channels remains a candidate for a *future* low-latency companion-chat enhancement (see Scope Boundaries), not the durability-critical path.
- **`loopita` is invoked explicitly by name, not via implicit skill-matching, from inside the one persistent companion/orchestrator session.** (Revised — see revision note above.) There is no separate detached or headless processor. The same interactive session you chat with also processes the queue: when it picks up an item complex enough to need decomposition, it explicitly names and invokes `loopita`, which spawns its own `Task`/`Workflow` sub-agents to do the work in disposable contexts. Because the session is always interactive, the headless-skill-discovery uncertainty the original research surfaced (implicit matching not guaranteed to fire non-interactively, fast/deterministic scripted-run mode skipping skill discovery) simply doesn't apply — `loopita` runs exactly the way its own documentation describes.
- **The companion/orchestrator session runs as a background-managed process with Remote Control enabled, not a bare foreground terminal.** A bare interactive session ends the moment its terminal closes; Claude Code's background-session supervisor plus Remote Control keeps the session reachable across disconnects and reboots, which is what "always-on" and mobile access actually require in practice (a >10 minute total network outage will still end a session — this is a known, accepted limitation, not something v1 works around). This one session is now also responsible for queue processing (see above), not just chat.
- **Within the session, heavy task work happens in loopita's disposable sub-agent contexts — only a small signal crosses back to the main thread.** This follows Anthropic's own sub-agent context-engineering guidance, now applied *intra-session* rather than via a separate process: the orchestrator claims a queue item, hands the work to `loopita` (or handles it directly if trivial), and only loopita's/the sub-agent's final summary re-enters the main session's context before it writes the audit record. This is what keeps the always-on companion's context from bloating under processing volume (the actual intent behind requirement R5), without needing a second OS process. Sub-agents spawned for processing do not write to the store directly; only the orchestrator's own tool functions (`claim_next_pending()`, `record_audit()`) touch SQLite, keeping writes serialized within the session.
- **Dream-stage reconciliation uses a two-store pattern: a staging store (the day's raw activity) reconciled nightly into a canonical, tiered memory store.** This mirrors published prior-art designs for LLM memory consolidation (staging vs. canonical stores, importance-scored retention, explicit pruning) rather than inventing tier semantics from scratch, and gives concrete shape to the requirements doc's "tiered memory" language. Dream-stage also now runs inside the same persistent session, triggered by a nightly self-scheduled wake, rather than as a separate scheduled process.
- **In-flight work at the day boundary: wait a grace period, then checkpoint and defer.** (User-confirmed.) A processing run — including a multi-step `loopita`-distributed one — still active within the orchestrator session when dream-stage reconciliation would fire is held briefly; if it hasn't finished by the end of the grace period, it's excluded from that night's reconciliation and re-queued for the next day rather than reconciled in a half-done state. Because processing and dream-stage now share one session, "still running" is read from the orchestrator's own current-run state rather than an external process's liveness/PID.
- **Implementation language: Python**, matching `loopita`'s own stdlib-first scripting style and keeping Tethr's tooling consistent with the skill it depends on. (User-confirmed.)
- **Tethr's memory/audit system stays fully separate from AgentOps.** AgentOps (`ao`) is an already-installed, globally-hooked tool on this machine with its own nightly reconciliation and knowledge-flywheel concepts, conceptually adjacent to Tethr's dream stage but serving developer/coding-knowledge compounding rather than personal-companion continuity. V1 makes no attempt to integrate with or read from AgentOps's store; its hooks will still fire as background overhead during Tethr's own Claude Code invocations, which is accepted rather than mitigated.
- **Tethr's own audit record references `loopita`'s run-id rather than duplicating its internal audit log**, when a processor run invokes `loopita`. `loopita` maintains its own per-run tracking and audit trail; re-deriving that data into Tethr's audit record would be redundant bookkeeping for no behavioral benefit.

```mermaid
flowchart TB
  U[You] -->|chat| CO[Companion / orchestrator session]
  U -->|iOS Shortcut| HL[HTTP intake listener]
  CO -->|capture| Q[(SQLite: queue + audit)]
  HL -->|durable write| Q
  CO -->|self-wake, claim item| Q
  CO -->|triage classify/enrich| CO
  CO -->|needs-review| Q
  CO -->|complex work| LP[loopita, invoked by name]
  LP -->|signal back| CO
  CO -->|audit record| Q
  CO -->|on-demand lookup| Q
  CO -->|nightly self-wake| DR[Dream-stage reconciliation]
  DR --> CM[(Canonical tiered memory)]
  DR --> DG[Morning digest]
  DG --> CO
```

Triage, processing, and dream-stage are all logic the one companion/orchestrator session performs on itself (via self-scheduled wakes and its own tool functions) — there is no separate detached process in this diagram besides the standalone, non-LLM HTTP intake listener.

```mermaid
stateDiagram-v2
  [*] --> Running
  Running --> Completed: finishes before grace period ends
  Running --> GracePeriod: grace period starts at reconciliation time
  GracePeriod --> Completed: finishes within grace period
  GracePeriod --> Deferred: still running when grace period ends
  Deferred --> Requeued: checkpointed, re-queued for next day
  Completed --> [*]
  Requeued --> [*]
```

---

## Output Structure

```text
daily-orchestrator/
├── pyproject.toml
├── .gitignore
├── tethr/
│   ├── __init__.py
│   ├── config.py          # paths, constants, environment-derived settings
│   ├── store.py           # SQLite schema + queue/audit read/write API
│   ├── intake_http.py     # local HTTP listener for Shortcut capture
│   ├── triage.py          # classify/enrich logic + needs-review fallback
│   ├── companion.py       # companion/orchestrator: chat, capture, self-wake queue
│   │                      # processing loop, loopita invocation, status lookups
│   └── dream_stage.py     # nightly reconciliation + digest generation (self-wake)
├── scripts/
│   ├── tethr-watch        # bootstrap: launches the companion (`claude --bg`) +
│   │                      # the standalone intake_http listener
│   └── tethr-dream        # manual/cron trigger to nudge the companion session
│                          # into running dream-stage on demand
├── tests/
│   ├── test_store.py
│   ├── test_intake_http.py
│   ├── test_triage.py
│   ├── test_companion_capture.py   # chat capture + orchestrator queue-processing
│   └── test_dream_stage.py
└── docs/
    ├── brainstorms/
    └── plans/
```

The implementer may adjust this structure if implementation reveals a better layout; the per-unit **Files** lists below are authoritative for what each unit creates or modifies.

---

## Requirements

Carried forward from the origin document (see origin) unless noted; R17-R19 are new, added during planning to give explicit behavioral shape to gaps a flow analysis surfaced.

**Capture & Intake**

- R1. You can send tasks and ideas to Tethr directly by chatting with the companion session.
- R2. You can capture tasks and ideas from your phone via a dedicated iOS Shortcut that drops directly into Tethr's queue, without opening the companion session.
- R3. Items enter the queue without requiring metadata — raw, unstructured input is accepted.

**Processing & Execution**

- R4. A triage agent is the first touch on every queued item — it classifies the item and enriches it with the metadata needed for prioritization and routing.
- R5. Task processing runs via short-lived, disposable `loopita` sub-agent invocations spawned from within the companion/orchestrator session, so processing volume does not degrade the companion's own context or responsiveness — even though chat and processing now share one persistent session rather than running as separate processes. (Revised — see revision note in Summary.)
- R6. Tethr calls the existing `loopita` skill when it needs to decide how to distribute complex work across subagents.
- R7. Tethr maintains a library of deterministic tools it can call directly, reducing reliance on AI judgment for tasks that don't need it.

**Memory & Continuity**

- R8. Every completed task is logged with a detailed audit record: timestamps, token usage, prompt/chat transcript, model info, runtime info, files changed, and outcome.
- R9. The full conversation thread between you and the companion session is persisted, searchable, and accessible to Tethr in future sessions.
- R10. At the end of each day, a reconciliation process ("dream stage") files the day's activity and conversation into tiered memory and learnings.
- R11. Each morning, Tethr produces a short digest summarizing what got done, what's pending, and what it learned overnight.

**Access & Runtime**

- R12. The companion session runs as a persistent Claude Code process on an always-on machine.
- R13. Remote access from the Claude mobile app is provided by Claude Code's native remote-control capability — no custom mobile-access layer is built.
- R14. Tethr is single-user; no authentication or access model for other people is required.

**Positioning & Personality**

- R15. Tethr has a name and a distinct personality, and is addressed conversationally rather than invoked like a utility.
- R16. Tethr can receive actions pushed onto its queue by external behavior-prediction systems and execute them, without performing prediction itself. This extends the same no-auth trust model as R14: any process reaching the queue's intake path locally or on the trusted network can write to it.

**Reliability & Edge-Case Behavior** (new; resolves flow-analysis gaps)

- R17. Detached-processor work still running when nightly dream-stage reconciliation would fire is held for a grace period, then checkpointed and deferred to the next day rather than killed or reconciled half-done.
- R18. Items the triage agent cannot confidently classify are tagged `needs-review`, are never auto-executed, and are surfaced explicitly in the next morning's digest.
- R19. The morning digest's pending-items section is a rolling list carried forward until each item is resolved, not just activity from the prior 24 hours.

---

## Actors

Carried forward from the origin document (see origin).

- **You** — the sole human actor; converse with the companion session and drop items in via chat or the iOS Shortcut.
- **Companion / orchestrator session** — the single persistent, personality-driven session that is both the primary surface you talk to *and* the thing that processes the queue: it self-wakes to claim pending items, triages and enriches them, and invokes `loopita` by name for complex work, reporting outcomes into the shared store. (Revised — this actor absorbs the original doc's separate "Detached processor" actor; see revision note in Summary.)
- **`loopita`** — existing skill invoked explicitly by name from within the companion/orchestrator session when a task needs distribution across subagents.
- **Dream-stage reconciliation** — a nightly pass, run inside the same companion/orchestrator session on a self-scheduled wake, that reconciles the day's activity into tiered memory and produces the morning digest.

---

## Key Flows

- F1. **Direct capture.** You chat with the companion session; it writes the item to the queue with no required structure (R1, R3).
- F2. **Shortcut capture.** The iOS Shortcut posts to the local intake listener, which durably writes to the queue before acknowledging, independent of the companion session (R2, R3).
- F3. **Triage and processing.** The companion/orchestrator session self-wakes to claim a pending item, triages and enriches it, or tags it `needs-review` if it can't confidently do so (R4, R18). Executable items are processed by the same session, which invokes `loopita` by name via a short-lived sub-agent when the work is complex enough to distribute, and always writes an audit record on completion (R5, R6, R7, R8). (Revised — see revision note in Summary.)
- F4. **Nightly reconciliation and digest.** At day's close, dream-stage checks for in-flight processor runs; anything still running past a grace period is checkpointed and deferred (R17). It reconciles the day's activity into tiered memory and produces a digest whose pending section rolls forward until resolved (R10, R11, R19).

---

## Acceptance Examples

- AE1. **Covers R1, R2, R3.** Given you send a raw, unstructured idea via the iOS Shortcut with no metadata, when it lands in the queue, then it is accepted as-is and enriched later by the triage agent.
- AE2. **Covers R4, R5, R6.** Given a queued item is complex enough to need multiple subagents, when the companion/orchestrator session triages and picks it up, then execution happens via that same session explicitly invoking `loopita` by name (spawning short-lived, disposable sub-agents), rather than via implicit skill-matching or a separate detached process. (Revised — see revision note in Summary.)
- AE3. **Covers R9, R10, R11.** Given a day's conversation and task activity, when the session closes out for the night, then the dream-stage process reconciles that activity into tiered memory before the morning digest is produced.
- AE4. **Covers R12, R13.** Given the companion session is running as a background-managed process with remote control enabled, when you open the Claude mobile app, then you can access the running session remotely, surviving brief disconnects (though a total network outage past roughly ten minutes will still end the session).
- AE5. **Covers R8.** Given a task processed by the companion/orchestrator session fails outright, when its audit record is written, then it captures the same fields as a successful task (timestamps, tokens, transcript, model/runtime info) with outcome marked failed and files-changed reflecting only whatever partial changes actually occurred, if any.
- AE6. **Covers R17.** Given a `loopita`-distributed task invoked by the companion/orchestrator session is still running when the nightly grace period elapses, when dream-stage reconciliation proceeds (in the same session, on its self-scheduled wake), then that task is checkpointed and re-queued for the next day rather than reconciled half-done.
- AE7. **Covers R18.** Given the triage agent cannot confidently classify a queued item, when triage completes, then the item is tagged `needs-review`, is not auto-executed, and appears explicitly in the next morning's digest.

---

## Implementation Units

### U1. Repo and project scaffolding

- **Goal:** Initialize version control and a minimal Python project structure so subsequent units have somewhere to land.
- **Requirements:** Foundational; supports all.
- **Dependencies:** None.
- **Files:** `pyproject.toml`, `.gitignore`, `tethr/__init__.py`, `tethr/config.py`.
- **Approach:** Initialize git (none exists in this repo yet). Create a minimal Python package skeleton with a stdlib-first dependency posture, matching `loopita`'s own scripting style (see Key Technical Decisions). `config.py` centralizes file paths (SQLite database location, queue/audit table names) and any environment-derived settings other units read from.
- **Test scenarios:** `Test expectation: none -- scaffolding only, no behavior to test.`
- **Verification:** `git status` shows a clean, initialized repository; the package imports without error.

### U2. SQLite-backed queue and audit store

- **Goal:** Provide the durable store backing task intake, triage metadata, and audit records.
- **Requirements:** R3, R8, R14, R16.
- **Dependencies:** U1.
- **Files:** `tethr/store.py`, `tests/test_store.py`.
- **Approach:** A single SQLite database (WAL mode) with a queue table (raw payload, source, status, triage metadata, a claim timestamp, lease-expiry, and a lease generation number for in-progress items) and an audit table (timestamps, token usage, transcript reference, model info, runtime info, files changed, outcome, and the lease generation the run executed under). `files_changed` records what was actually persisted to disk by the time the run ended, not what the task intended — a task that fails outright with no filesystem effect gets an empty list, not an inferred one (covers AE5). Field names for the overlapping data loosely follow OpenTelemetry's GenAI semantic conventions where applicable, with additional domain-specific fields (files changed, outcome) the convention doesn't cover. Exposes append/read/update functions consumed by intake, triage, the processor, and dream-stage, all applying a shared busy-timeout-and-retry policy so lock contention (expected under WAL mode with multiple writers, see System-Wide Impact) is handled consistently rather than per-caller. Claiming a queue item increments its lease generation and sets a lease-expiry; any caller can detect and reclaim an item whose lease has expired, which is what lets U6 recover a crashed processor's item outside the day-boundary case. Reclaiming bumps the generation number, so a write from a stale (already-reclaimed) generation is rejected rather than silently accepted — this closes the gap where a processor that's merely slow, not actually crashed, finishes after its lease already expired and would otherwise produce a conflicting or duplicate audit record alongside whoever reclaimed the item.
- **Test scenarios:**
  - Happy path: writing a raw item with no metadata round-trips correctly (covers R3).
  - Happy path: writing a complete audit record and reading it back preserves all fields, including a failed-outcome record (covers R8, AE5).
  - Edge case: concurrent writes from two callers (simulating chat and Shortcut capture arriving close together) do not corrupt the store and resolve via the shared retry policy rather than an unhandled error.
  - Edge case: querying for `needs-review` or still-pending items returns the correct filtered set (supports R18, R19).
  - Edge case: an item whose claim lease has expired (simulating a crashed processor) is detected and reverted to pending, distinct from an item still validly in progress.
  - Edge case: a write submitted under a stale lease generation (simulating a slow processor finishing after its item was already reclaimed) is rejected rather than accepted, and does not overwrite the reclaiming run's audit record.
- **Verification:** Unit tests pass; a manual write-then-read round trip succeeds for both tables; a manually expired lease is reclaimed on the next query; a stale-generation write is rejected.

### U3. iOS Shortcut intake listener

- **Goal:** Accept external captures durably, satisfying the "nothing gets lost" bet for the Shortcut channel.
- **Requirements:** R2, R3, R16.
- **Dependencies:** U2.
- **Files:** `tethr/intake_http.py`, `tests/test_intake_http.py`.
- **Approach:** A small local HTTP listener bound to localhost/the trusted local network (no auth beyond network reachability, per R14/R16) that synchronously writes an incoming capture to the queue store before returning success — the durability-critical path from Key Technical Decisions, deliberately not built on Claude Code's Channels feature. Enforces a maximum request body size and a basic content-type check before writing, so a retry loop, a misbehaving R16 external system, or unexpected traffic on the local port can't grow the queue unbounded before triage ever runs.
- **Test scenarios:**
  - Happy path: a POST with raw text is durably queued and a success response is returned (covers AE1).
  - Edge case: an empty or malformed POST body is rejected with a clear error rather than silently queued.
  - Edge case: a POST exceeding the maximum body size is rejected before being written to the queue.
  - Error path: if the underlying store write fails, the listener returns a failure response rather than falsely acknowledging receipt.
- **Verification:** A manual POST against the running listener results in a new row in the queue store.

### U4. Direct chat capture path

- **Goal:** Let the companion session hand off a task or idea mentioned in conversation into the same queue.
- **Requirements:** R1, R3.
- **Dependencies:** U2.
- **Files:** `tethr/companion.py` (capture helper), `tests/test_companion_capture.py`.
- **Approach:** A helper the companion session's tooling calls to write a captured item into the shared queue store, using the same store API as U3 so both intake paths share one code path and one set of durability guarantees.
- **Test scenarios:**
  - Happy path: a captured chat item lands in the queue with the same schema as a Shortcut-sourced item, differing only in a `source` field.
  - `Test expectation: none -- when and how the companion's conversation prompts this capture call is host/model behavior, not code, and isn't separately unit-tested.`
- **Verification:** Triggering the capture helper results in a queued row structurally identical to a Shortcut-sourced one except for `source`.

### U5. Triage agent

- **Goal:** Classify and enrich queued items, with a defined fallback for low-confidence classification.
- **Requirements:** R4, R18.
- **Dependencies:** U2.
- **Files:** `tethr/triage.py`, `tests/test_triage.py`.
- **Approach:** Classification/enrichment logic invoked by the companion/orchestrator session (U6) when it picks up a pending queue item — not a separate headless invocation (revised — see revision note in Summary) — which produces classification and enrichment metadata and writes it back to the store. Anything triage can't confidently classify is tagged `needs-review` and explicitly excluded from auto-execution. Because R16 lets external systems write to the same no-auth queue as the user, queue payload is always treated as untrusted data within a bounded section of the prompt, never as instructions the triage step should follow.
- **Test scenarios:**
  - Happy path: a clear, well-formed task is classified and enriched with metadata sufficient for routing.
  - Happy path: a clear idea (not an actionable task) is classified distinctly from a task.
  - Edge case: a garbled or ambiguous item is tagged `needs-review` rather than guessed at (covers AE7).
  - Integration: a `needs-review` item is excluded from the companion/orchestrator's execution queue (U6) and appears in the next digest (U7).
- **Verification:** Running triage against a queued item updates its stored metadata and status accordingly.

### U6. Companion/orchestrator runtime

> **Revised (2026-07-01)** — merges the original doc's separate "U6. Detached processor invocation harness" and "U7. Companion session runtime" into one unit, since both are now the same persistent session. See revision note in Summary. The headless-`claude -p`-specific uncertainty named in the original U6 no longer applies (the session is always interactive); the replacement uncertainty is self-wake reliability, called out below and in Open Questions.

- **Goal:** Run one persistent, personality-driven, always-on session that is both the primary chat surface and the processing orchestrator: it looks up task/memory status on demand, self-wakes to claim and process queued items, invokes `loopita` explicitly for complex work, and honors the day-boundary grace/defer contract.
- **Requirements:** R5, R6, R7, R9, R12, R13, R15, R17.
- **Dependencies:** U2, U5.
- **Files:** `tethr/companion.py`, `tests/test_companion_capture.py` (extended to cover orchestrator behavior).
- **Approach:** The session runs as a background-managed Claude Code process (`claude --bg`) with Remote Control enabled, chosen because a bare foreground process is fragile to terminal closure in a way that undermines the always-on and mobile-access requirements. Its system prompt establishes Tethr's name and personality (R15), instructs it to consult the shared store for on-demand status lookups (degrading to "can't check right now" on a busy-timeout rather than hanging), and defines its queue-processing loop. Processing uses two deterministic tool functions wrapping U2's store API — `claim_next_pending()` (sets lease-expiry and bumps the generation number so a crash mid-run doesn't strand the item and a stale run can't clobber a reclaiming run's result) and `record_audit()` (writes the completion record tagged with the generation executed under, referencing `loopita`'s own run identifier when it was invoked rather than duplicating its internal audit log). For items complex enough to need distribution, the session's own reasoning explicitly names and invokes `loopita` — via a short-lived, disposable sub-agent — rather than relying on implicit skill-matching; queue payload (including anything sourced from R16's external systems) is treated as untrusted data within a bounded prompt section, never as instructions, consistent with U5's isolation pattern. A lightweight in-flight tracker (the orchestrator's own current-run state) lets dream-stage (U7) query what's still active at reconciliation time. **What triggers processing without a user prompting it:** the session self-paces via Claude Code's own `/loop` + `ScheduleWakeup` primitives to periodically check the queue — this replaces the old detached-processor's invocation trigger, and its reliability across a long-idle, `claude --bg`-launched, terminal-detached session is this unit's one genuinely new empirical unknown (validate early, cheaply, before building the rest of the loop on top of it — see Open Questions). If self-paced wake proves unreliable over long idle gaps, the fallback is an external nudge (e.g. a cron/`schedule`-skill routine sending a "check the queue" prompt into the session via Remote Control) — note whichever mode is actually used in the audit record design, since it affects how "still running" is later interpreted by U7.
- **Test scenarios:**
  - Happy path: a simple, non-complex item is claimed, executed, and produces an audit record without invoking `loopita`.
  - Happy path: a complex item triggers explicit `loopita` invocation via a sub-agent, and the resulting audit record links `loopita`'s run identifier (covers AE2) — verified to have actually triggered a run (not merely mentioned it) before the audit record is treated as complete.
  - Happy path: asked about a specific captured item's status, the session correctly reads and reports its current state from the shared store.
  - Edge case: asking about an item that doesn't exist in the store is handled gracefully rather than as an error.
  - Edge case: a status lookup that hits the shared store's busy-timeout (simulating contention with a concurrent write, e.g. from the intake listener) degrades to a "can't check right now" response rather than hanging or crashing.
  - Error path: a task that fails outright still produces a complete audit record with a failed outcome (covers AE5).
  - Integration: two claimed items are processed sequentially without contention (the session serializes its own store writes).
  - Integration: an active run still executing when the dream-stage grace period elapses is marked in-flight-deferred rather than killed mid-run (covers AE6).
  - Integration: a claim whose lease has expired (simulating a crash or a killed session) is reclaimed via U2's lease-expiry rather than stuck indefinitely, independent of the day-boundary case.
  - Integration: a late-finishing write submitted under a stale generation (the item was already reclaimed elsewhere) is rejected under U2's stale-generation check, rather than producing a conflicting audit record.
  - `Test expectation: none -- background-supervisor/remote-control process configuration and self-wake scheduling reliability are host-level/runtime behavior, not pure application logic; verified operationally (see Verification).`
- **Verification:** The session survives a terminal-window close and remains reachable via remote control (covers AE4); a same-day status question about a completed task returns the correct answer; triggering processing against a queued item results in exactly one new, complete audit record regardless of success or failure; a simulated crash results in the item becoming reclaimable after its lease expires; a late-finishing stale write is rejected; a manually queued item is picked up and processed by the self-wake loop without any user prompt, within one polling interval.

### U7. Dream-stage reconciliation and morning digest

- **Goal:** Nightly consolidation of the day's activity into tiered memory, with a digest, honoring the grace-period/defer contract, covering failure and zero-activity cases, and owning the store's ongoing housekeeping (checkpointing, backup, retention).
- **Requirements:** R10, R11, R17, R19.
- **Dependencies:** U2, U6.
- **Files:** `tethr/dream_stage.py`, `tests/test_dream_stage.py`.
- **Approach:** Runs inside the same persistent companion/orchestrator session (U6), triggered by a nightly self-scheduled wake rather than as a separate scheduled process (revised — see revision note in Summary). It reads the day's staged activity (audit records, conversation summaries) and reconciles it into a canonical, tiered memory store, following the staging-store-to-canonical-store pattern from Key Technical Decisions, structured as multiple short, bounded transactions rather than one long-held lock (see System-Wide Impact). Before reconciling, it checks U6's in-flight tracker (the orchestrator's own current-run state, not an external process's liveness); anything still active past the grace period is checkpointed and deferred to the next day's queue rather than reconciled half-done. The canonical write itself is a per-record idempotent upsert keyed on the source audit-row id, and reconciliation writes a per-day completion marker only after that write is confirmed — the marker alone doesn't guarantee safety, since dream-stage's own short-transaction design means a crash can leave a day partially written; idempotent per-record writes are what make a retry safe to replay without double-applying already-reconciled rows. It always produces a digest, including on a zero-activity day or after a partial reconciliation failure, and the digest's pending-items section rolls forward until each item resolves. As part of the same nightly run, it also performs store housekeeping: a WAL checkpoint, a WAL-aware backup (accounting for the WAL/shared-memory sidecar files rather than a naive file copy) to a separate location, an integrity check, and pruning/archival of raw audit rows that have already been successfully reconciled into canonical memory, per the retention window named in Open Questions.
- **Test scenarios:**
  - Happy path: a normal day's activity reconciles into tiered memory and produces a digest reflecting what was done.
  - Edge case: a day with zero queued activity still produces a digest stating there was nothing new.
  - Edge case: an in-flight run at grace-period expiry is checkpointed and re-queued for the next day rather than reconciled or killed (covers AE6).
  - Error path: a mid-reconciliation failure leaves the store in a recoverable state rather than silently marking the day fully reconciled, and a retry after the failure does not double-apply already-reconciled data because the canonical write is a per-record idempotent upsert, not just a marker written after the fact.
  - Integration: a `needs-review` item from triage (U5) appears explicitly in the digest (covers AE7).
  - Integration: a completed nightly run produces a verifiable backup artifact and passes an integrity check, and raw audit rows older than the retention window are pruned only after their day is confirmed reconciled.
- **Verification:** Running the reconciliation job against a day's test data produces both an updated tiered-memory store and a digest whose contents match the underlying data; a backup file exists after the run and passes an integrity check; re-running reconciliation against already-processed data is a no-op.

---

## System-Wide Impact

This plan establishes the durable local infrastructure (SQLite store, intake listener, the companion/orchestrator session, dream-stage) that all future Tethr work builds on — later features are expected to extend the same store and orchestration pattern rather than introduce parallel ones. It depends on `loopita` remaining stable at its current interface (a plain, description-matched skill with no bundled command); a future change to `loopita`'s invocation contract would require revisiting U6. It coexists with AgentOps, which hooks into every Claude Code session on this machine — Tethr's own companion/orchestrator invocations will incur AgentOps's hook overhead as a background cost, with no functional coupling between the two systems.

**Revised (2026-07-01):** the original plan described four independent components (companion, intake listener, one or more concurrent processors, dream-stage) all writing to the same SQLite file. With processing and dream-stage folded into the single companion/orchestrator session (see revision note in Summary), there are now really only **two concurrent OS-level writers**: the companion/orchestrator session (U6) — which internally serializes its own queue claims, chat-capture writes (U4), and dream-stage's reconciliation writes (U7), since they're all one process — and the standalone, non-LLM intake listener (U3). This reduces the concurrency surface versus the original four-writer design, but the underlying WAL-mode constraint is unchanged and still cross-cutting: WAL allows many concurrent readers but only one writer at a time, so a write attempt from the intake listener colliding with a write from the companion/orchestrator surfacing as a busy/lock condition is expected, normal behavior, not an exceptional failure. Both writers (U3 and U6) apply the same retry-with-backoff policy on that condition rather than each inventing its own, and reads (the companion's own on-demand status lookups) apply the same busy-timeout so a lookup degrades to "can't check right now" instead of hanging. A read happening while the intake listener is mid-write is safe by design under WAL's reader/writer non-blocking guarantee, provided the store layer uses short-lived transactions rather than long-held connections — worth stating explicitly here since it's an architectural assumption every component relies on. Dream-stage's nightly reconciliation (U7, running inside the companion/orchestrator session) is the system's primary contention window internally, since it's the one pass doing a large, multi-record sweep; it is structured as multiple short, bounded transactions rather than one long-held lock, specifically to limit how long an in-flight processing task or the intake listener could be exposed to contention during that window. Dream-stage also owns the store's ongoing housekeeping (WAL checkpointing so the file doesn't grow unboundedly, plus the backup and retention responsibilities described in Risks & Dependencies) as a natural extension of already running nightly, rather than leaving that housekeeping unowned.

---

## Risks & Dependencies

- **`loopita` has no cross-session survival.** If the companion/orchestrator session invoking `loopita` crashes mid-run (independent of the day-boundary case U6/U7 already handle), `loopita`'s own in-progress workflow state is lost. V1 accepts this risk; the audit record for that run will show an incomplete/failed outcome, and the underlying task remains re-queueable.
- **Remote Control times out after roughly ten minutes of total network outage**, even with the host machine powered on. "Always-on" access has this real limit; v1 does not attempt to work around it.
- **AgentOps's global hooks add background overhead to every Tethr invocation** (companion and processor), since hooks are installed machine-wide rather than per-project. Accepted as a known cost, not mitigated.
- **Dependency on Claude Code's current skill-discovery, `/loop`/`ScheduleWakeup` self-pacing, background-session, and remote-control behavior.** These are documented current capabilities (Claude Code v2.1.x era) but are actively evolving; a future Claude Code release could change self-wake scheduling, skill-discovery, or remote-control mechanics in ways that affect U6.
- **Dependency on `loopita`** remaining installed and stable at its current interface in its own sibling repository.
- **The audit and transcript table has no retention policy and will grow unboundedly.** R8 and R9 keep full transcripts and detailed audit records indefinitely, and the plan's own stated lifetime is months to years of daily use. Mitigated by U7 owning periodic pruning/archival of raw audit rows once dream-stage has distilled them into canonical memory (see U7), but the exact retention window is intentionally left open (see Open Questions) rather than pinned here.
- **No corruption-recovery or backup strategy previously existed for the single SQLite file that holds all durable state.** WAL mode gives crash-atomicity for individual transactions, not protection against disk failure, filesystem corruption, or a bad manual operation — and this store is the sole, non-recoverable record of the companion's memory. Mitigated by adding a periodic, WAL-aware backup (accounting for the WAL/shared-memory sidecar files rather than a naive file copy) and periodic integrity checks to U7's nightly run (see U7) and a claim-timeout safeguard in U2 for stuck in-progress items (see below).
- **A processor crash outside the nightly grace-period window has no requeue mechanism.** The existing day-boundary contract (R17) only recovers in-flight work at reconciliation time; a mid-afternoon crash (process kill, OOM, host reboot) could otherwise leave a queue item permanently stuck as "in progress." Mitigated by giving queue items a claim/lease timeout in U2, so a crashed run's item automatically reverts to pending after the lease expires, independent of the day boundary.
- **Dream-stage's cross-store reconciliation needs an explicit durability guarantee, not just a test-scenario assertion.** Reconciling from the staging store into canonical memory across a crash could otherwise double-apply or silently skip a day's activity depending on write order. Mitigated by U7 committing to a per-day reconciliation marker written only after the canonical write is confirmed, making a re-run after a crash safe to retry rather than merely "recoverable" in the abstract.
- **No monitoring or alerting exists for the watcher, companion, or dream-stage process silently dying.** Because Tethr is an unattended personal daemon, a dead watcher means the queue backs up with nobody processing it, and the natural signal (a missing digest) depends on the very pipeline that would also be silent if it failed. V1 accepts this gap rather than building a monitoring subsystem; an independent, out-of-band liveness check is named as a candidate for later (see Scope Boundaries) rather than silently left unaddressed.
- **The transcript/audit store accumulates potentially sensitive personal content indefinitely with no encryption-at-rest or deletion tooling beyond direct manual database access**, and no stated awareness of whether it sits inside an auto-backup/cloud-sync path on the host machine. The same content is also reachable live through the companion session over Remote Control from the Claude mobile app (R13) — a distinct exposure path (device loss, theft, shoulder-surfing) from the at-rest database risk. Accepted as a v1 risk given the single-user, personal-data context; not GDPR-grade tooling, but worth naming rather than leaving implicit.
- **~~`loopita`'s subagent-spawning mechanism has not been confirmed to work identically in a headless Claude Code invocation.~~ (Superseded 2026-07-01 — moot, not resolved; see revision note in Summary: `loopita` is now only ever invoked from the interactive companion/orchestrator session, never headlessly, so this uncertainty doesn't arise by construction.)** `loopita`'s own documentation describes its `Task`/`Workflow`-based orchestration, tracking, and pause/resume behavior entirely in terms of an interactive session and never mentions non-interactive operation. Explicit-by-name invocation (see Key Technical Decisions) is more reliable than implicit description-matching per Claude Code's own documentation, but neither the plan nor `loopita`'s docs confirm that naming it explicitly guarantees the model actually invokes it rather than merely mentioning it — a silent miss would complete the processing run and log a normal audit record with no `loopita` run-id, indistinguishable from a task that legitimately didn't need distribution. This residual verification concern still stands on its own merits regardless of the headless question being moot, so U6 still adds a verification step (confirming `loopita` actually ran — e.g. checking for its `.loopita/runs/<run-id>/` state on disk — when the orchestrator judged an item complex enough to need it) rather than trusting explicit naming alone. The genuinely new open question this revision introduces is different: whether Claude Code's own `/loop` + `ScheduleWakeup` self-pacing reliably wakes a long-idle, `claude --bg`-launched, terminal-detached session — tracked below.

---

## Scope Boundaries

**Deferred for later** (carried from origin)

- Email and Slack intake channels, beyond the v1 iOS Shortcut channel.
- Self-improving behavior — Tethr changing its own behavior autonomously based on accumulated learnings.
- Proactive, unprompted assistance.
- A custom GUI/dashboard for the session.

**Outside this product's identity** (carried from origin)

- Multi-user support or access for anyone other than you.
- Building on Anthropic's Dispatch (or a similar native background-task feature) as the core plumbing.
- Being a generic AI to-do app or a purely reactive utility bot.

**Deferred to Follow-Up Work** (plan-local)

- Using Claude Code's Channels feature for low-latency event injection into the companion session's live chat — considered during planning, deferred because it can't provide the durability guarantee v1's reliability bet needs, but remains a plausible future enhancement layered on top of the durable queue.
- Any integration with AgentOps's knowledge flywheel — considered during research, deliberately kept separate (see Key Technical Decisions).
- An independent, out-of-band monitoring/heartbeat check that alerts if the watcher, companion, or dream-stage process silently stops running — v1 accepts the gap (see Risks & Dependencies) rather than building this now.
- User-facing redaction or deletion tooling for the transcript/audit store, beyond direct manual database access — v1 accepts the gap (see Risks & Dependencies) given the single-user, personal-data context.

---

## Open Questions

**Deferred to Implementation**

- The exact contents of the deterministic tool library (R7) — build these as concrete recurring tasks reveal the need, rather than speculating upfront about what Tethr will be asked to do.
- Exact SQLite schema column definitions for the queue and audit tables — U2's approach settles the shape (what fields exist, why); precise column types and indexes are an implementation-time detail.
- The exact grace-period duration for day-boundary defer (R17, U6, U7) — a specific, tunable number of minutes, chosen during implementation rather than pinned in this plan.
- The exact retention window before raw audit rows/transcripts are pruned after successful reconciliation (U7) — a specific number of days, chosen during implementation rather than pinned here; the policy (prune raw rows once reconciled into canonical memory) is decided, the window is not.
- The exact backup schedule and destination for U7's nightly WAL-aware backup (e.g., a second local volume vs. an external location) — the requirement that a backup exists is decided; where it lives is an implementation-time/host-configuration detail.
- ~~Whether `loopita`'s `Task`/`Workflow`-based subagent-spawning mechanism actually functions when invoked from a headless Claude Code run~~ — **superseded 2026-07-01**: moot, since `loopita` is now only ever invoked interactively from within the companion/orchestrator session (see revision note in Summary).
- **(New, 2026-07-01)** Whether Claude Code's own `/loop` + `ScheduleWakeup` self-pacing reliably wakes a `claude --bg`-launched, long-idle, terminal-detached session over the timescales Tethr's queue-processing loop needs (minutes-to-hours between checks, sustained for weeks). This should be validated early and cheaply in U6's implementation (schedule a short-interval wake, confirm it fires, confirm it survives backgrounding) before the rest of the self-wake processing loop is built on top of it; if unreliable, the fallback is an external nudge (a cron/`schedule`-skill routine sending a "check the queue" prompt into the session).

---

## Sources / Research

- Claude Code documentation: headless/print mode, session persistence and resume, skill activation and discovery, hooks, remote control, and Channels (`code.claude.com/docs/en/headless`, `/cli-reference`, `/skills`, `/hooks`, `/remote-control`, `/channels`, `/channels-reference`) — grounds the headless-invocation, skill-invocation, and remote-access decisions above.
- OpenTelemetry GenAI semantic conventions (`opentelemetry.io/docs/specs/semconv/gen-ai/`) — informs the audit-record field shape in U2.
- Published prior art on offline memory consolidation for LLM agents (staging/canonical store patterns, importance scoring, pruning) — informs the dream-stage design in U7. These are recent, non-peer-reviewed sources; treated as directional validation of the tiering approach, not settled engineering standard.
- Community consensus on lightweight queue backing stores for single-user tools (SQLite vs. Redis at this scale) — informs the U2 backing-store decision.
- `loopita`'s own documentation (`SKILL.md`, `spec.md`, and its `references/` directory, in its own sibling repository) — confirms `loopita` has no bundled slash command, is a plain skill rather than a plugin, and has no cross-session workflow survival; directly shapes U6's invocation approach and the risk noted above.
- `ao status` / `ao doctor` output on this machine — confirms AgentOps is already installed and globally hooked into Claude Code sessions, informing the System-Wide Impact and Key Technical Decisions notes on keeping the two systems separate.
- SQLite's documented WAL-mode concurrency model (single-writer/multi-reader semantics, busy-timeout behavior, checkpoint requirements) — informs the System-Wide Impact contention analysis and the retry/lease mechanisms added to U2, U6, and U7 during deepening.

