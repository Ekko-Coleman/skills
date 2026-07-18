---
title: "feat: Swarm Brainstorming Skill (Court Jester Protocol)"
type: feat
status: completed
date: 2026-07-01
deepened: 2026-07-01
origin: docs/brainstorms/2026-07-01-swarm-brainstorm-skill-requirements.md
---

# feat: Swarm Brainstorming Skill (Court Jester Protocol)

## Summary

Build a Claude Code skill that fans out a swarm of cheap, persona-driven agents
via dynamic Workflows, filters their raw one-line ideas down to statistical
outliers with an embedding-free Python step, synthesizes the survivors with a
heavyweight model, and presents them against the conventional-wisdom baseline.
An offline `creativity-eval` layer (semantic entropy + multi-agent judge) scores
each run against the MacGyver dataset to test whether the swarm actually beats a
single strong prompt.

---

## Problem Frame

LLMs cluster around safe, high-probability answers, so a single brainstorm prompt
returns the confident middle of the distribution. The bet (see origin:
`docs/brainstorms/2026-07-01-swarm-brainstorm-skill-requirements.md`) is that the
interesting ideas live in the tails, and that with cheap inference those tails
become harvestable — *if* we can force enough variance to populate them and
cheaply separate isolated signal from dense consensus and incoherent noise.

This is an **experiment on an unvalidated premise**. The whole build is a rig to
find out whether outlier extraction yields genius. Two consequences shape the
plan: (1) the Stage 4 filter is the gating component — it defines both the
baseline and the outliers, so a weak filter makes the success metric
unmeasurable, which is why it is built and validated first; (2) cost is
deliberately capped low until real quota burn is observed.

---

## Requirements

Traced from the origin requirements doc. R-IDs below are plan-local and map to
origin R-IDs noted in parentheses.

**Seed generation (Stage 1)**

- R1. Generate a configurable number of distinct radical personas per run, each a
  short adopted perspective (origin R1).
- R2. Apply negative and forced constraints to sub-prompts — banned
  buzzwords/jargon, word limits, forced material/budget/format constraints
  (origin R2).
- R3. Run a variance-calibration batch before the full swarm, measuring output
  similarity with the same statistical engine as Stage 4 and tightening
  constraints / raising temperature when outputs are too similar (origin R3).

**Swarm generation (Stage 3)**

- R4. Each swarm agent receives only its persona, its constraints, and a targeted
  slice of the problem — never the full backstory (origin R4).
- R5. Each agent outputs exactly one or two sentences, enforced structurally
  (origin R5).
- R6. The swarm runs as a dynamic Workflow fan-out; collected ideas retain
  lightweight provenance (persona + constraint that produced each) (origin R6).
- R7. Swarm agents use Haiku 4.5 (origin R7).

**Orchestration & cost guardrails (Stage 2)**

- R8. Default to a small, conservative swarm size with an explicit,
  user-overridable ceiling (origin R8).
- R9. Report projected agent count and a cost/quota estimate before a run, and
  actuals after (origin R9).
- R10. Require explicit confirmation before spawning beyond the conservative
  default (origin R10).
- R11. Enforce a hard per-run agent ceiling and abort cleanly if it would be
  exceeded, accounting for the Workflow runtime's ~16-concurrent and
  1000-lifetime caps; calibration batches and blob retries count against the
  ceiling (origin R11).
- R12. Rely on the dynamic Workflow runtime for concurrency, rate-limit handling,
  and retries rather than reimplementing async pool management (origin R12).

**Outlier filtering (Stage 4)**

- R13. The filter is embedding-free by default, using statistical NLP —
  MinHash/Jaccard near-duplicate collapse, TF-IDF + cosine clustering, and
  rarity/surprisal scoring (origin R13).
- R14. Identify dense consensus clusters, record their counts as the baseline
  heuristic, and discard duplicate text (origin R14).
- R15. Extract sparse, isolated ideas as outliers, capped at a top-N most-distant
  set (target 20–50) (origin R15).
- R16. Provide neural embeddings as an explicit, flag-gated fallback used only
  when lexical methods cannot separate signal from noise (origin R16).
- R17. When no outliers are found, signal Stage 1 to retry with doubled
  constraints and higher temperature, bounded by a retry cap (origin R17).

**Synthesis & output (Stage 5)**

- R18. Pass the top-N outliers to a heavyweight model for evaluation (origin
  R18).
- R19. Feasibility-filter as a harsh critic: discard physically impossible,
  hallucinated, or incoherent word-salad outliers before synthesis (origin R19).
- R20. Synthesize surviving concepts into polished, actionable strategies (origin
  R20).
- R21. Produce a final artifact contrasting the baseline against the synthesized
  emergent ideas (origin R21).

**Evaluation & validation (offline)**

- R22. Provide an offline evaluation layer built on the `creativity-eval` kit,
  run to validate a run rather than in the generation hot path (origin R22).
- R23. Score swarm diversity using Semantic Entropy (entailment-clustered)
  (origin R23).
- R24. Score synthesized outliers with the kit's multi-agent judge for
  feasibility, effectiveness, and realism (origin R24).
- R25. Run against a `creativity-eval` dataset, MacGyver as the lead test bed
  (origin R25).
- R26. Keep the eval layer's semantic/embeddings machinery isolated from the
  production filter — the two layers must not be coupled (origin R26).

---

## Key Technical Decisions

- KTD1. **Skill orchestrates; Workflow generates; Python filters after.** The
  skill (main loop) drives the flow. The swarm runs entirely inside a dynamic
  Workflow. The workflow's collected ideas reach the skill **in-band, as the
  `Workflow(...)` tool result** (the skill is the caller) — not via disk. The
  skill then persists that result to `ideas.json` as a resumable checkpoint and
  runs the Stage 4 Python step *after* the workflow completes. Rationale:
  Workflow scripts are pure JS with no filesystem or Python access, so
  scikit-learn-style stats cannot run inside them; this matches the origin's
  "Python step after the swarm" decision (see origin). The real integration risk
  is not payload *retrieval* but the tool-result *size ceiling* — confirmed in
  U4's smoke test (see KTD8).
- KTD2. **The swarm workflow is a shipped, parameterized script.** Ship
  `swarm.workflow.js` and invoke it via `Workflow({scriptPath, args})`, passing
  personas, constraints, problem slice, size, and model through `args` rather
  than re-authoring JS each run. Rationale: reuse, resumability, and a stable
  script the skill does not regenerate.
