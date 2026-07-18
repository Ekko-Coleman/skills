# Stage 5: feasibility filter + synthesis, and the final artifact

This is the method reference for Stage 5 (U8): what the heavyweight synthesis
call reads, the rubric it applies before it's allowed to synthesize anything,
and the pinned shape of `report.md`. It complements `filtering.md` (which owns
Stage 4's *statistical* outlier extraction) — this stage is a *qualitative*
gate applied downstream of that, plus the write-up.

## What it reads and writes

- **Reads** `outliers.json` (Stage 4's top-N, see `filtering.md` for its
  exact shape: `{status, outliers: [{text, persona_id, constraint_id,
  isolation, surprisal, rank_score}], count, top_n, candidates_considered,
  gated_out}`) and `baseline.json` (`{status, clusters: [{cluster_id, count,
  member_count, representative_text, example_texts}], cluster_count,
  total_ideas, survivors, duplicates_collapsed}`), plus the run's original
  problem statement.
- **Writes** `report.md` — always, regardless of how many outliers survive
  or whether a baseline formed at all (see Terminal conditions below).

Stage 5 never re-touches `ideas.json`. It only ever sees what already
survived Stage 4's statistical filter — the qualitative gate below is a
second, different kind of filter over a much smaller set (top-N, typically
≤30), not a re-run of Stage 4's method.

## Why a second filter is needed (R19)

Stage 4's filter (lexical gate + isolation ranking) is *statistical*: it
suppresses typos, keyboard-mash, and low-word-count noise, and ranks the
survivors by how different they are from the rest of the corpus. Isolation
is not the same thing as being a good idea — an outlier can be
lexically well-formed and still be nonsense, invented, or physically
absurd. Stage 4 has no way to catch that; it doesn't reason about content,
only about text statistics. Stage 5's feasibility filter is the first point
in the pipeline where anything actually reads and judges what an idea
*means* before it's allowed into the final artifact.

## The feasibility-filter rubric

Applied to each surviving outlier, in this order, **before** any synthesis
work happens on it. An outlier is discarded the moment it matches any one
category — do not synthesize a strategy from a discarded outlier, and do
not "fix" it into something plausible; a rewritten idea is not the swarm's
idea anymore.

1. **Physically/logically impossible.** The idea requires something that
   contradicts physics, resource conservation, or basic logic, and no
   plausible near-future engineering closes that gap. Test: *if an
   unlimited budget and a 10-year runway were available, could a
   real-world version of this exist?* If the answer is no because the
   premise itself is contradictory (e.g. a device that produces more
   energy than it consumes with no input source), discard. A merely
   *expensive* or *currently unbuilt* idea is not impossible — do not
   discard on cost or maturity alone.
2. **Hallucinated.** The idea asserts a specific fact, entity, law,
   dataset, or technology as if it already exists, and that assertion is
   not something the problem statement gave it license to invent (e.g.
   citing a named act, standard, or product that doesn't exist in the
   problem's domain, or treating a specific unverifiable statistic as
   given). Test: *does the idea's persuasiveness depend on the reader
   believing a specific fact that isn't real and wasn't part of the
   problem?* If yes, discard. Note that the personas in this pipeline are
   deliberately fictional (R1) and their *framing* is not hallucination —
   only invented facts asserted as true within the idea's content count.
3. **Word-salad / incoherent.** The text has no extractable subject +
   action + object — it cannot be restated in one sentence as "this
   proposes doing X to achieve Y." This is a backstop for anything that
   slipped past Stage 4's OOV/length gate (`filtering.md`) despite passing
   it technically (e.g. grammatically-valid but semantically empty
   corporate-speak, or a sentence whose clauses don't connect to a single
   proposal). Test: try to write the one-sentence restatement described
   above. If you cannot, discard.

**What is *not* grounds for discard** (say this out loud before applying
the rubric, because "harsh critic" framing invites over-pruning that
defeats the whole experiment): being weird, uncomfortable, politically
awkward, contrarian, low-taste, or infeasible *in the mundane
resource-constrained sense* (too expensive, too slow, requires
organizational will that doesn't exist today). Tail signal that is merely
*hard*, not impossible/hallucinated/incoherent, is exactly what this
pipeline exists to surface — discarding it on taste grounds is a silent
failure mode indistinguishable, from the outside, from "the filter worked."
If in doubt between "audacious but real" and "impossible," keep it and let
the synthesis strategy name the risk explicitly instead of discarding it.

Record every discard with which of the three categories applied and a
one-line reason — this is what makes AE3 ("word salad marked discarded
before synthesis") checkable after the fact instead of a claim to trust.

## The synthesis pass (R20)

Everything that survives the rubric gets synthesized into a strategy — not
just cleaned up or re-worded, but developed into something a reader could
act on:

- **Name the strategy** (a short title, not the raw outlier text verbatim).
- **State the move** in 2-4 sentences: what it concretely proposes, in
  plain language, developed further than the swarm agent's one-or-two
  sentence output.
- **State why it's viable** — the synthesis agent's own justification for
  why this survived the feasibility filter, e.g. what makes the physically-
  ambitious part of it tractable, or what existing analog it resembles.
- **Preserve provenance** — carry the original outlier text and its
  `persona_id`/`constraint_id` forward unchanged, so a reader can trace the
  polished strategy back to the raw swarm output that seeded it (same
  provenance discipline as `ideas.json` → `outliers.json`).

Synthesis is additive, not corrective: it is not the place to quietly patch
over a borderline-impossible idea into a safe one. If an idea only becomes
viable after being substantially changed, that is a sign it should have
been discarded at the rubric step instead.

## Where this runs

The skill (running as the main loop, with filesystem access) reads
`outliers.json` and `baseline.json` itself, then delegates the judgment
above to a single heavyweight agent call that **omits `model` entirely**,
prompted as the harsh critic described above, rather than reasoning about
feasibility in its own pass. Synthesis is a coordinator role, in the same
category as validators, aggregators, judges, and council (see
`orchestration.md`'s "Model/effort per role" section) — unlike swarm
agents, which pin a tier's assigned model, a coordinator role inherits
whatever model the surrounding companion/orchestrator session is already
running on. This is a deliberate revision away from this stage's original
design, which pinned `model: 'opus'`: the point of the coordinator-role
policy is that a judgment call like this one should reflect whatever
quality the active session is already paying for, not a separately-priced
fixed tier. This is a single delegated call, not a `Workflow(...)` fan-out
— Stage 5 has exactly one thing to evaluate (the top-N outlier set as a
whole), not one-agent-per-seed, and it needs to write `report.md` to disk
afterward, which the sandboxed parallel Workflow mechanism cannot do (see
`orchestration.md`'s "No filesystem, no Python, inside the script" note —
that constraint is specific to the `Workflow(...)` sandbox, not to this
delegated call, and is unchanged by the model revision above). This shape
does not reuse `swarm.workflow.js` itself, whose schema is shaped for
one-or-two-sentence idea generation, not critique.

The agent call's structured output is: a per-outlier verdict (`keep` or
`discard` + category + reason) and, for each kept outlier, the synthesized
strategy fields above. The skill then assembles `report.md` from that
output plus `baseline.json` — the skill does the file writing; the agent
call only returns the judged/synthesized content.

## Terminal conditions and how the artifact handles each

Four conditions, matching `filtering.md`'s table but evaluated one stage
later — do not conflate the baseline side (rows) with the emergent side
(columns); they vary independently:

| Baseline (`baseline.json`) | Emergent (post-rubric) | Artifact behavior |
|---|---|---|
| `ok`, ≥1 cluster | ≥1 strategy survives | Normal case: both sections render fully. |
| `ok`, ≥1 cluster | 0 survive (all discarded) | Baseline section renders normally; Emergent Ideas section explicitly states every outlier was discarded, with the discard table (see below) — never an empty section with no explanation. |
| `no_consensus` (degenerate) | ≥1 strategy survives | Baseline section explicitly states "no consensus baseline formed" (the swarm never converged) — do not render a placeholder cluster list or reuse blob wording; Emergent Ideas section renders normally. |
| `no_consensus` (degenerate) | 0 survive | Both sections state their respective explicit non-outcome. The report as a whole is still a complete, truthful artifact, not a stub. |

Stage 5 never receives the Stage-4 blob case (`outliers.json` status
`no_outliers`) directly — that is U7's Blob Retry's job, upstream of here.
By the time Stage 5 runs, `outliers.json` always has at least one candidate
to evaluate. The "0 survive" rows above are a *post-rubric* empty set
(everything discarded here), which is a different condition from the
Stage-4 blob (nothing isolated in the first place) and must not be worded
the same way in the artifact.

## `report.md` skeleton

Section order is pinned — Baseline, Emergent Ideas, Council Decision,
Discarded Outliers, Run Context — do not reorder, and do not omit a section
even when its content is a single explanatory sentence:

```markdown
# Swarm Brainstorm Report — <problem statement>

Run: `<run-id>`  |  Swarm: <returned>/<scheduled> ideas returned  |  Calibration cleared: <true|false>

## Baseline (Conventional Wisdom)

<If baseline.status == "ok": >
The swarm converged on <cluster_count> consensus cluster(s):

1. **<representative_text>** — <count> ideas
2. **<representative_text>** — <count> ideas
...

<If baseline.status == "no_consensus": >
No consensus baseline formed. The swarm's ideas never converged into a
cluster that cleared the consensus floor — this run has no "conventional
wisdom" side to contrast against. (This is the opposite of a blob: too
little consensus, not too much.)

## Emergent Ideas (Synthesized)

<If ≥1 strategy survived: >
<N> of <outliers considered> outliers survived the feasibility filter and were synthesized:

### 1. <Strategy title>
- **Move:** <2-4 sentence synthesized strategy>
- **Why it's viable:** <justification>
- **Origin:** "<raw outlier text>" (persona: `<persona_id>`, constraint: `<constraint_id>`)

### 2. <Strategy title>
...

<If 0 strategies survived: >
No emergent ideas survived the feasibility filter. All <N> outliers
considered were discarded — see Discarded Outliers below for why. This is
a valid, truthful outcome for an experiment testing an unvalidated premise,
not a pipeline failure.

## Council Decision

<If council ran: >
Three councilors ranked the candidate set (baseline clusters, outliers, and
any synthesized strategies) on novelty and feasibility across two rounds.
Top 3 by Borda score:

1. **<title>** (`<id>`, Borda <n>)
   - <councilor>: <justification>
   - <councilor>: <justification>
2. **<title>** (`<id>`, Borda <n>)
   ...
3. **<title>** (`<id>`, Borda <n>)
   ...

<If council was skipped: >
Council skipped: <reason>.

`<reason>` is exactly one of: a ledger denial (the run's shared agent
counter didn't have 6 agents of headroom left for council's two-round,
three-councilor deliberation) or blob-retry exhaustion (Blob Retry never
produced a non-empty `outliers.json`, so there is no outlier candidate set
for council to rank). See `references/council.md`'s Ledger note for the
exact conditions and why council's `n=6` spend precedes its `Workflow(...)`
call rather than following it. This section must say plainly that council
was skipped and why — never silently omit it or render it as if council
simply produced no top3.

## Discarded Outliers

<Only outliers that were discarded, or "None — every outlier considered survived the feasibility filter." if empty.>

| Outlier | Category | Reason |
|---|---|---|
| "<raw outlier text>" | impossible / hallucinated / word-salad | <one-line reason> |

## Run Context

- Outliers considered: <count> (top_n=<top_n>, candidates_considered=<candidates_considered>, gated_out=<gated_out>)
- Calibration: cleared=<true|false>, best_score=<score>
- Yield: <returned>/<scheduled> swarm agents returned a schema-valid idea
```

The Discarded Outliers section is not optional even when empty — an
explicit "None" line is what lets a human tell "the filter ran and kept
everything" apart from "this section was forgotten."

## Verifying this stage (fixture-based, no automated harness)

There is no pytest suite for this unit — synthesis and the feasibility
rubric are LLM judgment, not deterministic code, so verification is a
fixture-plus-manual-read check against the rubric and artifact shape above,
not an assertion suite. To check a run (or a hand-built fixture pair of
`outliers.json` + `baseline.json`) satisfies this stage:

1. **Word-salad discard (AE3).** Build (or use) an `outliers.json` where
   one entry is incoherent (grammatically broken, no extractable
   subject/action/object) but was well-formed enough by Stage 4's lexical
   gate to survive (e.g. valid dictionary words in a scrambled, non-
   propositional order). Run synthesis. Confirm: the produced `report.md`'s
   Discarded Outliers table lists it under `word-salad`, and no strategy in
   the Emergent Ideas section is built from it.
2. **Artifact shape.** For any fixture pair, confirm `report.md` always
   contains both a `## Baseline` and a `## Emergent Ideas` section header,
   even when only one outlier survives synthesis (a single-strategy
   Emergent Ideas section is still a fully-formed section, not a
   truncated one).
3. **Empty survivors.** Build an `outliers.json` where every entry matches
   one of the three discard categories. Confirm the Emergent Ideas section
   states explicitly that nothing survived (the "0 strategies survived"
   copy above) rather than rendering an empty `##` header with no body.
4. **Degenerate baseline.** Feed a `baseline.json` carrying `status:
   "no_consensus"` (regardless of what `outliers.json` looks like).
   Confirm the Baseline section uses the "no consensus baseline formed"
   wording from the skeleton above — distinct, word-for-word-different,
   from any blob-case language (blob is U7's territory and is never
   surfaced by Stage 5, since blobbed runs never reach here with a
   non-empty `outliers.json` to synthesize).

A run (or fixture pair) passes this stage's verification when all four
checks hold and `report.md` is valid, renderable Markdown with no
placeholder text (`TODO`, `<>` template markers) left in the output.
