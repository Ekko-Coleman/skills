# Orchestration Reference

Supporting detail for `SKILL.md`: how to author the swarm Workflow
invocation, how the per-run budget is partitioned, and the general shape of
this skill's retry/calibration loops. `SKILL.md` is the authoritative stage
sequence; this file is where the mechanics behind each hand-off live so
`SKILL.md` itself stays readable as prose.

## Run-id convention

Each invocation of this skill creates one run directory under
`runs/<run-id>/`. Use a sortable, collision-resistant id of the form
`YYYYMMDD-HHMMSS-<short-slug>`, where `<short-slug>` is a few words derived
from the problem statement (lowercase, hyphenated, no punctuation). Sortable
timestamps let a human scan `runs/` chronologically without opening files;
the slug lets them recognize a run without opening it either.

Never reuse a run-id. If a run is retried end-to-end after a full failure
(as opposed to an in-run blob retry, which stays inside the same run
directory), start a fresh run-id rather than overwriting the old one — the
whole point of KTD8's disk checkpoint is that nothing gets silently
clobbered.

## Workflow-authoring conventions

The swarm itself runs inside a single shipped script,
`workflows/swarm.workflow.js` (built in U4), invoked as:

```
Workflow({ scriptPath: 'workflows/swarm.workflow.js', args: { seeds, size, model, problem } })
```

Conventions that apply to that script and to any other Workflow invocation
this skill makes (e.g., a calibration-sized sub-run):

- **Parameterize through `args`, don't regenerate the script.** The skill
  passes personas, constraints, problem slice, size, and model as data. It
  does not write a fresh JS file per run — that would forfeit resumability
  and make the script itself untestable in isolation.
- **Use `parallel()` for fan-out.** One agent per seed. Let the Workflow
  runtime own concurrency — it caps at `min(16, cores-2)` concurrent agents
  and enforces its own retry/backoff behavior. Do not reimplement an async
  pool or manual rate-limiting inside the script (R12); that duplicates
  what the runtime already guarantees and is a likely source of subtle
  bugs under load.
- **Force output shape with `schema`.** Each swarm agent's call sets a
  `schema` that structurally enforces the one-or-two-sentence idea output.
  Relying on prompt instructions alone to keep responses short is not
  sufficient — schema enforcement is what makes `scheduled` vs `returned`
  telemetry meaningful (a response that fails schema validation is a
  rejection, not a idea).
- **Model/effort per role.** Swarm agents run on their own seed's assigned
  `model` (a mixed opus/sonnet/haiku fleet — see Budget partitioning below
  for the tier that produces it), `effort: 'low'` — cheap and fast at the
  cheap tiers, still appropriate for volume at the expensive ones.
  Calibration probes are the deliberate exception: they always run `haiku`
  regardless of which model an individual seed carries, because a probe
  measures constraint-induced lexical diversity, not model quality, and a
  constant probe model keeps escalation scores comparable across runs and
  tiers (haiku is also the modal fleet member at every tier, so this never
  starves the probe of eligible seeds). Every coordinator role — synthesis,
  validators, aggregators, judges, and council — omits `model` entirely and
  inherits whatever model the surrounding companion/orchestrator session is
  already running on, rather than pinning a tier. This is a deliberate
  cost/quality/consistency split across three different roles, not an
  oversight if you notice the asymmetry: swarm agents need volume at a known
  cost, calibration needs a constant yardstick, and coordinator roles need
  to reflect whatever judgment quality the session is already paying for.
- **No filesystem, no Python, inside the script.** Dynamic Workflow scripts
  are pure JS with no disk or Python access. This is *why* Stage 4's
  filtering happens after the workflow returns, driven by the skill, rather
  than inside the workflow itself — scikit-learn-style statistics simply
  cannot run in that environment.
- **Keep the in-band payload small.** The workflow's `return` value comes
  back to the skill as the literal tool result, not via a side channel, and
  that channel has a size ceiling that scales with swarm size. Return
  provenance as ids (`persona_id`, `constraint_id`) resolvable against
  `seeds.json`, never as echoed persona/constraint text. Also return
  `scheduled` and `returned` counts alongside the ideas array — this is the
  only place that yield telemetry can originate, since a dropped/rejected
  agent produces no other trace.
