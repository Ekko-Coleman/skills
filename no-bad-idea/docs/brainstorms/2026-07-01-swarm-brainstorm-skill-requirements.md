---
date: 2026-07-01
topic: swarm-brainstorm-skill
---

# Swarm Brainstorming Skill — The Court Jester Protocol

## Summary

A Claude Code skill that brute-forces ideation by fanning out a large swarm of
cheap, radically-personified agents, filtering their raw output down to
statistical outliers, and synthesizing those outliers into non-obvious
strategies — then presenting them against the conventional-wisdom baseline the
swarm also produced. The bet: forcing agents out of their default aligned
consensus and mining the sparse edges surfaces ideas a single well-aimed prompt
would never reach.

## Problem Frame

LLMs, shaped by alignment training, cluster hard around safe, high-probability
answers. Ask one model to brainstorm and you get the confident middle of the
distribution — useful, but rarely surprising. The premise here is that the
interesting ideas live in the tails: the "idiot in the boardroom" perspective
unburdened by institutional bias. With inference cheap enough to generate
hundreds of throwaway ideas per run, the tails become harvestable — *if* you can
force enough variance to populate them and cheaply separate signal (isolated,
novel) from noise (dense consensus, incoherent gibberish).

This is an **experiment, not a validated product**. Whether outlier-extraction
actually yields genius is unknown and untested. The whole system is a rig to
find out.

## Key Decisions

- **Full spec now, over a minimal bet-test.** The complete 5-stage architecture
  gets built despite the premise being unvalidated. This is a deliberate,
  accepted risk: the industrial pieces (variance-calibration loop, dual
  discriminators) only pay off if the core bet holds.
- **Claude Code skill, driven by dynamic Workflows.** The swarm fan-out rides
  Claude Code's dynamic Workflow machinery rather than raw `asyncio`. As a
  consequence, several of the spec's Stage 2 concerns (async pool management,
  `retry-after` header parsing, queue handling, exponential backoff) are
  **subsumed by the Workflow runtime** and are not ours to build — our job is to
  set sensible caps on top of it.
- **Embedding-free outlier detection first.** Stage 4 uses classical statistical
  NLP (TF-IDF cosine clustering, MinHash/Jaccard near-duplicate collapse,
  rarity/surprisal scoring, optionally an LDA topic model) rather than neural
  embeddings. Neural embeddings are an explicit fallback, reached for only if the
  lexical approach can't separate signal from noise. Honest tradeoff: lexical
  methods catch *surface* (vocabulary) novelty well but can miss *semantic*
  novelty, and may fail to collapse differently-worded duplicates — which is
  exactly what the embeddings fallback exists to fix.
- **Conservative swarm defaults until cost is understood.** The system starts
  with a small default swarm size and an explicit, user-overridable ceiling, and
  confirms before scaling up — so quota burn is a choice, not a surprise.
- **Success is judged by baseline-vs-swarm contrast.** The final artifact places
  the conventional-wisdom baseline next to the synthesized outliers so the user
  can judge whether the swarm beat what one good prompt would have said.
- **Current-generation models.** The swarm uses Haiku 4.5; synthesis uses
  Opus 4.8 or Sonnet 5. The spec's named 3.5-series models are retired.
- **A dedicated offline evaluation layer, on the opposite methodological side
  from the filter.** The `creativity-eval` kit
  (github.com/tanminsen/creativity-eval) provides the success metric:
  *Semantic Entropy* (entailment-clustered diversity) to measure whether the
  swarm populated the tails, and a *multi-agent judge* (Problem/Solution/
  Criterion agents scoring feasibility/effectiveness/realism) to score the
  synthesized outliers. Crucially, this layer is **semantic and offline** —
  it deliberately uses the embeddings/entailment machinery the production
  filter avoids, because the eval runs only when validating a run, not in the
  hot path. Cheap-lexical filter online; expensive-semantic judge offline.
- **Borrow the eval kit's datasets as the first test bed.** Rather than
  hand-sourcing a first problem, runs are validated against a `creativity-eval`
  dataset (MacGyver problem-solving is the leading candidate; HypoGen and
  BookMIA are alternatives), which resolves the open test-problem question and
  gives a comparable baseline.

## Architecture

```mermaid
flowchart TB
  U[Problem statement] --> S1[Stage 1: Seed Generator<br/>personas + negative constraints<br/>+ variance calibration]
  S1 --> S3[Stage 3: Swarm<br/>dynamic Workflow fan-out<br/>N cheap one-line ideas]
  S3 --> S4[Stage 4: Outlier Filter<br/>Python, embedding-free<br/>dedup + baseline + outliers]
  S4 -->|no outliers: blob| S1
  S4 --> S5[Stage 5: Synthesizer<br/>feasibility filter + synthesis]
  S5 --> OUT[Final artifact:<br/>baseline vs emergent ideas]
  GR[Cost guardrails<br/>default size, ceiling, confirm-to-scale] -.governs.- S3
  S3 -.offline.-> EV[Eval layer: creativity-eval<br/>semantic entropy + multi-agent judge]
  S5 -.offline.-> EV
```

