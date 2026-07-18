# No Bad Idea

**Codename: The Court Jester Protocol**

`swarm-brainstorm` is a Claude Code skill for brute-force creative ideation. A single
brainstorm prompt returns the confident *middle* of a model's output distribution. This
skill instead fans out a swarm of cheap, radically-constrained persona agents in parallel
to populate the *tails* of that distribution, then runs an embedding-free lexical
statistics step to separate genuine outliers from both dense consensus and incoherent
noise, and finally synthesizes the survivors with a heavyweight model — presenting the
conventional-wisdom baseline next to the emergent ideas.

It is a rig for testing an unvalidated bet, not a productionized creativity tool. Every
run is disposable and fully inspectable: everything the pipeline produces lands in a
`runs/<run-id>/` directory (raw ideas, filter detail, council ballots, a self-contained
`report.html`) so a human can see exactly what happened at each stage — even when the
honest verdict is "no outliers found."

See [`initial-spec.md`](./initial-spec.md) for the full architecture and premise.

## Install

Using the [skills.sh](https://skills.sh) CLI:

```bash
# Install into the current project
npx skills add Ekko-Coleman/no-bad-idea

# ...or install globally for all projects
npx skills add Ekko-Coleman/no-bad-idea -g
```

The repo hosts a single skill, so the command above auto-discovers it. To be explicit:

```bash
npx skills add Ekko-Coleman/no-bad-idea@swarm-brainstorm
```

## Requirements

- **Claude Code** with the `Workflow` and `Artifact` tools available (the swarm fan-out and
  council run as Workflow scripts; the final report is published as an Artifact).
- **Python 3.11+** for the Stage 4 filter, cost/ledger, calibration, council tally, and HTML
  report scripts:

  ```bash
  pip install -r skills/swarm-brainstorm/scripts/requirements.txt
  ```

  (`scikit-learn`, `wordfreq`, `numpy`. `sentence-transformers` is optional and off by
  default — only needed for the `--fallback-embeddings` escape hatch.)
- **Node.js** for the Workflow scripts. They use Node built-ins only — no `npm install`.

The offline evaluation layer (`skills/swarm-brainstorm/eval/`) is developer-only and not on
the runtime hot path; its heavier dependencies are documented and commented out in
`eval/requirements.txt`.

## Usage

Invoke the skill with a problem statement and an optional swarm size:

```text
/swarm-brainstorm <problem statement> [size: s|m|l|xl or a number]
```

Size tiers map to mixed opus/sonnet/haiku fleets (roughly 14 / 28 / 56 / 112 agents for
s/m/l/xl); larger tiers trip a cost-confirmation gate. If no size is given, a conservative
default is used. Output lands in `runs/<run-id>/` with `report.md` (baseline vs. emergent
ideas, or a truthful "no outliers" outcome report) and a self-contained `report.html`.

## Repository layout

```text
no-bad-idea/
├── skills/swarm-brainstorm/   # the installable skill (SKILL.md + scripts/references/workflows/eval)
├── docs/
│   ├── brainstorms/           # requirements brainstorms
│   └── plans/                 # implementation plans
├── initial-spec.md            # product specification / source of truth for architecture
└── README.md
```

## Local development / dogfooding

To use the skill from *inside this repo* while developing it, symlink it into the project's
`.claude/skills/` so Claude Code auto-loads it (this symlink is gitignored):

```bash
ln -s ../../skills/swarm-brainstorm .claude/skills/swarm-brainstorm
```

Run the test suites from the skill directory:

```bash
cd skills/swarm-brainstorm
python -m pytest scripts/tests eval/tests
node workflows/swarm.workflow.test.js
node workflows/council.workflow.test.js
```

## License

[MIT](./LICENSE)