- **`meta`/`phases` block.** Keep the `phases` array a pure literal in the
  script (no expressions) — this is a general Workflow-authoring
  requirement, not specific to this skill.

## Budget partitioning (current shape)

The full budget model for this skill is deliberately minimal for the first
build: **one per-run agent counter**, checked before every spawn regardless
of which stage is spawning. Calibration batches, the main swarm, any blob
retry, and (as of the tiered-fleet/council revision) the Council and
Synthesis stages all decrement the same counter — there is no separate
sub-cap for each. Concretely (values are config, not hardcoded — see
`scripts/estimate.py`):

- **Tiers replace raw sizes.** The user requests a t-shirt tier —
  `s`/`small`, `m`/`medium`, `l`/`large`, `xl`/`huge` — or a raw number,
  which resolves to whichever tier's fleet total is nearest (ties break to
  the smaller tier). Default tier: `s` (14 agents: 1 opus + 3 sonnet + 10
  haiku), no confirmation required.
- Confirmation threshold: unchanged at ~50 agents. `s` (14) and `m` (28)
  fall under it; `l` (56) and `xl` (112) both exceed it and always require
  the user to explicitly confirm before any spawning begins.
- Hard per-run ceiling: unchanged at ~200. A spawn that would cross this is
  refused outright, at any stage, with no partial spawn.
- **`xl` blob-retry note.** A full `xl` blob retry re-spends the entire
  fleet a second time: 112 (initial swarm) + 112 (retry) + 6 (council) + 1
  (synthesis) ≈ 231, which exceeds the 200 hard ceiling even though the
  initial `xl` run alone (112) does not. This is not a new rule — it is the
  existing "the shared counter outranks the try cap" behavior (see Loop
  guidance below) — but the tiered-fleet/council revision is what makes it
  reachable in practice, at `xl` specifically. When it fires, `spend`'s
  denial stops the retry loop via the outcome report exactly as it would at
  any other tier; the ceiling itself is not raised to accommodate `xl`. `l`
  (56) survives one full retry (56 + 56 + 6 + 1 = 119, under 200); `xl` does
  not survive one.
- Session-lifetime ceiling: the Workflow runtime enforces a 1000-agent cap
  shared across the whole session (not per-run). This skill does not yet
  persist a cross-run counter against that cap — see `## Cost Guardrails
  (U5)` below and the plan doc's Scope Boundaries for what's deferred and
  why. In the meantime, treat the 1000-agent cap as a plain reminder: stop
  starting new runs as the session's cumulative agent spend approaches it.

A more elaborate three-way `cal`/`swarm`/`retry` sub-cap partition, a
`min_viable_swarm` floor, and a persisted lifetime counter were considered
during planning and explicitly deferred until after the end-to-end
validation run earns them. Don't add that machinery preemptively — it only
pays for itself once this skill is actually being run repeatedly at scale.

## Cost Guardrails (U5)

The Budget partitioning section above states the shape (one shared counter,
tiers resolving to 14/28/56/112 agents, confirm threshold ~50, hard ceiling
~200); this section is the mechanics of `scripts/estimate.py`, the module
that actually owns that counter and the arithmetic around it (KTD9).
Nothing in this section should be re-derived in prose — every number below
comes from calling the script.

### Three questions, three functions

Don't conflate "what fleet does this requested tier resolve to," "is that
fleet's total big enough to need confirmation," and "does the run have
enough budget left for this specific spawn" — three different questions,
answered by three different functions:

- **`resolve_tier(spec)`** answers the first question: given a tier alias
  (`s`/`small`, `m`/`medium`, `l`/`large`, `xl`/`huge`) or a raw number, it
  returns `{tier, fleet, total}` — the canonical tier key, its `{opus,
  sonnet, haiku}` composition, and the fleet's total agent count (14/28/56/
  112). A raw number resolves to whichever tier's total is nearest, ties
  breaking to the smaller tier. `None`/empty resolves to the default tier,
  `s`.