- KTD3. **Embedding-free filter stack, scaled for a tiny short-text corpus
  (n≈24–200).** Default representation is **character-n-gram TF-IDF**
  (`analyzer="char_wb", ngram_range=(3,5), min_df=2`) — robust to typos and
  surface variation and empirically competitive with neural embeddings on very
  short text; a word-level TF-IDF copy is kept for interpretability and an
  *unpruned* copy for rarity scoring. Near-duplicate collapse uses **exact
  pairwise similarity** (cosine on the TF-IDF matrix, or char-n-gram Jaccard,
  threshold ≈0.75) — MinHash/LSH is dropped as over-engineering at n≤200 where
  n²≤40k comparisons run instantly. Consensus clustering (the baseline) uses
  **agglomerative clustering** on cosine distance cut at a threshold, with
  **HDBSCAN** (`sklearn.cluster`, ≥1.3) as an alternate density mode; DBSCAN is
  dropped — over high-dimensional sparse short-text vectors its single global
  `eps` collapses to all-noise or one-cluster. k-means+silhouette is a diagnostic
  only, not the decision-maker. Outliers are ranked by **isolation in the
  similarity matrix** (least-similar-to-corpus / HDBSCAN noise set), with lexical
  surprisal a *secondary* feature only — because rarity ≠ novelty (raw rarity
  floats typos and gibberish). A spell-check / general-frequency gate
  (`wordfreq` or `pyspellchecker`) plus an OOV-ratio / length floor suppress
  typos and word-salad before ranking. Neural embeddings (a small local
  sentence-transformer) sit behind a `--fallback-embeddings` flag, off by
  default, as the paraphrase-aware escape hatch when lexical clustering
  degenerates. Optional themes view uses NMF, not LDA (LDA is unstable on tiny
  short-text corpora). Rationale: matches origin's embedding-free intent while
  correcting two methods that are mis-scaled for this corpus size; honest
  limitation remains that lexical methods catch surface novelty better than
  semantic novelty, which is what the fallback flag exists for.
- KTD4. **Conservative cost defaults — minimal guard for the first experiment.**
  Default swarm size ~24; require explicit confirmation to exceed 50; hard per-run
  ceiling ~200. Enforcement is a **single per-run agent counter** checked against
  the ceiling before each spawn (swarm + calibration + any retry all decrement the
  same counter), plus confirm-to-scale above 50. Rationale: this satisfies the
  origin's R8–R11 (small default, overridable ceiling, confirm-to-scale, hard cap)
  with the least machinery — right-sized for an unvalidated experiment whose own
  U10 gate may kill the premise. The more elaborate cost machinery a review pass
  surfaced (a three-way `cal`/`swarm`/`retry` sub-cap partition, a
  `min_viable_swarm` floor, and a persisted cross-run lifetime counter against the
  1000-agent session cap) is **deferred to post-U10 hardening** (see Scope
  Boundaries) — it only earns its cost once repeated, larger, sequential runs are
  actually happening. For now SKILL.md carries a plain reminder to stop launching
  new runs when the session nears the 1000-agent lifetime cap. These numbers are
  config, not hardcoded.
- KTD5. **Calibration and filter share stats *primitives*, not decisions.**
  `stats.py` exposes primitives only — vectorize (char-n-gram TF-IDF),
  pairwise-similarity matrix, isolation scoring. Calibration (U6) composes a
  scalar diversity score on top; the filter (U2) composes cluster assignments +
  isolation ranks on top. They share the vectorization/similarity core so "too
  similar" means the same thing in both, but each owns its own decision.
  Rationale: get consistency without coupling the two stages' logic (avoid the
  inappropriate-intimacy trap of one function doing both).
- KTD6. **Model roles.** Haiku 4.5 (`model: 'haiku'`) for swarm agents; Opus 4.8
  (`model: 'opus'`) for synthesis and, where an Anthropic model is used, the eval
  judge. Rationale: current-generation replacements for the origin's retired
  3.5-series; cheap-fast for volume, high-reasoning for synthesis.
- KTD7. **Eval layer isolated by directory and dependency.** The eval lives in
  `eval/` with its own `requirements.txt` (ChromaDB, entailment model), run via a
  separate command, never imported by the hot-path filter. Rationale: the eval is
  deliberately semantic/embeddings-heavy and offline; the filter is deliberately
  lexical and online (origin R26).
- KTD8. **Disk run-directory as resumable checkpoint (not transport).** Each run
  creates `runs/<run-id>/` holding `seeds.json`, `ideas.json`, `baseline.json`,
  `outliers.json`, `ledger.json`, `report.md`, and `eval.json`. The skill writes
  the workflow's tool-result to `ideas.json`; `filter.py` reads it and writes
  `baseline.json` + `outliers.json`. These file schemas ARE the inter-stage API
  contract (see "Run-directory schemas" below) — the whole point of KTD8 is
  resumability and inspection, so the shapes must be pinned to prevent U2 (built
  first) and U4 (built later) from drifting. To keep the in-band tool-result
  small (KTD1), swarm agents return a `constraint_id` (resolvable from
  `seeds.json`) rather than echoing full constraint text, and `filter.py`
  preserves per-idea provenance from `ideas.json` into `outliers.json` so
  synthesis and eval can attribute a surviving idea to its persona/constraint.
- KTD9. **Budget arithmetic is scripted, not prose.** The per-run agent counter
  (KTD4) lives in `estimate.py`, which exposes deterministic `spend()` / `check()`
  functions returning an allow/deny verdict and the updated count. SKILL.md
  *calls* these (shells out) rather than doing the arithmetic itself — an LLM
  following prose cannot be trusted with off-by-one-sensitive budget accounting
  across a multi-step run. The counter persists in the run directory
  (`ledger.json`) for inspection; cross-run persistence is deferred with the
  lifetime counter (KTD4).
- KTD10. **Calibration and blob-retry: simple loops for the first build.**
  Calibration caps its tries and, on exit, records its final
  `{constraint_level, temperature, best_score, cleared}` to `seeds.json` so a
  human (and blob-retry) can see where it landed. Blob-retry, on zero outliers,
  escalates constraints and re-runs, bounded by the shared per-run counter and a
  try cap. The cross-loop optimizations a review pass surfaced (blob-retry
  resuming from calibration's endpoint, delta-tracking with rollback-to-best,
  short-circuiting the swarm when calibration predicts a blob) are **deferred to
  post-U10 hardening** — they optimize redundant work that a once-run experiment
  does not yet pay for. The one cheap signal kept now: if calibration exhausted
  its tries without ever clearing the floor, SKILL.md notes that in the run so a
  downstream null result is read with that context.
