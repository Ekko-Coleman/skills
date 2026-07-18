---
date: 2026-07-01
topic: tethr
---

# Tethr — Requirements

## Summary

Tethr is a personal, always-on daily companion — a persistent Claude session with a name and personality — that captures tasks and ideas from you throughout the day, hands off processing to short-lived subagent runs so daily conversation stays uncluttered, and closes out each day by reconciling everything into a tiered, searchable memory plus a morning digest.

---

## Problem Frame

Capture today is scattered: texting yourself, emailing yourself, Slack DMs to yourself, or starting a conversation in whatever AI model is open (Gemini, ChatGPT, Claude) and pulling it up later from a different device. None of these carry continuity forward — ideas and tasks either get lost between channels or sit inert until manually revisited. Tethr's v1 bet is proven on throughput and reliability: tasks pushed in actually get triaged and worked correctly, not just collected into yet another inbox.

---

## Key Decisions

- **Companion and processing are split.** The always-on session you talk to (personality, chat, capture) is architecturally separate from the short-lived invocations that do triage and task execution. This protects the companion's context budget from degrading as task volume grows, at the cost of more moving parts than a single monolithic session.
- **Tethr owns its plumbing.** The queue/triage/subagent pipeline is built and owned by Tethr rather than layered on top of Anthropic's Dispatch (or a similar native background-task feature), even though such a feature may eventually cover similar ground. Personality and memory alone weren't judged sufficient differentiation to justify depending on it.
- **Remote access rides on existing infrastructure.** Mobile access from the Claude app is satisfied by Claude Code's native remote-control capability plus keeping the host machine on — no custom mobile-access layer is built. This resolves what the original spec treated as an open architectural question.
- **`loopita` is the planning skill, not something to build.** The spec's planned "Lupita" — a callable planning skill for distributing complex work — is the already-installed `loopita` skill (`~/.claude/skills/loopita`, invoked via `/loopita`). Tethr calls into it rather than building equivalent orchestration logic from scratch.
- **Full memory scope ships in v1.** Audit logging, nightly dream-stage reconciliation, and tiered memory are all in scope for v1 rather than phased in later — continuity is treated as core to what Tethr is, not a nice-to-have layered on after the processing loop works.

```mermaid
flowchart TB
  U[You] -->|chat| C[Companion session]
  U -->|iOS Shortcut| Q[Queue]
  C -->|drops tasks| Q
  Q --> T[Triage agent]
  T --> P[Detached processor / subagents]
  P -->|complex work| L[loopita]
  P --> M[(Memory)]
  C <-->|reads/writes| M
  M --> Dr[Dream-stage reconciliation]
  Dr --> Dig[Morning digest]
  Dig --> U
```

---

## Actors

- **You** — the sole human actor; converse with the companion session and drop items in via chat or the iOS Shortcut.
- **Companion session** — persistent, personality-driven; the primary surface you talk to.
- **Triage agent** — first touch on any queued item; classifies it and enriches it with metadata.
- **Detached processor / subagents** — short-lived invocations that do the actual task work, spawned as needed, reporting results into shared memory.
- **`loopita`** — existing planning skill Tethr calls into when it needs to decide how to distribute complex work.
- **Dream-stage reconciliation** — nightly process that reconciles the day's activity into tiered memory and produces the morning digest.

---

## Key Flows

- F1. **Direct capture.**
  - **Trigger:** You chat with the companion session.
  - **Actors:** You, Companion session.
  - **Steps:** You describe a task or idea; it enters the queue with no required structure.
  - **Outcome:** Item is queued for triage.

- F2. **Shortcut capture.**
  - **Trigger:** You use the iOS Shortcut away from your computer.
  - **Actors:** You, Queue.
  - **Steps:** Shortcut sends raw text directly into the queue without opening the companion session.
  - **Outcome:** Item is queued for triage, same as direct capture.

- F3. **Triage and processing.**
  - **Trigger:** An item sits in the queue.
  - **Actors:** Triage agent, Detached processor, `loopita`.
  - **Steps:** Triage agent classifies and enriches the item; a detached processor invocation executes it, calling `loopita` if the work is complex enough to need distribution across subagents.
  - **Outcome:** Task is completed and its outcome logged, without ever running inside the companion session's own context.

- F4. **Nightly reconciliation and digest.**
  - **Trigger:** The day's session closes out.
  - **Actors:** Dream-stage reconciliation.
  - **Steps:** The day's conversation, task logs, and outcomes are reconciled into tiered memory and learnings; a short digest is generated.
  - **Outcome:** Tomorrow's companion session opens with continuity from today, and you receive a morning digest of what happened.

---

## Requirements

**Capture & Intake**

