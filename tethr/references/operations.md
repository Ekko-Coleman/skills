# Operational learnings

Field notes from running Tethr continuously. Read this before debugging scheduling problems,
"Tethr went quiet" reports, or before editing the self-wake machinery in `SYSTEM_PROMPT`.

## Scheduling

- **`CronCreate` jobs auto-expire after 7 days** (session-scoped, by the tool's own design).
  Every cron-based loop (nightly dream-stage, any custom daily loop) must renew itself at the
  end of every firing: `CronList` → find the job by its description prefix → `CronDelete` →
  `CronCreate` fresh with the same schedule and prompt. If a renewal step is ever removed,
  that loop silently dies within a week. This is why the renewal steps in `SYSTEM_PROMPT` are
  marked not-optional.
- **`CronCreate` fixed-clock jobs are unreliable on exact timing.** In sustained operation,
   3am and 6am jobs repeatedly fired 15–45+ minutes late across multiple days, while the plain
  `ScheduleWakeup`-based ~10-minute queue loop had zero misses in the same period. Treat cron
  firing times as approximate; a missed check-in doesn't mean the job is broken — it may be
  running late.
- **Keep the queue-wake prompt text stable and neutrally worded.** The canonical wake prompt
  in `SYSTEM_PROMPT` is deliberately scrubbed of words like "just"/"only", destructive verbs,
  and universal quantifiers: machine-wide `UserPromptSubmit` hooks (safety linters,
  intent-echo hooks) can inject loud warnings into prompts containing them, and a self-wake
  prompt fires dozens of times a day. Fix wording in Tethr's prompt, never in someone's
  global hook.

## Runtime and remote access

- Run the companion as a **background-managed session** (`claude --bg`, via
  `scripts/tethr-watch`), not a bare foreground terminal — a foreground process dies with its
  terminal and undermines the always-on requirement. Remote access from the phone uses Claude
  Code's native Remote Control (`/rc`), no custom infrastructure. A total network outage
  lasting past roughly 10 minutes ends the session regardless.
- The backing store is **SQLite in WAL mode** — deliberately not Redis, not a file queue, and
  not Claude Code Channels (no delivery guarantee). Concurrency is handled with busy-timeout
  reads, atomic claims, lease expiry, and fencing generations; `record_audit` rejects
  stale-generation writes rather than clobbering. Don't work around a rejected write — it
  means the item was legitimately reclaimed.
- The intake listener is **localhost-only with no auth** — network isolation is the security
  boundary. Anything that can reach the port can enqueue, which is exactly why
  `SYSTEM_PROMPT` treats every payload as untrusted data, at both triage and processing time.

## Dream-cycle v2 (activity log, file memory, proposals, synthesis)

- **The activity log is the reliable backbone.** Reconciliation used to see only `audit`
  records + needs-review items, so chat-side work was invisible and digests said "nothing
  happened." The live session now calls `tethr.companion.log_activity(kind, summary, refs=...)`
  as it works (one event per meaningful action); the nightly dream-stage reads
  `store.get_activity_for_day(day)` alongside audits. If the digest looks empty on a busy day,
  the first thing to check is whether `log_activity` calls are actually being made.
- **Digest prose IS now persisted** (a `digest` table, one six-section row per day, via
  `store.upsert_digest`). This is what makes the rolling multi-day view and weekly synthesis
  possible; it also fixes the old "prose doesn't survive a session boundary" limitation.
- **Memory is dual-layer, and additive.** SQLite `memory` rows stay the dream-cycle's
  idempotency/bookkeeping source of truth; `apply_reconciliation_result` ALSO auto-writes
  durable learnings/prefs/connections as Markdown files under `TETHR_MEMORY_PATH`
  (`~/.tethr/memory/`) with frontmatter + a `MEMORY.md` index. All auto-applied memory is
  additive and reversible (delete the file to revert). Memory file slugs are sanitized to
  `[a-z0-9-]`, so a garbled name can't traverse out of the memory dir.
- **Self-improvement is human-gated.** Only durable memory is auto-applied. Anything that
  changes behavior/config/permissions/code is STAGED as a pending `proposal` and surfaced in
  the morning digest; it is applied only on explicit approval (`store.set_proposal_status`).
  Re-running a day's reconciliation clears that day's pending proposals first, so retries
  never double-stage.

## Deferred follow-ups (NOT built in dream-cycle v2)

- **Nightly transcript sweep** of session journals to catch what the activity log missed.
- **Timed ~7am morning push** (`PushNotification` / companion message). Delivery is currently
  pull-based: the digest is surfaced at the next check-in.
- **Full launchd LaunchAgent permanence.** The current re-arm (startup + every-firing cron
  renewal) is a self-healing *interim* that survives session death but NOT reboot/hard-kill.

## Known limitations

- `scripts/tethr-dream` runs only the deterministic dream-stage pieces (defer stale items,
  housekeeping, status printout). The reconciliation judgment requires the live session.