- KTD11. **Measurement validity is where the rigor goes.** The experiment only
  answers anything if the comparison is fair, so these are load-bearing, not
  optional: (a) the single-prompt baseline is drawn as K independent samples where
  K equals the swarm's *returned* count (or entropy is sample-size-normalized), so
  the head-to-head measures per-sample diversity, not sample count; (b) the U10
  filter checkpoint tunes parameters on one real run and then judges pass/fail on
  a **separate held-out run**, so it cannot certify an over-fit filter;
  (c) yield/health telemetry (scheduled-vs-returned, schema-rejection count,
  retry/latency signals) is attached to *every* run outcome — a weak result with
  degraded telemetry is **inconclusive**, not a premise null; (d) the Semantic
  Entropy metric is validated against a deliberately-incoherent control set (not
  just a near-duplicate set) — if it cannot distinguish scattered noise from
  genuine diversity, the quantitative verdict leans on the judge's realism scores
  instead. Rationale: reviewers found the plumbing over-built and the measurement
  under-built for an experiment; rigor belongs on the measurement.

---

## High-Level Technical Design

### Data flow across stages

```mermaid
flowchart TB
  U[User: problem statement + size] --> SK[Skill: SKILL.md orchestration]
  SK --> GATE{Cost gate<br/>partition budgets, size > default?}
  GATE -->|confirm needed| CONF[Confirm with user]
  CONF --> SEED
  GATE -->|ok| SEED[Stage 1 seeds<br/>personas + constraints]
  SEED --> CAL{Calibration<br/>variance OK? within counter}
  CAL -->|too similar| SEED
  CAL -->|ok| WF[Stage 3 swarm<br/>Workflow scriptPath+args]
  WF --> IDEAS[(ideas.json)]
  IDEAS --> FILT[Stage 4 filter.py<br/>dedup + baseline + outliers]
  FILT --> BASE[(baseline.json)]
  FILT --> OUT[(outliers.json)]
  OUT -->|empty: blob| SEED
  OUT --> SYN[Stage 5 synthesis<br/>heavyweight agent]
  BASE --> ART
  SYN --> ART[report.md<br/>baseline vs emergent]
  IDEAS -.offline.-> EV[eval/run_eval.py<br/>semantic entropy + judge]
  OUT -.offline.-> EV
  EV --> EVJ[(eval.json)]
```

### Orchestration control flow (loops and gates)

```mermaid
flowchart TB
  START[Start run] --> G{Cost gate<br/>per-run counter vs ceiling<br/>confirm if size > 50}
  G -->|size > 50| CONF{Confirm}
  CONF -->|decline| DFLT[Offer: proceed at default 24, or abort]
  CONF -->|accept| S
  G -->|ok| S[Generate seeds]
  S --> C[Calibrate: small batch + diversity score<br/>cap tries]
  C -->|below floor, tries left| TIGHTEN[Escalate constraints, raise temp] --> S
  C -->|cleared floor or tries spent| SW[Run swarm within counter]
  SW --> F[Filter: baseline + outliers<br/>record yield/health telemetry]
  F -->|outliers found| SY[Synthesize + build artifact]
  F -->|zero outliers, counter allows| BR[Escalate constraints, re-run] --> SW
  F -->|zero outliers, budget/tries spent| REP[Report: outliers not found<br/>+ calibration/yield context]
  SY --> DONE[Artifact ready]
```

Both diagrams render authoritative plan content; the prose in Implementation
Units below is the source of truth where they disagree. The **cost gate runs
before calibration** so all spend (calibration, swarm, retries) decrements one
per-run counter, and **blob retry re-runs the swarm directly without re-entering
calibration**. The heavier control machinery (sub-cap partition, transient-vs-
variance split, failure-reason taxonomy) is deferred to post-U10 hardening.

### Run-directory schemas (the inter-stage API)

The per-run JSON files are the contract between the skill, the workflow, and the
Python steps. Pin these shapes so U2 (built first) and U4 (built later) cannot
drift. Field-level detail is settled in U2/U4; the load-bearing invariants are:

- `seeds.json` — list of `{id, persona, constraints, problem_slice, temperature}`
  plus calibration-endpoint metadata `{constraint_level, temperature,
  best_score, cleared}` (KTD10). `id`/`persona_id` are the join keys other stages
  dereference back to full text.
- `ideas.json` — `{ideas: [{text, persona_id, constraint_id}], scheduled,
  returned}`; provenance by id, not echoed text (KTD1/KTD8); `scheduled`/`returned`
  carry the yield telemetry (KTD11).
- `baseline.json` — consensus clusters with counts; a distinct empty/degenerate
  marker when no consensus formed (distinct from the blob case).
- `outliers.json` — top-N isolated ideas **with provenance ids preserved**; an
  empty list is the explicit "no outliers" sentinel (distinct from an error).
  `filter.py` passes the ids through unchanged; dereferencing an id to full
  persona/constraint text happens at the skill/synthesis boundary by joining
  against `seeds.json` (neither the JS workflow nor `filter.py` needs the text).
- `ledger.json` — the per-run agent counter, written by `estimate.py`'s scripted
  spend/check (KTD9).
- `eval.json` — per-metric scores plus health telemetry (scheduled/returned,
  schema-rejection count, retry/latency signals) attached to every outcome (KTD11).

---

## Output Structure

Greenfield skill package. The per-unit `**Files:**` sections are authoritative;
this tree shows the intended shape.

```text
skills/swarm-brainstorm/
  SKILL.md                     # orchestration spine (U1)
  references/
    personas.md                # persona + constraint library and generation guidance (U3)
    orchestration.md           # workflow-authoring + cost-guardrail guidance (U1, U5)
    filtering.md               # Stage 4 method guidance (U2)
    synthesis.md               # Stage 5 guidance + artifact format (U8)
  workflows/
    swarm.workflow.js          # parameterized dynamic Workflow script (U4)
  scripts/
    stats.py                   # shared similarity primitives (U2, U6)
    filter.py                  # Stage 4: dedup, baseline, outliers (U2)
    calibrate.py               # variance calibration measure (U6)
    estimate.py                # scripted per-run agent counter + cost estimate (U5)
    requirements.txt           # scikit-learn>=1.3, wordfreq, numpy
    tests/
      test_stats.py
      test_filter.py
      test_calibrate.py
      test_estimate.py
  eval/
    run_eval.py                # semantic entropy + orchestration (U9)
    judge.py                   # multi-agent judge wrapper (U9)
    datasets.py                # MacGyver loader / vendored subset (U9)
    requirements.txt           # creativity-eval deps (chromadb, entailment model)
    tests/
      test_run_eval.py
  runs/                        # gitignored per-run artifacts (KTD8)
    .gitkeep
```

