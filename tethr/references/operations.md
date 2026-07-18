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

## Known limitations

- **Dream-stage's rich digest text is not persisted.** `apply_reconciliation_result` stores
  only the `memory_entries` from the reconciliation response; the free-text digest fields
  (`completed_summary`, `pending_summary`, `learned`) are discarded, and `generate_digest`
  recomputes a minimal digest from stored memory entries plus the needs-review list. Don't
  assume digest prose survives a session boundary. Known, not yet fixed.
- `scripts/tethr-dream` runs only the deterministic dream-stage pieces (defer stale items,
  housekeeping, status printout). The reconciliation judgment requires the live session.
