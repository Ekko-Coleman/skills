# Tethr — Brainstorming Spec

*Working draft from brainstorming session. Not a final PRD — a captured frame to build from.*

---

## What Tethr Is

Tethr is an **always-on daily collaborator** — a persistent Claude session with a name and a personality that you talk *to* ("hey Tethr"). It runs throughout the day, ingests tasks and ideas from multiple sources, processes them intelligently (usually via subagents), and persists its memory so continuity carries across days.

It is **not** Lupita. Lupita is an orchestrator that runs *within* a single session to manage context and delegate chunks of work. Tethr is a longer-lived, wider daemon that lives across a whole day and accepts work from *external* systems. Tethr can *call* Lupita as a planning skill when it needs to figure out how to distribute heavy work.

**Positioning:** a presence, not just plumbing. A daily soundboard / collaborator / sidekick with agency and opinions.

---

## The Threefold Purpose

1. **Always-on capture + running log.** A place to push ideas and chat with throughout the day, with running memory. Assistant-adjacent, but more of a thinking companion.
2. **Action side of behavior prediction.** Tethr itself does *not* predict behavior. Other systems (existing behavior-tracking projects) do the prediction and push resulting *actions* onto Tethr's queue. Tethr executes.
3. **Central idea inbox.** One smart place to send scattered ideas from anywhere. Tethr is smart enough to route/classify: "this is an idea, file it here; this is a task, handle it this way."

---

## Locked-In Architecture Decisions

### Runtime

- **CLI-based.** A persistent terminal window, always open, almost like a widget. That window houses the long-running Claude session and nothing else.
- **One fresh session per day.** Started manually *or* triggered by cron every morning.
- **Persist at night.** When the session closes out, persist the full conversation thread for ongoing memory continuity.
- **Custom GUI/dashboard** for the session is a possible future enhancement — down the road, not v1.

### Remote access (hard requirement)

- Must be **remotely accessible from the Claude mobile app.**
- This is a known tension with a pure `claude -p` command-line process (which makes remote access hard) and with Claude Desktop (which may not grant the file/system access Tethr needs). **Open architectural question to resolve during planning.**

### Task intake / queue

- A **queue system** other apps and AIs can write to. Backing store TBD — could be as simple as a temp file queue or a cron-driven queue (every ~15 min), or something richer like Redis or a database.
- **Latency is not critical.** A 15-minute polling cadence is acceptable. Tethr is the *processor*, not necessarily a real-time monitor.
- **Multiple entry points:** chat (directly in the session), plus a service/MCP-style server and a collection service so external apps can dump tasks. Ideal stretch: send tasks via email or Slack, and let *other AIs* push to the queue.
- **Metadata is NOT required to enter the queue.** Raw input is allowed in.

### Task processing model

- **A specialized triage agent** is the first touch: figures out what the task is, how best to handle it, and enriches it with the metadata it *thinks* it should have. Metadata serves both the orchestrator (tracking, prioritization) and external systems (conveying intent).
- **Rich metadata schema** for tasks (produced by triage, not required at intake).
- **As many specialized subagents as possible** to streamline and prioritize.
- **Robust tool library** so Tethr can call deterministic tools instead of leaning on AI — reduces hallucination risk.
- **Lupita as a callable planning skill** — Tethr invokes it to decide how best to distribute complex work (loop / dynamic swarm / linear workflow).

---

## Open Questions (resolve during planning, not blocking the frame)

- **Memory system.** Short-term + long-term durable memory. This is entangled with **context-size management** — a very long-running session must actively manage its context, and that overlaps heavily with memory, logging, and chat transcripts. Flagged as important-from-day-one even though full design is deferred. (Originally called "v2," but acknowledged it shapes v1 design decisions.)
- **Remote access mechanism** — how to satisfy file/system access *and* mobile remote access simultaneously (CLI vs Desktop vs custom).
- **Queue backing store** — temp file vs Redis vs database.
- **Subagent spawn control** — auto-decided by the orchestrator vs task-tagged (`spawn N workers`), and how to *wait* for subagents to finish without eating context.
- **Task metadata schema** — the concrete shape triage produces, portable across cron / Slack / other-AI sources.

---

## Version 1 Success (to define)

Still open. Candidate definitions discussed:

- "I can push N tasks a day and they all get processed correctly" (throughput/reliability)
- "The session runs a full day without losing coherence" (memory efficiency)

Pick one to optimize for first — it determines whether v1 prioritizes reliability, throughput, or memory efficiency.

---

## Next Steps

- Lock a v1 success metric.
- Design the memory + context-management system (do this early — it shapes everything).
- Resolve the remote-access architecture.
- Define the task metadata schema.
- Spec the triage agent and the initial subagent roster.
- Spec the deterministic tool library.