---

## Implementation Units

### U1. Skill scaffold and orchestration spine

- **Goal:** Create the skill package and the `SKILL.md` that defines the
  end-to-end flow (input → seeds → calibrate → cost gate → swarm → filter →
  synthesis → artifact), the invocation contract, and how the skill drives the
  Workflow tool and the Python steps.
- **Requirements:** R12; frames F1.
- **Dependencies:** none.
- **Files:** `skills/swarm-brainstorm/SKILL.md`,
  `skills/swarm-brainstorm/references/orchestration.md`,
  `skills/swarm-brainstorm/runs/.gitkeep`, `.gitignore` (ignore
  `runs/*` except `.gitkeep`).
- **Approach:** SKILL.md is the prose orchestration contract, not code. It
  specifies the run-directory convention and file schemas (KTD8), the stage
  sequence (cost gate → calibration → swarm → filter → synthesis), ownership of
  the agent ledger (KTD9), and the hand-off points where the skill invokes
  `Workflow(...)` and shells out to `scripts/filter.py`. `orchestration.md` holds
  the detailed workflow-authoring, budget-partition, and loop guidance referenced
  by SKILL.md.
- **Patterns to follow:** existing compound-engineering skills for SKILL.md
  frontmatter and reference-file structure (e.g., the ce-brainstorm skill layout
  under the plugin cache).
- **Test scenarios:** Test expectation: none — scaffolding and prose orchestration.
- **Verification:** The skill is discoverable and invocable; a dry read of
  SKILL.md walks a reader through all five stages plus the eval hand-off without
  gaps.

### U2. Stage 4 filter engine (embedding-free)

- **Goal:** Build the outlier filter — the gating component — that collapses
  near-duplicates, extracts the consensus baseline, and ranks outliers, all
  without neural embeddings.
- **Requirements:** R13, R14, R15, R16.
- **Dependencies:** none (built first, before the swarm, to validate the bet
  early).
- **Files:** `skills/swarm-brainstorm/scripts/stats.py`,
  `skills/swarm-brainstorm/scripts/filter.py`,
  `skills/swarm-brainstorm/scripts/requirements.txt`,
  `skills/swarm-brainstorm/scripts/tests/test_stats.py`,
  `skills/swarm-brainstorm/scripts/tests/test_filter.py`.
- **Approach:** `stats.py` exposes similarity *primitives* only (char-n-gram
  TF-IDF vectorization, an exact pairwise-similarity matrix, isolation scoring)
  per KTD5. `filter.py` reads `ideas.json`, collapses near-duplicates by exact
  pairwise similarity (threshold ≈0.75), clusters the survivors with agglomerative
  clustering on cosine distance cut at a threshold (HDBSCAN as an alternate mode),
  records each consensus cluster's count as the baseline (`baseline.json` — with a
  distinct empty/degenerate marker when no consensus forms), ranks the remaining
  isolated points by similarity-isolation with lexical surprisal as a secondary
  feature, applies a `wordfreq`/OOV/length gate to drop typos and word-salad, and
  writes the top-N most-isolated as `outliers.json` (N configurable, default 30)
  **with per-idea provenance preserved** (KTD8). Rarity is computed on an
  *unpruned* vocabulary while clustering uses the *pruned* (`min_df=2`) one. A
  `--fallback-embeddings` flag swaps in a local sentence-transformer but is off by
  default and not exercised in the hot path.
- **Patterns to follow:** scikit-learn `TfidfVectorizer(analyzer="char_wb",
  ngram_range=(3,5))`, `AgglomerativeClustering`, `sklearn.cluster.HDBSCAN` (≥1.3),
  `cosine_similarity`; `wordfreq` for the general-frequency gate. Keep
  provider-specific fallback code isolated behind the flag. (See Sources for the
  short-text scaling rationale.)
- **Test scenarios:**
  - Happy path: given 100 synthetic ideas with 3 obvious dense themes plus 5
    deliberately weird-but-well-formed one-offs, the filter records 3 baseline
    clusters and the 5 one-offs appear in the outlier set.
  - Dedup: near-identical paraphrases (same idea, reworded) collapse and do not
    inflate the count as distinct ideas.
  - Typo/gibberish suppression: ideas that are isolated only because they contain
    misspellings or keyboard-mash are gated out by the `wordfreq`/OOV/length check
    and do NOT appear as outliers, while a well-formed idea using common words to
    express an orthogonal concept IS surfaced.
  - Top-N cap: given more qualifying outliers than N, exactly N are returned,
    ordered by descending isolation. (Covers AE4.)
  - Empty outliers (blob): ideas forming one giant cluster yield an empty
    `outliers.json` with the explicit "no outliers" sentinel, distinct from an
    error.
  - Degenerate baseline: a run with one outlier and no cluster meeting the
    consensus threshold writes the empty/degenerate baseline marker (distinct from
    the blob case).
  - Edge cases: empty input, single idea, all-identical input, fewer than 2
    survivors, and non-ASCII/punctuation-only content do not crash and produce
    well-formed JSON.
  - Provenance: `outliers.json` entries retain `persona_id`/`constraint_id` from
    `ideas.json`.
  - Fallback flag: with `--fallback-embeddings`, the pipeline runs end to end on a
    tiny fixture (mocked embedding call) and produces the same output schema.
- **Verification:** `pytest scripts/tests/` passes; running `filter.py` on a
  fixture `ideas.json` produces schema-valid `baseline.json` and `outliers.json`.
  This verifies **algorithmic correctness only** — that the filter implements its
  algorithm on constructed data. It does NOT establish that the stack separates
  *real* swarm output; that is a distinct real-data checkpoint in U10, because the
  fixtures assume the very separability the experiment is testing for.

### U3. Persona and constraint seed generation (Stage 1)

- **Goal:** Produce the personas and negative/forced constraints that push swarm
  agents off default consensus.
- **Requirements:** R1, R2.
- **Dependencies:** U1.
- **Files:** `skills/swarm-brainstorm/references/personas.md` (persona and
  constraint library + generation guidance); seed-assembly guidance in `SKILL.md`.
