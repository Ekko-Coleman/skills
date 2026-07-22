# Swarm Brainstorm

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
npx skills add Ekko-Coleman/skills@swarm-brainstorm

# ...or install globally for all projects
npx skills add Ekko-Coleman/skills@swarm-brainstorm -g
```

## Requirements

- **Claude Code** with the `Workflow` and `Artifact` tools available (the swarm fan-out and
  council run as Workflow scripts; the final report is published as an Artifact).
- **Python 3.11+** for the Stage 4 filter, cost/ledger, calibration, council tally, and HTML
  report scripts:

  ```bash
  pip install -r scripts/requirements.txt
  ```

  (`scikit-learn`, `wordfreq`, `numpy`. `sentence-transformers` is optional and off by
  default — only needed for the `--fallback-embeddings` escape hatch.)
- **Node.js** for the Workflow scripts. They use Node built-ins only — no `npm install`.

The offline evaluation layer (`eval/`) is developer-only and not on the runtime hot path;
its heavier dependencies are documented and commented out in `eval/requirements.txt`.

## Usage

Invoke the skill with a problem statement and an optional swarm size:

```text
/swarm-brainstorm <problem statement> [size: s|m|l|xl or a number]
```

Size tiers map to mixed opus/sonnet/haiku fleets (roughly 14 / 28 / 56 / 112 agents for
s/m/l/xl). If no size is given, a conservative default is used. Output lands in
`runs/<run-id>/` with `report.md` (baseline vs. emergent ideas, or a truthful "no outliers"
outcome report) and a self-contained `report.html`.

> [!CAUTION]
> Larger tiers fan out a lot of parallel model calls and trip a cost-confirmation gate
> before running. Start small (`s`/`m`) when validating a prompt; reserve `l`/`xl` for
> problems that genuinely warrant the volume.

## Layout

```text
swarm-brainstorm/
├── SKILL.md               # the skill entry point
├── scripts/               # Python filter, ledger, calibration, tally, and report scripts
├── references/            # personas, orchestration, council — depth loaded on demand
├── workflows/             # Workflow scripts for the swarm fan-out and council
├── eval/                  # developer-only offline evaluation layer
├── docs/                  # requirements brainstorms and implementation plans
└── initial-spec.md        # product specification / source of truth for architecture
```

## Local development / dogfooding

To use the skill from *inside this repo* while developing it, symlink it into the
workspace's `.claude/skills/` so Claude Code auto-loads it (this symlink is gitignored):

```bash
# from the repo root
mkdir -p .claude/skills
ln -s ../../swarm-brainstorm .claude/skills/swarm-brainstorm
```

Run the test suites from this directory:

```bash
python -m pytest scripts/tests eval/tests
node workflows/swarm.workflow.test.js
node workflows/council.workflow.test.js
```

## License

[MIT](./LICENSE)
