# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project

No Bad Idea — the Swarm Brainstorming Skill ("The Court Jester Protocol"), an agentic architecture that fans out many low-context sub-agents with extreme personas to generate ideation volume, then clusters and synthesizes the output. See `initial-spec.md` for the full spec and `README.md` for a project overview.

This repo is the **canonical source** for the distributable `swarm-brainstorm` skill, published to `github.com/Ekko-Coleman/no-bad-idea` and installable via `npx skills add Ekko-Coleman/no-bad-idea`. The skill itself is the repo's deliverable — not just spec/planning docs.

## Working Conventions

- The skill lives at `skills/swarm-brainstorm/` (SKILL.md + `scripts/`, `references/`, `workflows/`, `eval/`). It is self-contained: internal references are relative to the skill root, so the directory is portable as-is.
- For in-repo dogfooding the skill is symlinked at `.claude/skills/swarm-brainstorm -> ../../skills/swarm-brainstorm` (gitignored) so Claude Code auto-loads it. Recreate with `ln -s ../../skills/swarm-brainstorm .claude/skills/swarm-brainstorm` after a fresh clone.
- Treat `initial-spec.md` as the source of truth for architecture and terminology; keep new docs consistent with its stage names (Evaluator & Seed Harness, Orchestrator, discriminator passes, etc.).
- Plans live in `docs/plans/`, brainstorm output lives in `docs/brainstorms/` — follow existing naming (`YYYY-MM-DD-NNN-*.md`).
- `.agents/` holds agent working state (learnings, knowledge, session history). Don't hand-edit generated files there unless asked.