- **Approach:** `personas.md` holds a seed library of radical perspectives and a
  bank of negative constraints (banned buzzwords, forced material/budget/format
  limits, word caps) plus guidance for the skill to generate fresh combinations
  per run. The skill assembles a `seeds.json` (list of `{persona, constraints,
  problem_slice, temperature}`) that the swarm workflow consumes via `args`.
- **Patterns to follow:** the origin's example personas (industrialist, alien
  supply-chain analyst, five-year-old with cardboard).
- **Test scenarios:** Test expectation: none for the prose library; seed-assembly
  correctness is exercised through U4's `args`-parsing tests (personas/constraints
  arrive intact and distinct).
- **Verification:** A generated `seeds.json` for a sample problem contains the
  requested count of distinct personas, each with non-empty constraints and a
  problem slice.

### U4. Swarm workflow script (Stage 3)

- **Goal:** A parameterized dynamic Workflow that fans out the swarm and returns
  collected one-line ideas with provenance.
- **Requirements:** R4, R5, R6, R7, R12.
- **Dependencies:** U1, U3.
- **Files:** `skills/swarm-brainstorm/workflows/swarm.workflow.js`.
- **Approach:** The script reads `args` (`seeds`, `size`, `model`, `problem`) and
  uses `parallel()` (or `pipeline()` when calibration reuse helps) to spawn one
  agent per seed, each with `model: 'haiku'`, `effort: 'low'`, and a `schema`
  forcing a one-or-two-sentence idea plus the seed's persona/constraint id for
  provenance. Each agent's prompt contains only its persona, its constraints, and
  the problem slice — never the full context (R4). The script collects results,
  drops nulls, and `return`s `{ideas: [{text, persona_id, constraint_id}],
  scheduled, returned}` — provenance by id (not echoed text) to keep the in-band
  tool-result small (KTD1/KTD8), plus scheduled-vs-returned counts so the skill's
  ledger records *yield*, not just spawns (schema rejections and rate-limit
  degradation drop agents to null, silently shrinking the effective swarm). The
  Workflow runtime supplies concurrency and retry handling (R12); the script sets
  no async pool logic of its own.
- **Technical design (directional, not spec):**
  ```js
  // args: { seeds: [{id, persona_id, constraints, problem_slice, temperature}], model, size }
  const picked = args.seeds.slice(0, args.size)
  const ideas = await parallel(picked.map((s, i) => () =>
    agent(buildPrompt(s), { label: `swarm:${i}`, phase: 'Swarm',
      model: 'haiku', effort: 'low', schema: ONE_LINER_SCHEMA })
      .then(r => r && ({ text: r.idea, persona_id: s.persona_id, constraint_id: s.id }))))
  const kept = ideas.filter(Boolean)
  return { ideas: kept, scheduled: picked.length, returned: kept.length }
  ```
- **Patterns to follow:** the Workflow tool's `parallel()` + `schema` fan-out
  pattern; `meta` block with a pure-literal `phases` array.
- **Test scenarios:**
  - `args` parsing: given a `seeds` array and a `size` smaller than the array,
    exactly `size` agents are scheduled; provenance ids are preserved on each
    returned idea. (Pure helper — test `buildPrompt`/arg-slicing without the
    runtime.)
  - Schema shape: `ONE_LINER_SCHEMA` rejects multi-paragraph output, enforcing R5
    (validated against sample payloads).
  - Prompt isolation: `buildPrompt` output contains the persona, constraints, and
    problem slice but not the full problem backstory (R4).
  - Yield reporting: `scheduled` and `returned` are both present so the ledger can
    detect under-return (partial swarm failure).
  - Live smoke (manual, minimal): a size-3 run returns 3 ideas with provenance,
    AND confirms the tool-result size ceiling is not a concern at planned scale
    (extrapolate payload bytes toward size 200).
- **Verification:** Helper unit tests pass; a small live invocation returns
  well-formed ideas that `filter.py` can consume, and the smoke test records the
  observed per-idea payload size for the size-ceiling check (KTD1).

### U5. Cost guardrails (Stage 2)

- **Goal:** Enforce conservative defaults, estimate cost before/after, and gate
  scaling behind explicit confirmation.
- **Requirements:** R8, R9, R10, R11.
- **Dependencies:** U1, U4.
- **Files:** `skills/swarm-brainstorm/scripts/estimate.py` (scripted
  per-run counter + cost estimate), guardrail guidance in
  `skills/swarm-brainstorm/references/orchestration.md`,
  `skills/swarm-brainstorm/scripts/tests/test_estimate.py`.
- **Approach:** `estimate.py` owns a **single per-run agent counter** and exposes
  deterministic `spend()` / `check()` functions returning an allow/deny verdict
  and the updated count (KTD9) — SKILL.md calls these before every spawn rather
  than doing the arithmetic in prose. It also computes a rough cost/quota estimate
  from per-agent token assumptions, refined mid-run from the calibration batch's
  *measured* actuals so the estimate the user confirms against reflects observed
  token use, not a pre-run guess. Gate behavior: default size 24; if requested
  size > 50, signal "confirmation required" (R10, AE2, F3) — SKILL.md's decline
  branch offers "proceed at default 24" or "abort," never silent; a spawn that
  would push the counter past the ~200 ceiling is refused (R11). SKILL.md carries
  a plain reminder to stop launching runs near the 1000-agent session cap. After
  the run, actuals (including U4 yield) are recorded (R9). The three-way sub-cap
  partition, `min_viable_swarm` floor, and persisted cross-run lifetime counter
  are deferred to post-U10 hardening (see Scope Boundaries).
- **Test scenarios:**
  - Counter enforcement: `check()`/`spend()` allow spawns up to the ceiling and
    deny the one that would cross it, returning the updated count (R11).
  - Confirm threshold: sizes ≤ 50 report "no confirmation needed"; sizes > 50
    report "confirmation required". (Covers AE2.)
  - Shared counter: calibration spawns + swarm spawns + a retry all decrement the
    same counter; the retry is refused once the counter is exhausted.
  - Estimate refinement: given calibration-batch token actuals, the cost estimate
    updates from the pre-run assumption before the main-swarm confirm.
  - Edge cases: size 0, size 1, and size exactly at each threshold (50, 200)
    classify correctly.
- **Verification:** `pytest` passes; a size-51 request surfaces the confirm
  signal and a size-500 request is rejected before any workflow launches.

### U6. Variance calibration loop (Stage 1)

