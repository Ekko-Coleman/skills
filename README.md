# Skills

[![skills.sh installs](https://skills.sh/b/Ekko-Coleman/skills)](https://skills.sh/Ekko-Coleman/skills)

A collection of open-source [Claude Code](https://claude.com/claude-code) skills by [Mike Coleman](https://github.com/Ekko-Coleman) — agentic workflows packaged as portable `SKILL.md` bundles, installable via [skills.sh](https://skills.sh) or a plain symlink.

Each skill lives in its own directory with its own README, license, and tests. This repo is the canonical source; skills are published individually to skills.sh.

## The skills

| Skill | What it does |
| --- | --- |
| [**loopita**](./loopita) | Meta-orchestration for complex or large work. Analyzes a task, picks an execution strategy — a single iterative pass, a bounded loop with an explicit end condition, or a parallel swarm of sub-agents — and drives it to completion while keeping the main context lean. Persists state to files, produces a detailed audit on completion, and learns across runs. |
| [**swarm-brainstorm**](./swarm-brainstorm) | Brute-force creative ideation, a.k.a. *The Court Jester Protocol*. Fans out a swarm of cheap, radically-constrained persona agents to populate the tails of the model's output distribution, statistically filters genuine outliers from both consensus and noise, and synthesizes the survivors into a baseline-vs-emergent report. |

### loopita — orchestration

Claude Code already ships the heavy machinery (the `Workflow` tool, `/loop` + `ScheduleWakeup`, sub-agents). Loopita doesn't reimplement any of it — it's a thin coordination layer that teaches the orchestrating model *when and how* to drive those primitives, plus small stdlib-only Python scripts for durable state, audit trails, reporting, and a two-tier learnings store. Reach for it when a task is too big to track in one context or benefits from parallel sub-agents.

```text
> Migrate every API route in this repo to the new auth middleware, and keep going until tests are green.
# Loopita activates, picks a strategy, slices the work, and reports an audit when done.
```

### swarm-brainstorm — swarm brainstorming

A single brainstorm prompt returns the confident *middle* of a model's output distribution. `swarm-brainstorm` goes after the tails instead: dozens of parallel persona agents generate raw volume, an embedding-free lexical-statistics filter separates real outliers from noise, and a heavyweight model synthesizes what survives. Every run is fully inspectable — raw ideas, filter detail, council ballots, and a self-contained HTML report land in `runs/<run-id>/`, even when the honest verdict is "no outliers found."

```text
/swarm-brainstorm How might we onboard users without a signup form? size: m
```

## Installation

With the [skills.sh](https://skills.sh) CLI, install any skill straight from this repo:

```bash
# Install a skill into the current project
npx skills add Ekko-Coleman/skills@loopita
npx skills add Ekko-Coleman/skills@swarm-brainstorm

# ...or globally, for all projects
npx skills add Ekko-Coleman/skills@loopita -g
```

Or install manually by symlinking a skill into your skills directory:

```bash
git clone https://github.com/Ekko-Coleman/skills.git && cd skills
ln -s "$(pwd)/loopita" ~/.claude/skills/loopita
ln -s "$(pwd)/swarm-brainstorm" ~/.claude/skills/swarm-brainstorm
```

Some skills have extra requirements (e.g. Python packages for `swarm-brainstorm`'s filter stage) — check the skill's own README before first use.

## What's a skill?

A [skill](https://code.claude.com/docs/en/skills) is a folder of markdown instructions and optional scripts that Claude Code loads on demand — no daemon, no plugin runtime. The `SKILL.md` frontmatter tells the model when to activate; `references/` and `scripts/` carry the depth so the main context stays small. That makes skills cheap to write, easy to audit, and portable across machines and projects.

## Repository layout

Each skill is a self-contained directory at the repo root — `SKILL.md` entry point,
`references/` and `scripts/` for depth, plus its own README, spec, and license:

```text
skills/
├── loopita/            # orchestration skill
└── swarm-brainstorm/   # swarm ideation skill (Court Jester Protocol)
```

## License

Each skill is licensed independently — both are currently MIT. See the `LICENSE` file inside each skill directory.