- **`classify_request(requested_size, ...)`** answers the second question,
  once, at Stage 0, before anything is generated or spawned. As of the
  tiered-fleet revision SKILL.md never calls this directly — it is called
  internally by the `tier` CLI subcommand below, against the resolved
  tier's `total` — but it still returns one of the same three verdicts:
  - `no_confirmation_needed` — `requested_size <= confirm_threshold` (default
    50). Proceed straight to seed assembly.
  - `confirmation_required` — `confirm_threshold < requested_size <=
    hard_ceiling` (default 200). SKILL.md must get explicit confirmation
    before generating seeds or spawning anything (R10, AE2). On decline,
    SKILL.md offers exactly two paths — proceed at the default tier (`s`,
    14 agents), or abort — never a silent downgrade.
  - `rejected` — `requested_size > hard_ceiling`. Refuse the request outright
    before any workflow launches (R11); there is no confirmation path around
    a rejection, only a smaller tier.

  A size exactly at a threshold falls on the *cheaper* side: `50` needs no
  confirmation, `200` needs confirmation but is not rejected. Only a size
  that would land *past* the ceiling is rejected. Concretely: `s` (14) and
  `m` (28) both classify `no_confirmation_needed`; `l` (56) and `xl` (112)
  both classify `confirmation_required`.

- **`check(run_dir, n, hard_ceiling=...)`** and **`spend(run_dir, n,
  hard_ceiling=...)`** answer the third question, every time any stage is
  about to launch agents — the initial swarm, every calibration batch, any
  blob retry, and (as of the tiered-fleet/council revision) the Council and
  Synthesis stages (R11, KTD9). Both report an allow/deny verdict and the
  ledger's resulting agent count. `check` previews the effect of spending `n`
  without persisting anything (useful for a dry-run confirmation summary);
  `spend` commits it. A `spend` that would push the count past `hard_ceiling`
  is denied outright and the ledger is left completely unchanged — there is
  no partial spend, so a run can never end up "half over budget."

`resolve_tier`/`classify_request` operate on the *requested tier as the user
specified it*; `check`/`spend` operate on the *live ledger*, which
accumulates across every stage of the run. A request can pass
`classify_request` (say, tier `m`, 28 agents, no confirmation needed) and
still have individual `spend` calls denied later if calibration retries,
council, and synthesis push the run's combined total past `hard_ceiling` —
that's the shared-counter behavior Budget partitioning describes, not a bug.

### Calling `tier` from SKILL.md's Stage 0