- **Goal:** Before the full swarm, run a small batch, measure output similarity,
  and tighten constraints / raise temperature until variance clears a floor.
- **Requirements:** R3.
- **Dependencies:** U2 (shared stats), U3, U4.
- **Files:** `skills/swarm-brainstorm/scripts/calibrate.py`,
  `skills/swarm-brainstorm/scripts/tests/test_calibrate.py`; calibration
  loop guidance in `SKILL.md`.
- **Approach:** `calibrate.py` consumes a small batch of ideas (produced by a
  size-N calibration invocation of the swarm workflow) and reports a scalar
  diversity score composed on `stats.py` primitives (mean pairwise distance /
  cluster count) against a configurable floor. SKILL.md defines the loop:
  generate small batch → score → if below floor and tries remain, escalate
  constraints + raise temperature and regenerate; else exit. The try-counter
  decrements on *every* batch launch regardless of outcome, so the loop always
  terminates; calibration spawns decrement the shared per-run counter (U5). On
  exit, write `{constraint_level, temperature, best_score, cleared}` to
  `seeds.json` so a human (and blob-retry) can see where it landed; if the floor
  was never cleared, note that so a downstream null result is read with context.
  Delta-tracking with rollback-to-best and short-circuiting the swarm on a
  predicted blob are deferred to post-U10 hardening (KTD10).
- **Test scenarios:**
  - Below floor: a batch of near-identical ideas scores below the floor and
    returns "tighten".
  - Above floor: a diverse batch scores above the floor and returns "proceed".
  - Shared-primitive consistency: calibration and `filter.py` dedup use the same
    `stats.py` primitive (KTD5) — verified by asserting identical similarity on a
    shared fixture.
  - Termination: the try-counter decrements on every batch (including a
    zero/singleton batch), so the loop cannot run forever.
  - Endpoint metadata: the final `{constraint_level, temperature, best_score,
    cleared}` is written to `seeds.json`.
- **Verification:** `pytest` passes; a low-variance fixture requests tightening
  and a diverse fixture proceeds; the loop terminates within the try cap.

### U7. Blob retry handling (Stage 4 → Stage 1)

- **Goal:** When the filter finds no outliers, retry the swarm with escalated
  constraints and higher temperature, bounded by the per-run counter and a try
  cap; otherwise report that outliers weren't found, with context.
- **Requirements:** R17.
- **Dependencies:** U2, U3, U4, U5.
- **Files:** blob-retry orchestration in `SKILL.md` and
  `skills/swarm-brainstorm/references/orchestration.md`.
- **Approach:** SKILL.md defines a single retry loop, entered when the filter ran
  and found zero outliers. A retry re-generates seeds with escalated constraints
  and higher temperature and re-runs the swarm + filter directly (skipping
  calibration), bounded by the shared per-run counter (U5) and a try cap. On
  exhaustion, emit a coarse **outcome report**: outliers-not-found, plus the
  recorded context that helps a human root-cause it during U10 — calibration's
  cleared/never-cleared flag (KTD10) and the run's yield/health telemetry (KTD11).
  The finer failure-mode machinery a review pass surfaced (a transient-vs-variance
  split keyed on `min_survival_ratio`, a five-value `failure_reason` enum,
  best-not-last reporting) is **deferred to post-U10 hardening** — for the first
  experiment, the human reading the run directory does the root-causing that the
  telemetry supports.
- **Test scenarios:**
  - Covers AE1. Given a filter run that produces zero outliers with the counter
    still allowing spawns, the orchestration re-runs with escalated constraints.
  - Try/counter bound: retries stop when either the try cap or the per-run counter
    is reached; the outcome report is emitted (no infinite loop).
  - Context captured: the outcome report includes calibration's cleared flag and
    the run's yield/health telemetry.
  - (Verified via a scripted dry-run harness that stubs the swarm to return
    blob-only ideas.)
- **Verification:** A stubbed blob run triggers the configured retries then emits
  the outcome report with calibration + yield context attached.

### U8. Synthesis and final artifact (Stage 5)

- **Goal:** Feasibility-filter the outliers, synthesize survivors into actionable
  strategies, and produce the baseline-vs-emergent artifact.
- **Requirements:** R18, R19, R20, R21.
- **Dependencies:** U2 (outliers), U4 (workflow mechanics reused for the
  heavyweight call).
- **Files:** `skills/swarm-brainstorm/references/synthesis.md` (synthesis
  prompt guidance + artifact format), synthesis orchestration in `SKILL.md`.
- **Approach:** The skill passes `outliers.json` (top-N) to a heavyweight agent
  (`model: 'opus'`) prompted as a harsh critic that first discards impossible /
  hallucinated / word-salad outliers (R19), then synthesizes the survivors into
  polished strategies (R20). The final `report.md` places the baseline
  (conventional wisdom, from `baseline.json` with cluster counts) next to the
  synthesized emergent ideas (R21). `synthesis.md` pins the artifact section
  order and the feasibility-filter rubric. When `baseline.json` carries the
  empty/degenerate marker (no consensus formed — the swarm never converged, the
  opposite of the blob), the artifact says so explicitly rather than rendering a
  vacuous baseline-vs-emergent contrast.
- **Test scenarios:**
  - Covers AE3. Given an outlier set containing incoherent word salad, the
    synthesis rubric marks it discarded before synthesis (verified against a
    fixture outlier set + a rubric-conformance check on the produced artifact).
  - Artifact shape: `report.md` always contains both a Baseline section (with
    cluster counts) and an Emergent Ideas section, even when only one outlier
    survives.
  - Empty survivors: when every outlier is discarded as infeasible, the artifact
    says so explicitly rather than emitting an empty Emergent section.
  - Degenerate baseline: given the empty/degenerate baseline marker, the artifact
    reports "no consensus baseline formed" distinct from the blob case.
- **Verification:** Running synthesis on a fixture `outliers.json` +
  `baseline.json` produces a well-formed `report.md` with both sections and no
  surviving word-salad entries.

### U9. Evaluation layer (creativity-eval integration)

- **Goal:** Offline scoring of a run — semantic entropy for swarm diversity and
  the multi-agent judge for outlier quality — against the MacGyver dataset.
- **Requirements:** R22, R23, R24, R25, R26.
- **Dependencies:** U2 (produces the ideas/outliers it scores). Independent of the
  hot path.
- **Files:** `skills/swarm-brainstorm/eval/run_eval.py`,
  `skills/swarm-brainstorm/eval/judge.py`,
  `skills/swarm-brainstorm/eval/datasets.py`,
  `skills/swarm-brainstorm/eval/requirements.txt`,
  `skills/swarm-brainstorm/eval/tests/test_run_eval.py`.