Stage 2 in the original spec (the Orchestrator) is not a discrete component here:
the dynamic Workflow runtime plays that role, with our cost guardrails layered on
top.

## Actors

- A1. **User** — supplies the problem statement, sets or overrides caps, and
  judges the output against the baseline.
- A2. **Seed Generator** (Stage 1 agent) — invents personas and constraints, and
  runs the variance-calibration batch.
- A3. **Swarm agents** (Stage 3) — cheap, micro-context, one-line idea generators
  spawned via dynamic Workflow.
- A4. **Outlier Filter** (Stage 4 Python step) — statistical dedup, baseline
  extraction, and outlier isolation.
- A5. **Synthesizer** (Stage 5 heavyweight agent) — feasibility filtering and
  synthesis of survivors.
- The **dynamic Workflow runtime** orchestrates fan-out, concurrency, and
  retries — it is infrastructure, not an actor we build.

## Key Flows

- F1. Full run
  - **Trigger:** User submits a problem statement.
  - **Actors:** A1, A2, A3, A4, A5
  - **Steps:** Seed Generator produces personas + constraints and runs variance
    calibration → swarm fans out and returns one-line ideas → Python filter
    collapses duplicates, records the baseline, and extracts top-N outliers →
    Synthesizer feasibility-filters and synthesizes → artifact contrasts baseline
    vs emergent ideas.
  - **Outcome:** A curated artifact the user can gut-check against the baseline.

- F2. Blob retry
  - **Trigger:** Stage 4 finds zero outliers (one giant consensus cluster).
  - **Actors:** A2, A3, A4
  - **Steps:** Filter signals the Seed Generator → constraints doubled and
    temperature raised → swarm re-runs. Bounded by a retry cap.
  - **Outcome:** Either populated tails, or a clean report that the swarm could
    not be forced off consensus.

- F3. Cost guardrail
  - **Trigger:** Requested/projected swarm size exceeds the conservative default.
  - **Actors:** A1
  - **Steps:** System reports projected agent count and cost/quota estimate →
    requires explicit confirmation before spawning beyond the default.
  - **Outcome:** No run scales up without the user opting in.

## Requirements

**Seed generation (Stage 1)**

- R1. Generate a configurable number of distinct, radical personas per run
  (e.g., 19th-century industrialist, alien supply-chain analyst, five-year-old
  with cardboard), each expressed as a short perspective the swarm agent adopts.
- R2. Apply negative and forced constraints to sub-prompts — banned
  buzzwords/industry jargon, word limits, and forced material/budget/format
  constraints — to push agents off their default answers.
- R3. Run a variance-calibration batch before the full swarm: generate a small
  sample, measure output similarity using the same statistical engine as Stage 4,
  and tighten constraints / raise temperature if outputs are too similar.

**Swarm generation (Stage 3)**

- R4. Each swarm agent receives only its persona, its constraints, and a targeted
  slice of the problem — never the full backstory — to minimize cost and prevent
  over-analysis toward consensus.
- R5. Each agent outputs exactly one or two sentences (strict output
  enforcement), keeping downstream statistical processing clean.
- R6. The swarm runs as a dynamic Workflow fan-out; collected ideas retain
  lightweight provenance (which persona/constraint produced each) for later
  inspection.
- R7. Swarm agents use Haiku 4.5 (speed, cost, concurrency).

**Orchestration & cost guardrails (Stage 2)**

- R8. Default to a small, conservative swarm size with an explicit,
  user-overridable ceiling; do not spawn a large swarm until cost/quota burn is
  understood.
- R9. Before a run, report the projected agent count and a cost/quota estimate;
  after a run, report actuals.
- R10. Require explicit user confirmation before spawning beyond the conservative
  default.
- R11. Enforce a hard ceiling on total agents per run and abort cleanly if it
  would be exceeded, accounting for the Workflow runtime's ~16-concurrent and
  1000-lifetime caps (calibration batches and blob retries count against the
  ceiling).
- R12. Rely on the dynamic Workflow runtime for concurrency, rate-limit handling,
  and retries rather than reimplementing async pool management.

**Outlier filtering (Stage 4)**

- R13. Filter is embedding-free by default: cluster and rank ideas using
  statistical NLP — TF-IDF cosine similarity, MinHash/Jaccard near-duplicate
  collapse, and rarity/surprisal scoring (optionally an LDA topic model).
- R14. Identify dense consensus clusters, record their counts as the baseline
  heuristic, and discard the duplicate text to save context.
- R15. Extract the sparse, isolated ideas (low similarity to consensus) as
  outliers, capped at a top-N most-distant set (target 20–50) to protect the
  Stage 5 payload.
- R16. Provide neural embeddings as an explicit fallback path, used only when the
  lexical methods cannot separate signal from noise.
- R17. When no outliers are found, signal Stage 1 to retry with doubled
  constraints and higher temperature (bounded retry count).

**Synthesis & output (Stage 5)**

- R18. Pass the top-N outliers to a heavyweight model (Opus 4.8 or Sonnet 5) for
  evaluation.
