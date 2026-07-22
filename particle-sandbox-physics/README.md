# Particle Sandbox Physics

`particle-sandbox-physics` is a Claude Code skill that turns the model into a
**graduate-level physics and materials engine** for building a real-time particle
sandbox. It encodes the governing equations, the *canonical numeric parameters* you
actually need (Lennard-Jones ε/σ, Van der Waals a/b, CODATA 2022 constants), a clear
integrator-selection rule, an executable conservation-law validation harness, and open
scientific datasets with explicit licensing.

The hard-won lessons — symplectic integrators, cutoff shifting, unit consistency — are
front and center because they are the things that silently break a simulation that
otherwise looks correct. Numbers are loaded from `data/` or reference tables, never
retyped from memory, because a mis-typed constant is a classic invisible bug.

> [!WARNING]
> This skill assumes a **non-commercial** sandbox. It bundles/fetches PDG data under
> CC-BY-NC, and the bundled periodic table carries a CC-BY-SA share-alike obligation. If
> your project is or becomes commercial, read [`LICENSES.md`](./LICENSES.md) first — some
> data must be swapped out, and **no** NIST Standard Reference Data may ever be bundled.

## Install

Using the [skills.sh](https://skills.sh) CLI:

```bash
# Install into the current project
npx skills add Ekko-Coleman/skills@particle-sandbox-physics

# ...or install globally for all projects
npx skills add Ekko-Coleman/skills@particle-sandbox-physics -g
```

## Requirements

- **Claude Code** — the skill activates whenever you build, debug, or reason about a
  particle simulation, physics engine, molecular dynamics, N-body/orbital mechanics, SPH
  fluids, thermodynamics, electromagnetism, or a subatomic mode.
- **Python 3** for the validation and data scripts. They are **standard-library only**,
  with one optional exception: `gen_constants.py` prefers `scipy.constants` when available
  and falls back gracefully without it. No `pip install` needed to run the harness.

## Usage

The skill routes a request to one of its physics modes; you can name the mode explicitly
or just ask a physics question:

```text
[classical | md | fluid | em | subatomic | validate | <physics question>]
```

A few examples:

```text
> Build a stable two-body orbit — which integrator should I use?
> My molecular-dynamics energy is drifting. What's wrong?
> Set up a Lennard-Jones argon melt and validate it against experiment.
```

The scripts are **deterministic — run them, don't emulate them**. Each mechanics script
ships a `--self-test`:

```bash
cd particle-sandbox-physics
python3 scripts/check_conservation.py --self-test    # elastic/inelastic collisions
python3 scripts/validate_integrator.py --self-test   # Kepler-orbit drift across integrators
```

> [!NOTE]
> The three rules that prevent most silent bugs: **(1)** use a symplectic integrator for
> conservative dynamics (default velocity Verlet); **(2)** keep unit consistency — pick one
> internal system, convert only at the boundaries; **(3)** shift the Lennard-Jones potential
> at the cutoff (`r_c = 2.5σ`) and initialize on a lattice, not overlapping.

## Layout

```text
particle-sandbox-physics/
├── SKILL.md                  # entry point: mode decision tree + the three anti-bug rules
├── references/               # depth loaded on demand
│   ├── integrators.md        # comparison table, velocity Verlet, timestep stability
│   ├── potentials.md         # Lennard-Jones, Coulomb, gravity, Morse, Van der Waals a/b
│   ├── constants.md          # CODATA 2022 quick table
│   ├── units.md              # unit rules, conversions, reduced & natural units
│   ├── domains.md            # governing equations: mechanics, MD, thermo, fluids, EM, particle physics
│   └── test_cases.md         # six canonical validation cases with reference values
├── scripts/                  # deterministic, stdlib-only helpers
│   ├── validate_integrator.py  # Kepler-orbit drift test across integrators
│   ├── check_conservation.py   # momentum/energy checks for collisions
│   ├── lj_force.py             # LJ potential/force with cutoff shifting
│   ├── unit_convert.py         # SI + LJ reduced↔SI conversions (argon anchors)
│   ├── gen_constants.py        # regenerate data/constants.json (prefers scipy)
│   └── fetch_data.py           # dry-run/download PDG, AME/NUBASE, COD datasets
├── data/                     # bundled facts
│   ├── periodic_table.json     # 119 elements (Bowserinator, CC-BY-SA 3.0)
│   └── constants.json          # CODATA 2022 fundamental constants
├── LICENSES.md               # data provenance & licensing manifest — read before redistributing
└── README.md
```

## Data & licensing

Two datasets are **bundled**: a 119-element periodic table (CC-BY-SA 3.0, share-alike) and
CODATA 2022 constants (facts, freely usable). Larger or license-gated datasets — PDG
particles (CC-BY-NC), AME/NUBASE nuclides (CC-BY 3.0), COD crystals (CC0) — are **fetched on
demand** via `scripts/fetch_data.py`, which prints license notes before downloading.
[`LICENSES.md`](./LICENSES.md) is the authoritative manifest, including commercial swap-outs
and the NIST Standard Reference Data that must never be shipped.

## License

[MIT](./LICENSE) for the skill's own code and prose. Bundled and fetched **data** carry
their own licenses — see [`LICENSES.md`](./LICENSES.md).

Listed on [skills.sh](https://skills.sh/Ekko-Coleman/particle-sandbox-physics).