SKILL.md's Stage 0 shells out to a single subcommand, `python
scripts/estimate.py tier <spec>`, rather than calling `resolve_tier` and
`classify_request` separately — the CLI composes both (plus
`model_sequence` and `estimate_fleet_cost`, see below) into one JSON
payload: `{tier, fleet, total, model_sequence, gate, estimate}`. `gate` is
exactly `classify_request`'s verdict dict, computed against the resolved
tier's `total`. Treat this as the one call Stage 0 needs; there is no
occasion for SKILL.md to independently call `resolve_tier`/
`classify_request`/`estimate_fleet_cost` when `tier` already returns their
composed result.

### The ledger (`ledger.json`)

`spend` persists its running count to `ledger.json` in the run directory
(the same file KTD8/SKILL.md's Run directory schemas describe) as `{count,
spends: [{stage, n, count_after}, ...]}`. Every stage's spends land in that
one list — `stage` is a free-form label (`"calibration"`, `"swarm"`,
`"retry"`, and, as of the tiered-fleet/council revision, `"council"` and
`"synthesis"`) for human inspection, not a sub-budget; there is no
per-stage cap here, only the shared `hard_ceiling` (see Budget partitioning
above for why the three-way sub-cap partition is deferred). `check` never
writes to this file — only `spend` does, and only when it succeeds.

### Cost/quota estimate, and its mid-run refinement

Before the run starts, `estimate_cost(agents, ...)` projects token use and a
rough dollar figure from placeholder per-agent token assumptions (R9) — this
is what SKILL.md reports alongside the projected agent count at Stage 0. That
pre-run number is explicitly a guess, not a measurement: the assumptions
behind it are open questions the plan defers past this build.

Once the calibration batch (U6) has actually run and its token usage is
known, call `refine_estimate(remaining_agents, calibration_actuals, ...)`
with `calibration_actuals = {agents, input_tokens, output_tokens}` measured
from that batch. This replaces the placeholder per-agent assumption with the
per-agent average actually observed, so the estimate the user confirms
against before the main swarm reflects real usage rather than a pre-run
guess (KTD9's stated rationale for why this is scripted, not eyeballed). The
refined estimate's `source` field reads `calibration_actuals` instead of
`assumption`, so a human scanning the run directory can tell which kind of
number they're looking at.

### Calling this from SKILL.md

SKILL.md shells out to `scripts/estimate.py`'s CLI rather than importing it
inline — `tier`, `check`, `spend`, `estimate`, and `refine` subcommands each
print their result as JSON. Stage 0 calls `tier` (see above); `gate` (the
bare `classify_request` CLI entry point) still exists for direct use but
SKILL.md itself never calls it now that `tier` composes it. This keeps the
pattern identical to how `filter.py` is invoked in Stage 4: the skill is the
caller, the script is the arithmetic, and the run directory is the shared
state between calls.

## Loop guidance (calibration and blob retry, general shape)

This skill has exactly two loops, calibration (Stage 1→3, pre-swarm) and
blob retry (Stage 4→3, post-filter). Both are built out in their own units
(U6, U7 respectively), but they share a common shape worth stating once
here rather than duplicating it in both places:

- **Every iteration must consume a try**, regardless of whether that
  iteration "worked." A loop that only decrements its try-counter on
  failure can stall forever on a degenerate edge case (e.g., a zero-length
  or singleton batch). Decrement first, evaluate second.
- **Every iteration must also consume from the shared per-run agent
  counter** (see Budget partitioning above), not from a separate loop-local
  budget. A loop that has try-cap headroom but no agent-counter headroom
  still has to stop.
- **On exit — whether by clearing the goal or exhausting tries — write down
  where the loop landed**, not just that it stopped. A human (or a
  downstream stage) reading the run directory later needs to know whether a
  loop cleared its floor, ran out of tries first, or ran out of budget
  first; these are different diagnoses for the same "loop is over" event.
- **Neither loop retries indefinitely on its own initiative.** Both are
  bounded by an explicit try cap in addition to the shared counter, so a
  pathological input cannot turn one bad run into an unbounded spend.

The specific goal each loop is chasing (a diversity floor for calibration; a
non-empty outlier set for blob retry), the specific escalation it applies
between tries, and the specific metadata it writes on exit are each owned by
their respective unit — see `## Blob Retry (U7)` below and the calibration
loop section of `SKILL.md`.

## Blob Retry (U7)

Mechanics behind SKILL.md's Blob Retry section (Stage 4 → Stage 1, KTD10).
Triggered only when `outliers.json`'s `status` is `"no_outliers"` (the blob
sentinel) — never the degenerate-baseline case, which is a different
condition U8's synthesis handles on its own terms.

**Escalation step:** the same escalation calibration uses — see
`calibrate.py`'s `escalate(constraint_level, temperature)` and its
`DEFAULT_TEMPERATURE_STEP`/`DEFAULT_MAX_TEMPERATURE` constants. One
constraint-tightening rule serves both loops, since both are responding to
the same "output collapsed too much" symptom; SKILL.md applies it in prose
the same way it does for calibration (`calibrate.py` does not own seed I/O
for either loop).

**Each iteration:**
1. Escalate `constraint_level`/`temperature` and regenerate `seeds.json` at
   that level, the same way Stage 1 builds it the first time, just against
   the escalated constraint-bank entry. The regenerated seeds re-apply the
   *same* tier's `model_sequence` in order (slot `i` gets `model_sequence[i]`
   again) — a retry re-rolls persona/constraint/temperature content, not the
   fleet composition, so the tier confirmed at Stage 0 still holds.
2. **Decrement the retry try-counter first**, before spawning anything — the
   Loop guidance rule above, applied here: a degenerate (zero/singleton
   yield) retry still consumes a try.