- R19. Feasibility-filter as a harsh critic: discard outliers that are physically
  impossible, pure hallucination, or incoherent word salad before synthesis.
- R20. Synthesize surviving weird concepts into polished, actionable strategies.
- R21. Produce a final artifact that contrasts the baseline (what conventional
  wisdom / the dense clusters said) against the synthesized emergent ideas.

**Evaluation & validation (offline)**

- R22. Provide an offline evaluation layer built on the `creativity-eval` kit,
  run to validate a swarm run rather than in the generation hot path.
- R23. Score swarm diversity using Semantic Entropy (entailment-clustered), to
  measure whether the swarm genuinely populated the tails versus paraphrasing
  consensus.
- R24. Score the synthesized outliers with the kit's multi-agent judge for
  feasibility, effectiveness, and realism.
- R25. Run against a `creativity-eval` dataset (MacGyver as the leading test
  bed) so the swarm's output has a comparable baseline to be judged against.
- R26. Keep the eval layer's semantic/embeddings machinery isolated from the
  production filter — the two layers make opposite methodological choices by
  design and must not be coupled.

## Acceptance Examples

- AE1. **Covers R17.** Given a run whose swarm produced one giant consensus
  cluster and zero outliers, when Stage 4 completes, then the system retries with
  doubled constraints and higher temperature, up to the retry cap, and reports if
  it still cannot force variance.
- AE2. **Covers R8, R10.** Given a requested swarm size above the conservative
  default, when the run is initiated, then the system reports the projected
  count/cost and does not spawn beyond the default without explicit confirmation.
- AE3. **Covers R19.** Given an outlier that is isolated only because it is
  incoherent gibberish, when the Synthesizer evaluates it, then it is discarded
  before synthesis rather than treated as signal.
- AE4. **Covers R15.** Given more outliers than the Stage 5 payload allows, when
  handing off to synthesis, then only the top-N most statistically distant
  outliers are passed forward.

## Success Criteria

- **Primary (qualitative):** the synthesized emergent ideas clearly exceed the
  baseline — at least one genuinely non-obvious, usable idea the conventional
  consensus would not have produced.
- **Primary (quantitative):** on a `creativity-eval` dataset, the swarm scores
  meaningfully higher Semantic Entropy than a single-model baseline (it
  populated the tails), and its synthesized outliers hold up on the multi-agent
  judge's feasibility/effectiveness ratings (the tails were useful, not just
  weird).
- **Gating:** the production filter demonstrably separates dense consensus from
  isolated outliers. If it cannot, the baseline-vs-swarm contrast is
  unmeasurable, so validating the filter is part of validating the experiment.

## Scope Boundaries

**Deferred for later**

- Neural-embedding clustering — fallback only, until the lexical approach proves
  insufficient.
- Large / full-scale (toward 1000-agent) runs — until per-run cost is understood.
- Blind *human* ranking against a single strong prompt — the automated
  semantic-entropy + judge comparison covers the machine-scored head-to-head.

**Outside this product's identity**

- A standalone Python CLI or general-purpose async orchestration framework — the
  system rides the Claude Code Workflow runtime, not a bespoke orchestrator.
- Productionizing / hardening before the core premise is validated.

## Dependencies / Assumptions

- **The premise is unvalidated.** The entire build rests on the untested bet that
  outlier-extraction yields genius. This is the headline risk.
- **Stage 4's lexical quality gates the experiment.** It defines both the
  baseline and the outliers; a weak filter makes the success metric
  unmeasurable.
- The dynamic Workflow runtime provides concurrency, rate-limit handling, and
  retries, so raw `asyncio` orchestration is not needed.
- A local Python environment is available for the Stage 4 step (statistical NLP
  via standard libraries such as scikit-learn); no embeddings key is required
  unless the fallback is engaged.
- Anthropic has no first-party embeddings API — the neural fallback would depend
  on an external provider (e.g., Voyage, OpenAI) or a local model.
- The eval layer depends on the `creativity-eval` kit, which is research code
  with real integration cost (swapping data loaders and criterion rubrics) and
  its own dependencies (ChromaDB, DeBERTa/GPT-4o for entailment). This is an
  accepted offline cost, isolated from the production path.
- Semantic Entropy was designed to measure one model's generation steps;
  applying it to a swarm of independent one-liners is a reasonable adaptation,
  not its exact designed use.

## Outstanding Questions

**Deferred to planning**

- The exact conservative default swarm size and the hard ceiling.
- Which combination of lexical methods to start with (TF-IDF + DBSCAN vs
  MinHash-first vs rarity-scoring), and their thresholds.
- The hand-off mechanism between Workflow output and the Python filter step.
- Which `creativity-eval` dataset to lead with (MacGyver vs HypoGen vs BookMIA)
  and how much of the kit to adapt versus vendor.

## Sources / Research

- `initial-spec.md` — the original Court Jester Protocol specification.
- `creativity-eval` (github.com/tanminsen/creativity-eval) — evaluation kit
  providing Semantic Entropy (divergent) and a multi-agent judge (convergent),
  with MacGyver / HypoGen / BookMIA benchmark datasets.