- R1. You can send tasks and ideas to Tethr directly by chatting with the companion session.
- R2. You can capture tasks and ideas from your phone via a dedicated iOS Shortcut that drops directly into Tethr's queue, without opening the companion session.
- R3. Items enter the queue without requiring metadata — raw, unstructured input is accepted.

**Processing & Execution**

- R4. A triage agent is the first touch on every queued item — it classifies the item and enriches it with the metadata needed for prioritization and routing.
- R5. Task processing runs in detached, short-lived invocations separate from the companion session, so processing volume does not degrade the companion's context or responsiveness.
- R6. Tethr calls the existing `loopita` skill (`~/.claude/skills/loopita`, invoked via `/loopita`) when it needs to decide how to distribute complex work across subagents.
- R7. Tethr maintains a library of deterministic tools it can call directly, reducing reliance on AI judgment for tasks that don't need it.

**Memory & Continuity**

- R8. Every completed task is logged with a detailed audit record: timestamps, token usage, prompt/chat transcript, model info, runtime info, files changed, and outcome.
- R9. The full conversation thread between you and the companion session is persisted, searchable, and accessible to Tethr in future sessions.
- R10. At the end of each day, a reconciliation process ("dream stage") files the day's activity and conversation into tiered memory and learnings.
- R11. Each morning, Tethr produces a short digest summarizing what got done, what's pending, and what it learned overnight.

**Access & Runtime**

- R12. The companion session runs as a persistent, CLI-housed Claude Code process on an always-on machine.
- R13. Remote access from the Claude mobile app is provided by Claude Code's native remote-control capability — no custom mobile-access layer is built.
- R14. Tethr is single-user; no authentication or access model for other people is required.

**Positioning & Personality**

- R15. Tethr has a name and a distinct personality, and is addressed conversationally (e.g., "hey Tethr") rather than invoked like a utility.
- R16. Tethr can receive actions pushed onto its queue by external behavior-prediction systems and execute them, without performing prediction itself.

---

## Acceptance Examples

- AE1. **Covers R1, R2, R3.** Given you send a raw, unstructured idea via the iOS Shortcut with no metadata, when it lands in the queue, then it is accepted as-is and enriched later by the triage agent — Tethr does not reject or require structure at intake.
- AE2. **Covers R4, R5, R6.** Given a queued item is complex enough to need multiple subagents, when the triage agent processes it, then execution happens via a detached processor invocation rather than inside the companion session, which may call `/loopita` to plan how work is distributed.
- AE3. **Covers R9, R10, R11.** Given a day's conversation and task activity, when the session closes out for the night, then the dream-stage process reconciles that activity into tiered memory before the morning digest is produced — the digest reflects reconciled memory, not a raw activity dump.
- AE4. **Covers R12, R13.** Given your computer is on and the companion session has Claude Code's remote-control enabled, when you open the Claude mobile app, then you can access the running session remotely with no additional custom infrastructure.

---

## Scope Boundaries

**Deferred for later**

- Email and Slack intake channels, beyond the v1 iOS Shortcut channel.
- Self-improving behavior — Tethr changing its own behavior autonomously based on accumulated learnings.
- Proactive, unprompted assistance.
- A custom GUI/dashboard for the session.

**Outside this product's identity**

- Multi-user support or access for anyone other than you.
- Building on Anthropic's Dispatch (or a similar native background-task feature) as the core plumbing — even if it matures, Tethr owns its own queue/triage/subagent pipeline.
- Being a generic AI to-do app or a purely reactive utility bot — Tethr is positioned as a companion with presence, not a task-management tool with an AI wrapper.

---

## Dependencies / Assumptions

- Assumes Claude Code's native remote-control capability provides sufficient mobile access; if a gap surfaces, the remote-access question reopens.
- Assumes an always-on machine is available to host the persistent companion session.
- Assumes the `loopita` skill's current planning/orchestration behavior fits Tethr's complex-work delegation needs as-is.

---

## Outstanding Questions

**Deferred to Planning**

- Queue backing store (temp file, cron-driven queue, Redis, or database).
- The concrete task metadata schema produced by triage.
- Subagent spawn control (auto-decided vs. task-tagged) and how the companion session waits on subagent completion without consuming its own context.
- The initial subagent roster and the contents of the deterministic tool library.
- The mechanism by which the companion session and detached processor invocations actually share memory.

---

## Sources / Research

- `initial-spec.md` — the original brainstorming draft this document supersedes with the decisions above.
- `loopita` skill (`~/.claude/skills/loopita`, symlinked from `/Users/mikecoleman/sites/Personal/loopita`) — confirmed to be the spec's planned "Lupita" planning skill.