3. Call `scripts/estimate.py spend <run_dir> <swarm_size> --stage retry` for
   the **full swarm size** (not a calibration-sized sub-batch — a retry skips
   calibration and re-runs the swarm at full strength). If `spend` denies,
   stop the loop immediately regardless of tries remaining — the shared
   counter outranks the try cap (Budget partitioning above).
4. Re-run `Workflow(...)` with the escalated `seeds.json`, overwrite
   `ideas.json` with the new result (superseded, not merged — a retry is a
   fresh sample within the same run, not a new run), then shell out to
   `scripts/filter.py` directly against it. Calibration is not re-entered:
   its floor check already ran once for this run, and re-running it would
   spend counter budget without changing the retry's own outlier verdict
   (KTD10).
5. Read the new `outliers.json`'s `status`. `"ok"` exits the loop
   successfully — hand off to Stage 5. `"no_outliers"` with both the try cap
   and the counter still open goes back to step 1; `"no_outliers"` with
   either exhausted exits unsuccessfully.

**On exit**, either way, there is no blob-retry-specific ledger file to
write: `ledger.json` already carries every retry spend (`stage: "retry"`),
and calibration's endpoint block already lives in `seeds.json` (KTD10). A
retry only *reads* `cleared` from that block when composing the outcome
report below — it never rewrites it.

**Outcome report** (KTD10, R17), assembled directly into `report.md` when
retries are exhausted without ever producing a non-empty `outliers.json`:
state plainly that outliers were not found, then attach (a) which limit
stopped the loop — try cap vs. the shared counter, read from the last
`spend`/loop state, not re-derived; (b) calibration's `cleared` flag from
`seeds.json`'s endpoint block, so a reader knows whether the swarm launched
on seeds calibration had already flagged as too similar; (c) the final
attempt's yield/health telemetry (`scheduled` vs. `returned` from
`ideas.json`) — a blob with heavy yield loss reads differently than a blob
from a full-strength swarm. This is KTD11's "telemetry on every outcome"
requirement at the coarse level this build needs — a five-value failure
taxonomy is deferred to post-U10 hardening (Scope Boundaries).

## End-to-End Runbook (U10)

The first live end-to-end validation run, executed 2026-07-02 (UTC), using the
real `Workflow({scriptPath: 'workflows/swarm.workflow.js', ...})` mechanism for
every swarm/calibration fan-out. (A first attempt earlier the same day
incorrectly substituted ad-hoc subagents for the Workflow tool after wrongly
concluding it was unavailable; that attempt's verdict was discarded and this
section reflects the corrected re-run — see the run directories below, not the
ones a stale copy of this section may still reference elsewhere.) Run
directories are gitignored (KTD8), named here for traceability:

- **Run 1 (tuning):** `runs/20260702-013000-avocado-pit-swarm-v2/` — problem
  `avocado-pit`, swarm size 16.
- **Run 2 (held-out):** `runs/20260702-013000-leaking-pipe-swarm-heldout/` —
  problem `leaking-pipe`, swarm size 12 (plus one escalated retry, also size
  12 — see Separability outcome below).

Both runs' Stage 3 fan-out and calibration batches ran through the real
`Workflow(...)` tool, `model: 'haiku'`. Everything downstream (`estimate.py`,
`calibrate.py`, `filter.py`) ran unmodified as shipped. Both runs recorded
100% yield on every batch (Run 1: 4/4 calibration + 16/16 swarm; Run 2: 4/4
calibration + 12/12 swarm + 12/12 retry swarm; zero schema rejections). Both
calibration batches cleared the diversity floor (0.4) on the first try — Run 1
score 0.879, Run 2 score 0.874 — so no calibration escalation fired. Ledger
totals: Run 1 = 20 agents (4 calibration + 16 swarm); Run 2 = 28 agents (4
calibration + 12 swarm + 12 blob-retry swarm). Both well under the 200 per-run
ceiling; ledger arithmetic verified against `ledger.json` in each run
directory.

### Frozen filter parameters (tuned on Run 1, applied unchanged to Run 2)