- **Approach:** **Begin by cloning and inspecting the `creativity-eval` kit** to
  record its actual judge return schema and `data.py` loader signature before
  coding `judge.py`/`datasets.py` — its extension points are assumed, not verified,
  so build against the real interfaces. `datasets.py` loads MacGyver problems from
  the kit. `run_eval.py` computes Semantic Entropy over swarm ideas (entailment
  clustering per the kit) and invokes `judge.py` (the kit's multi-agent judge)
  over the synthesized outliers, writing `eval.json` with per-metric scores, the
  swarm-vs-baseline comparison, and health telemetry. Two measurement-validity
  invariants are load-bearing (KTD11): (1) **`run_eval.py` draws the single-prompt
  baseline as K independent samples where K = the swarm's *returned* count** (or
  normalizes entropy for sample size) — a 1-vs-N comparison would let the swarm win
  on entropy by construction; (2) **health telemetry** (scheduled/returned,
  schema-rejection count, retry/latency) is written to `eval.json` for *every*
  outcome so a weak result with degraded telemetry reads as inconclusive, not a
  premise null. All kit dependencies (ChromaDB, entailment model) live only in
  `eval/` and are never imported by `scripts/filter.py` (R26).
- **Patterns to follow:** `creativity-eval` (github.com/tanminsen/creativity-eval)
  — swap dataset loaders (`src/data.py`) and criterion rubrics
  (`src/LLMevalframeworks.py`) per its (to-be-verified) extension points.
- **Test scenarios:**
  - Semantic entropy monotonicity: a hand-built diverse idea set scores higher
    entropy than a near-duplicate set (R23).
  - Entropy noise control: a deliberately-incoherent (word-salad / random-topic)
    set does NOT score high entropy — i.e., the metric distinguishes scattered
    noise from genuine diversity; if it cannot, the quantitative verdict falls back
    to the judge's realism scores (KTD11).
  - Baseline sample matching: the single-prompt baseline is drawn with K = swarm
    returned count (or entropy is normalized); a test fails if counts differ with
    no normalization step (KTD11).
  - Judge wiring: `judge.py` returns feasibility/effectiveness/realism scores in
    the expected schema for a fixture outlier (mock the LLM/entailment calls) (R24).
  - Dataset load: `datasets.py` yields at least one well-formed MacGyver problem
    (R25).
  - Isolation: an import-graph test asserts `scripts/filter.py` does not import
    anything under `eval/` (R26).
  - Health telemetry present: `eval.json` carries scheduled/returned and
    rejection/retry signals on every outcome, including successful runs.
- **Verification:** `pytest eval/tests/` passes with LLM/entailment calls mocked;
  a real MacGyver problem loads and scores end to end when run manually, with a
  sample-count-matched baseline.

### U10. End-to-end validation run

- **Goal:** Wire all stages and run the full pipeline on a MacGyver problem,
  producing the baseline-vs-swarm artifact and the eval scores that judge whether
  the bet holds.
- **Requirements:** success criteria; realizes F1.
- **Dependencies:** U1–U9.
- **Files:** `skills/swarm-brainstorm/references/orchestration.md`
  (end-to-end runbook section); no new code beyond glue already in SKILL.md.
- **Approach:** Execute conservative-size runs against MacGyver problems. The
  real-data filter checkpoint is the true validation the U2 synthetic tests cannot
  provide, and it must not certify an over-fit filter (KTD11): **tune
  `eps`/threshold/rarity parameters on a first real run, freeze them, then judge
  the filter's baseline/outlier separability pass/fail on a *separate held-out
  run*** (a different MacGyver problem or reseed). Record separability metrics on
  the held-out run only. If the frozen filter cannot separate held-out output, the
  experiment is dead and downstream results are noise, so this gates everything
  after it. Then run the eval layer and record whether the swarm's Semantic
  Entropy exceeds the sample-count-matched single-prompt baseline and whether
  synthesized outliers hold up on the judge. **Gate the verdict on health
  telemetry** (KTD11): a weak result with degraded yield/rejection/retry signals
  is recorded as *inconclusive*, not a premise null. Capture cost/quota actuals
  (including U4 yield) to inform whether to raise the default size. Note that a
  single problem cannot separate premise signal from problem-specific luck —
  treat the first verdict as provisional pending replication across problems.
- **Test scenarios:** Test expectation: none — this is a manual validation
  milestone, not automated coverage. Its output is the experiment's first result.
- **Verification:** Filter parameters are tuned on one run and the separability
  pass/fail is recorded on a *held-out* run; each `runs/<id>/` contains
  `report.md` and `eval.json` with health telemetry; the baseline is
  sample-count-matched; the verdict is marked inconclusive when telemetry is
  degraded and provisional pending replication.

---

## Acceptance Examples

Carried from origin; each is enforced by the noted unit's test scenarios.

- AE1. Zero outliers → retry with escalated constraints + higher temperature
  (skipping calibration) while the per-run counter and try cap allow, then emit
  the outcome report with calibration + yield context attached. (U7)
- AE2. Requested size above the conservative default → require explicit
  confirmation before spawning; on decline, offer proceed-at-default or abort
  (never silent). (U5)
- AE3. Incoherent-gibberish outlier → gated out by the filter's wordfreq/OOV check
  (U2) and, if it reaches synthesis, discarded before synthesis. (U2, U8)
- AE4. More outliers than the payload allows → only the top-N most isolated pass
  forward. (U2)
- AE5. Single-prompt baseline for the entropy comparison is drawn with the same
  sample count as the swarm's returned ideas (or entropy normalized) → the
  head-to-head measures per-sample diversity, not sample count. (U9)
- AE6. A weak result accompanied by degraded yield/health telemetry → recorded as
  inconclusive, not a premise null. (U9, U10)

---

## Scope Boundaries

**Deferred for later** (from origin)

- Neural-embedding clustering — fallback only, behind a flag, until the lexical
  approach proves insufficient.
- Large / full-scale (toward 1000-agent) runs — until per-run cost is understood.
- Blind *human* ranking against a single strong prompt — the automated
  semantic-entropy + judge comparison covers the machine-scored head-to-head.

**Outside this product's identity** (from origin)

- A standalone Python CLI or general-purpose async orchestration framework — the
  system rides the Claude Code Workflow runtime.
- Productionizing / hardening before the core premise is validated.

