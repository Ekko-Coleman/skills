# Tethr

`tethr` is a Claude Code skill that turns a persistent session into a **personal, always-on
daily companion** — a named presence you chat with throughout the day that is simultaneously
a background **orchestrator**, quietly working a durable task queue on a self-wake schedule.

One session, two roles:

- **Companion** — you talk to it ("hey Tethr"). It captures tasks and reminders from normal
  conversation into the queue, archives long brainstorms to an idea folder on an explicit
  save signal, and answers "what happened with X?" from the audit trail.
- **Orchestrator** — every ~10 minutes it wakes itself (`ScheduleWakeup`), triages new queue
  items with its own reasoning, claims work atomically, does simple items directly and
  distributes complex ones via the [`loopita`](../loopita) skill, and records an honest audit
  for every item — including failures. Nightly, a "dream stage" reconciles the day into
  long-term memory, produces a morning digest, and runs store housekeeping.

Everything durable lives in a SQLite store (WAL mode) with atomic claims, lease expiry, and
fencing generations, so a crashed or slow session can't strand or double-write an item. An
optional localhost HTTP listener gives external apps (e.g. an iOS Shortcut) a durable,
ack-after-write capture channel into the same queue.

> [!WARNING]
> Intake has **no authentication**. Queue payloads are treated as untrusted data
> end-to-end, and the prompt-injection stance is explicit and non-negotiable. Keep the
> listener bound to localhost and don't expose it to the network.

## Install

```bash
npx skills add Ekko-Coleman/skills@tethr        # current project
npx skills add Ekko-Coleman/skills@tethr -g     # or globally
```

## Requirements

- **Claude Code** with `ScheduleWakeup` and the `CronCreate`/`CronList`/`CronDelete` tools
  (the self-wake loops are built on them).
- **Python 3.11+**. The `tethr` package is stdlib-only — no pip install needed at runtime;
  `pytest` only for the test suite.
- **[`loopita`](../loopita)** installed alongside, for distributing complex queue items
  across sub-agents (Tethr degrades gracefully to doing work directly without it).

## Usage

Start a session and ask for Tethr:

```text
> Start Tethr — be my daily companion.
```

The session reads `tethr/companion.py`'s `SYSTEM_PROMPT` (the single source of truth for
Tethr's behavior) and adopts it: personality, chat capture, the self-wake queue loop, the
nightly dream stage. For an always-on setup that survives terminal closure, run the
bootstrap script instead — it starts the intake listener plus a `claude --bg` companion:

```bash
PYTHONPATH=. python3 scripts/tethr-watch
```

Push work in from outside (with the intake listener running):

```bash
curl -X POST localhost:8765 --data 'look into that flaky deploy job'
```

Configuration is environment-driven: `TETHR_DB_PATH` (default `~/.tethr/tethr.db`),
`TETHR_IDEAS_PATH` (default `~/.tethr/ideas/`), `TETHR_MEMORY_PATH` (default
`~/.tethr/memory/`), `TETHR_INTAKE_PORT` (default `8765`).

## Layout

```text
tethr/
├── SKILL.md                  # skill entry point: becoming Tethr, detached mode, config
├── tethr/                    # stdlib-only Python package
│   ├── companion.py          # SYSTEM_PROMPT (the behavior contract) + chat-capture + activity log helpers
│   ├── store.py              # SQLite queue/audit/memory/activity/proposal/digest store (WAL, leases, fencing)
│   ├── triage.py             # triage prompt builder + response validation
│   ├── dream_stage.py        # nightly reconciliation, file memory + staged proposals, rolling digest, housekeeping
│   ├── intake_http.py        # localhost ack-after-write capture listener
│   └── config.py             # env-derived paths and constants
├── scripts/                  # tethr-watch (bootstrap), tethr-dream (debug entry)
├── references/               # operations learnings, custom daily-loop pattern
├── tests/                    # pytest suites for store/triage/dream/intake/capture
├── docs/ + initial-spec.md   # product spec, requirements brainstorm, v1 plan
└── README.md
```

## Status

Personal project, in daily operation on the author's machine. The dream-cycle v2 build adds
a structured activity log (so reconciliation sees chat-side work, not just audits), a
six-section digest, auto-applied durable memory files (frontmatter + `MEMORY.md` index)
with human-gated proposals for anything that changes behavior/config/permissions/code, and a
rolling multi-day + weekly synthesis. Digest prose is now persisted. Known limitations are
documented honestly in [`references/operations.md`](./references/operations.md) (notably:
cron firing times drift). Deferred follow-ups: a nightly transcript sweep, a timed ~7am push
(delivery is currently at next check-in), and full launchd permanence across reboot/hard-kill.

## Development

```bash
cd tethr
PYTHONPATH=. python3 -m pytest tests/
```

## License

[MIT](./LICENSE)