`--cluster-distance-threshold 0.78 --consensus-min-count 2` (every other
`filter.py` parameter left at its default). Chosen over the defaults
(`0.70` / `3`, which yielded a 2-cluster / 9-outlier split on Run 1 — a 56%
outlier rate) because the looser cut produced Run 1's intended
**dense-consensus + sparse-tail** shape (2 clusters of 10 and 2 / 4 outliers,
25% outlier rate). Frozen at these values before Run 2 ran; Run 2 did not
retune them.

### Separability outcome (the KTD11(b) gate — recorded on Run 2's original
attempt only, before any retry)

**FAIL.** With the frozen parameters applied unchanged and no retuning, the
held-out Run 2 produced `outliers.json` `status: "no_outliers"` — the blob
case — with all 12 ideas absorbed into 3 consensus clusters (weights 8, 2, 2)
and nothing isolated. This is the exact failure mode KTD11(b) exists to catch:
parameters tuned on one run's specific similarity distribution did not
generalize to a different run's distribution, where the swarm output happened
to converge harder (nearly all 12 ideas independently proposed some variant of
"wrap in rubber, clamp tight"). **The gate is load-bearing and this result is
not overridden by anything that happened afterward** (see Blob retry below) —
per this unit's own approach text, a frozen-filter failure to separate
held-out output means the experiment's downstream numbers would be noise, so
nothing past this point is read as a premise verdict.

### Blob retry (U7), exercised for real — a separate, secondary finding

Because Stage 4 returned the blob sentinel, the real Blob Retry mechanism
(R17) was exercised: escalated constraints (materials shifted from
rubber/clamp to soap/wax/grit, stricter format constraints, temperature raised
per `calibrate.escalate()`: level 0→1, temp 0.95→1.0), calibration skipped per
U7's design, swarm re-rolled at the same size (12) with the same frozen filter
params. **This retry succeeded**: `outliers_retry1.json` produced 2 real
outliers (a non-blob, non-degenerate split: 3 consensus clusters of weights 5,
3, 2). This confirms U7's retry loop functions correctly end-to-end on a real
blob — a valid, useful operational finding. **It must not be read as rescuing
the KTD11(b) verdict above**: the retry used different seeds and constraints
than the original held-out attempt, so its success shows only that a
differently-constrained re-roll of the swarm eventually produced isolable
output — not that Run 1's frozen filter parameters generalized to the
originally-posed held-out problem. Both `runs/.../report.md` files document
this distinction explicitly, including a two-stage Run Context section in
Run 2's report separating the primary (blob) and retry (synthesized) outcomes.

### Eval layer — not run, and this is deliberate

Per this unit's own approach text, a frozen-filter failure to separate the
held-out swarm means the experiment is dead for measurement purposes past that
point: Semantic Entropy and judge scores computed on data the filter couldn't
validate would be numbers without a defensible basis for comparison, not a
weak-but-real signal. Running `eval/run_eval.py` here and reporting its output
as evidence either way would be exactly the "fabricated eval.json" this unit's
approach text warns against. No `eval.json` was produced for either run this
attempt.

### Verdict

**Separability gate: FAIL. Premise verdict: not measured (gate failure
upstream of any entropy/judge comparison), not a premise null.** Per KTD11(c),
a failed measurement instrument is recorded as inconclusive with respect to
the premise, not as evidence against it — the experiment did not fail to find
diversity beating a baseline; it failed to validate that its filter could tell
the difference on held-out data in the first place. This is itself an honest,
informative first-build finding: KTD3's specific thresholds (tuned by hand on
n=16) are more brittle across problems than hoped, at least at this swarm
size. Concretely for post-U10 hardening: prioritize either (a) a less
hand-tuned, more automatic threshold-selection procedure (e.g. deriving the
cluster cut from the corpus's own similarity distribution rather than a fixed
constant), or (b) exercising the `--fallback-embeddings` escape hatch on a
held-out run before assuming the lexical stack alone is sufficient at this
corpus size. A single tuning/held-out problem pair also cannot distinguish
"this filter design is brittle" from "this specific pair of problems was
unlucky" — both readings should be tested via replication (more problem pairs,
more reseeds) before concluding either way. Telemetry was clean on both runs
(100% yield, zero rejections), so the FAIL is a real measurement-validity
finding, not an artifact of a degraded run.