**Deferred to follow-up work** (plan-local)

- A persona-library expansion or auto-tuning of the constraint bank beyond the
  seed set needed for the first validation runs.
- Caching or resumption of prior runs' filter output across invocations.

**Deferred to post-U10 hardening** (plan-local — build only after the premise validates)

- Three-way `cal`/`swarm`/`retry` budget sub-cap partition and a
  `min_viable_swarm` floor (the minimal single per-run counter suffices first).
- Persisted cross-run cumulative lifetime counter against the 1000-agent session
  cap (a plain SKILL.md near-cap reminder suffices first).
- Transient-vs-variance failure split (keyed on `min_survival_ratio`) and the
  five-value `failure_reason` taxonomy (a coarse outcome report + yield telemetry
  suffices first).
- Calibration↔blob-retry shared-signal handoff, delta-tracking with
  rollback-to-best, and short-circuiting the swarm on a predicted blob.

These are each individually defensible but collectively over-build an unvalidated
experiment; sequencing them after U10 keeps first-build effort on the measurement
that decides whether the premise holds.

---

## Risks & Dependencies

- **The premise is unvalidated** — the entire build rests on the untested bet that
  outlier extraction yields genius. This is accepted, and U10 is the first real
  read on it.
- **Filter quality gates the experiment** — a weak Stage 4 makes both the baseline
  and the outliers unreliable, so the success metric becomes unmeasurable.
  Mitigation: U2 is built and tested first for *algorithmic correctness* on
  synthetic fixtures; the *real-data* separability checkpoint in U10 is the true
  gate, because synthetic fixtures assume the separability the experiment tests.
- **Short-text clustering fragility** — over a tiny corpus of 1–2 sentence ideas,
  naive DBSCAN/TF-IDF collapses to all-noise or one-cluster and rarity scoring
  floats typos over genuine novelty. Mitigation: KTD3's re-scaled stack
  (char-n-gram TF-IDF, agglomerative/HDBSCAN, isolation-based outliers with a
  wordfreq gate) plus the neural fallback flag.
- **Measurement validity is the real risk, not plumbing** — an unfair baseline
  (1-vs-N), an over-fit filter checkpoint, or a plumbing-degraded run misread as a
  premise null would all make the experiment answer nothing. Mitigation: KTD11 —
  sample-count-matched baseline, tune-then-held-out filter gate, health-telemetry-
  gated verdicts, and an incoherence control for the entropy metric.
- **Tool-result size ceiling** — the swarm's ideas return in-band as the
  `Workflow(...)` tool result, whose size limit scales with the `size` parameter.
  Mitigation: minimal id-based payload (KTD1/KTD8) and an explicit size-ceiling
  check in U4's smoke test.
- **Lifetime agent budget** — the 1000-agent cap is a session-lifetime resource,
  not per-run. For the first experiment this is handled by a plain SKILL.md
  near-cap reminder; the persisted cross-run counter is deferred to post-U10
  hardening. Open: whether repeated `Workflow(...)` calls share the pool or reset
  per invocation (confirm in U4 smoke).
- **Prose-driven budget arithmetic** — an LLM following SKILL.md prose cannot be
  trusted with exact spend accounting. Mitigation: KTD9 — the counter is scripted
  in `estimate.py` and the skill calls it.
- **Over-building an unvalidated experiment** — the heavier control/cost machinery
  is deferred to post-U10 hardening so first-build effort stays on the measurement
  and the premise gate (see Scope Boundaries).
- **creativity-eval integration cost** — research code with ChromaDB + entailment
  model dependencies; isolated in `eval/` and only exercised offline. Its actual
  interfaces are assumed; U9 clones and inspects the kit before coding against it.
- **Semantic entropy adaptation** — designed for one model's generation steps;
  applying it to independent swarm one-liners is a reasonable adaptation, not its
  exact designed use. Mitigation: the incoherence-control test (KTD11, U9).
- **Model IDs / embeddings assumption** — Haiku 4.5, Opus 4.8 / Sonnet 5, and
  "Anthropic has no first-party embeddings API" are taken as current facts, not
  re-verified via web research this pass.

---

## Open Questions

Deferred to implementation (none blocking):

- Exact per-agent token assumptions behind the cost estimate — seed from the
  calibration batch's measured actuals mid-run (U5), then revisit the default size
  after U10.
- Precise agglomerative cut threshold / HDBSCAN `min_cluster_size`, near-dup
  threshold, and rarity/OOV gate cutoffs — tune on a first real run and freeze
  against the U10 held-out checkpoint.
- Whether to vendor a MacGyver subset or fetch pinned from the kit — decide during
  U9 after inspecting the kit's dataset layout/licensing.
- Whether repeated `Workflow(...)` calls share one 1000-agent lifetime pool or
  reset per invocation — confirm in U4's smoke test; only matters once the
  deferred cross-run counter is built.
- How many independent U10 runs (problems × reseeds) are required before a premise
  verdict is recorded — n=1 cannot separate signal from problem-specific luck.

---

## Sources / Research

- `docs/brainstorms/2026-07-01-swarm-brainstorm-skill-requirements.md` — origin
  requirements doc (Court Jester Protocol).
- `initial-spec.md` — the original specification.
- `creativity-eval` (github.com/tanminsen/creativity-eval) — Semantic Entropy
  (divergent), multi-agent judge (convergent), MacGyver/HypoGen/BookMIA datasets;
  extension points at `src/data.py` and `src/LLMevalframeworks.py`.
- Claude Code dynamic Workflow tool — fan-out primitives (`agent`, `parallel`,
  `pipeline`, `schema`, per-agent `model`/`effort`), concurrency cap
  min(16, cores−2), 1000-agent lifetime cap, JS-only/no-filesystem constraint.
- Short-text clustering / novelty scaling (informs KTD3, U2): DBSCAN distance
  concentration over sparse high-dim vectors and the all-noise/one-cluster
  collapse; agglomerative + HDBSCAN as tiny-corpus successors; MinHash/LSH as
  scale-only over-engineering; rarity ≠ novelty (floats typos), so isolation-in-
  similarity + a general-frequency gate; char-n-gram TF-IDF competitive with
  neural embeddings on short text. Key sources: Stanford IR (HAC),
  scikit-learn HDBSCAN (≥1.3) and silhouette caveats, arXiv 1909.05099
  (textual novelty methods), arXiv 2105.04708 (interpretable novelty),
  ACL 2020.aespen-1.6 (char-n-gram vs embeddings on short text).
