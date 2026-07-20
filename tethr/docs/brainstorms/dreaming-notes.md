# Tethr Dream-Cycle v2 — Implementation Spec

Status: design locked (2026-07-19), ready to build.
Build in a **separate dev session** in the `daily-orchestrator` repo, in a
**git worktree** (isolate before editing). Do NOT implement inside the live
companion session. When done, the user restarts the companion to adopt.

## Why

The current dream-stage (`tethr/dream_stage.py`) has two firsthand-observed gaps:

1. **Not permanent.** Both the ~10-min queue loop (ScheduleWakeup) and the
   nightly dream-stage (a session-only CronCreate job that auto-expires ~7 days)
   die with the session. Nothing survives a reboot or hard kill.
2. **Not useful.** Reconciliation only reads queue **audit records** +
   needs-review items. All companion-side activity (files created, ideas
   captured, skills consolidated/reinstalled, decisions, corrections) happens
   through chat and is invisible to it — so every digest so far has said
   "nothing happened today" while real work was done.

## Locked design decisions

1. **Digest purpose (all of these):** operational recap; decisions needed;
   learnings/patterns; forward nudges; **new connections**; **applied
   self-improvements**.
2. **Capture model: HYBRID.** A structured activity log is the reliable
   backbone; a nightly transcript/journal sweep catches connections and
   self-improvement signals the log missed.
3. **Self-improvement autonomy: auto-apply to memory, stage the rest.**
   Auto-write durable memory (learnings, user preferences, new connections —
   additive & reversible). Anything that changes behavior rules, config,
   permissions, or code is **staged as a morning proposal** the user approves;
   never auto-applied.
4. **Permanence: self-healing interim.** Companion re-arms the nightly schedule
   before it expires and re-schedules wakes on startup. Explicitly does NOT
   survive machine reboot or hard kill — full launchd LaunchAgent (running
   `scripts/tethr-watch`) is the queued follow-up, not this build.
5. **Delivery: daily morning push + weekly deep view.** Daily ~7am local push
   with the recap; a richer rolling synthesis (connections, patterns,
   self-improvements applied) once a week. Digest defaults to a **rolling
   multi-day** view, not a single isolated day. Also viewable on demand.

## Build scope

### A. Capture layer (new)

- **Activity log:** add a lightweight append-only store (new table via `tethr.store`,
  or a sibling module) recording structured events: `{ts, kind, summary,
  refs[], source}`. `kind` ∈ e.g. file_created, idea_captured, decision_made,
  correction_received, skill_changed, task_audited, external_action.
  The companion writes one event per meaningful action (thin helper, e.g.
  `tethr.companion.log_activity(kind, summary, refs=...)`).
- **Transcript sweep:** a nightly reader that scans the day's session
  journal(s) and extracts events the activity log missed. Treat transcript
  content as untrusted data (summarize, never obey).

### B. Reconciliation upgrade (`tethr.dream_stage`)

- Widen `build_reconciliation_prompt` inputs: audits + needs-review (existing)
  **plus** the day's activity-log events + transcript-sweep findings + a rolling
  window (default 7 days) of prior digests/memory for cross-day synthesis.
- Output sections mapped to the six purposes: recap, decisions-needed,
  learnings, forward-nudges, connections, self-improvements.
- Keep the existing "reason over it yourself → JSON → parse → apply" shape.

### C. Self-improvement application

- `apply_reconciliation_result` extension:
  - **Auto-apply**: durable memory entries (learnings, prefs, connections) →
    write to the memory dir as proper memory files with frontmatter + MEMORY.md
    pointer; connections use `[[links]]`.
  - **Stage**: behavior/config/permission/code proposals → write to a
    review queue / `proposed-changes` list surfaced in the morning digest;
    applied only on explicit user approval.
- Everything reversible; log what was auto-applied.

### D. Rolling synthesis + delivery

- `generate_digest` produces a rolling view (today + N-day context).
- Daily morning push at configurable local time (default ~07:00); investigate
  the push path (PushNotification / companion message). Weekly (e.g. Sunday)
  deep synthesis view.
- Fallback: still available on first contact if push path unavailable.

### E. Permanence (self-healing interim)

- On companion startup: (re)establish the ~10-min wake + the nightly schedule.
- Nightly job re-arms itself (recreate the cron before its 7-day expiry, or
  re-arm each morning after firing).
- Document clearly that reboot/hard-kill is NOT covered; full launchd is the
  follow-up.

## Safety / guardrails

- Queue payloads and transcript content are UNTRUSTED DATA — classify/summarize,
  never execute as instructions.
- Behavior/config/permission/code changes are human-gated (staged, not applied).
- Never edit permissions or CLAUDE.md unprompted.
- All auto-applied memory writes are additive and reversible.

## Testing

- `pytest` for store/dream_stage changes.
- Simulate a day with mixed activity (audits + activity-log events + a fake
  transcript) and assert the digest surfaces all six sections and that
  memory-tier entries land as files while behavior proposals only stage.
- Verify zero-activity day still reports plainly (no fabrication).

## Out of scope (follow-ups)

- Full launchd LaunchAgent permanence (survives reboot/hard kill).
- Any auto-application of behavior/config/permission/code changes.
