# The Council: two-round deliberation + deterministic Borda tally

This is the method reference for the Council stage: a fixed panel of three
councilor agents that judges a small set of candidate strategies (baseline
clusters, statistical outliers, synthesized strategies — whatever the
calling skill has assembled by the time Council runs) purely on **novelty**
and **feasibility**, then a fully deterministic, non-LLM tally over their
votes. It complements `synthesis.md` (Stage 5's qualitative feasibility
*filter*, which decides what is even eligible to reach the council) and
`filtering.md` (Stage 4's statistical outlier extraction, upstream of both).
Council does not re-run either of those judgments — it only ranks whatever
candidate set it is handed.

Two pieces do the work, and they do not overlap:

- **`workflows/council.workflow.js`** — the two-round agent deliberation.
  Pure LLM judgment, structurally constrained by schema. Never computes a
  score.
- **`scripts/council.py`** — the `tally` CLI subcommand. Pure arithmetic
  over what the workflow already wrote to disk. Never talks to a model.

## Why two rounds, not one

A single round of independent nominations would tell you what three judges
think in isolation — useful, but blind to the fact that a good argument one
councilor raises might change another's mind, and a shared blind spot across
all three would go uncorrected. A single round of *discussion* with no
independent baseline first would have the opposite problem: whoever argues
first (or loudest) anchors everyone else, and there is no record of what
anyone actually thought before being anchored.

Two rounds get both properties:

1. **Round 1 (independent).** All three councilors nominate a ranked top-3
   in parallel, from the same fixed candidate digest, with zero visibility
   into each other's output. This is the anchor-free baseline — three
   genuinely independent reads of the same candidate set.
2. **Round 2 (informed).** All three councilors see *everyone's* round-1
   nominations and arguments verbatim (including their own), then cast a
   final ranked ballot. This is where persuasion is allowed to happen, but
   only after each councilor's own unanchored opinion is already on the
   record — round 1's nominations remain visible in `council.json` even
   though they are never scored, precisely so a human reading the run later
   can see whether round 2 changed anyone's mind and, if so, why.

Only round 2's ballots are Borda-scored (see below). Round 1 nominations are
informational input to round 2, not a parallel scoring track — scoring both
rounds would double-count whatever a councilor believed in round 1 and still
believed in round 2, silently over-weighting the councilors who didn't
change their mind.

## Why active-model councilors

Council is a coordinator role, not a swarm-volume role: three calls total,
not dozens, and each one is doing comparative judgment across the whole
candidate set rather than generating one cheap idea from an isolated persona
slice. Per this build's model-per-role split (`orchestration.md`:
"Model/effort per role"), coordinator roles — orchestration, validation,
aggregation, judging, synthesis, and council — run on the session's own
active model rather than a pinned tier. Concretely: **every `agent()` call
in `council.workflow.js` omits the `model` key entirely.** This is a hard
requirement, not a default that happens to look that way — see the
`agent()`-call static check in `council.workflow.test.js`, which fails the
suite if a `model:` key is ever reintroduced into the runtime fan-out. Do
not "fix" this by pinning `model: 'opus'` even though that was this stage's
pre-revision design; the whole point of the revision is that the council
inherits whatever model the surrounding companion/orchestrator session is
already running on.

Calibration probes (Stage 1) are the deliberate *exception* to the
active-model rule, not a precedent for relaxing it here — they stay
`haiku` because they measure constraint-induced lexical diversity and need a
constant, comparable probe model across runs. Council has no such
comparability requirement across runs; it only needs to reflect whatever
judgment quality the active session is already paying for.

## Why enum schemas kill id hallucination

Every schema in this stage — `buildNominationSchema(ids)` for round 1,
`buildBallotSchema(ids)` for round 2 — builds its `id` (or ballot item)
constraint as `{type: 'string', enum: ids}`, where `ids` is the *live*
candidate id list for this specific council run. This is not a validation
convenience; it changes what is possible for the model to emit. A model
producing structured output against a JSON Schema with an `enum` constraint
cannot emit a string outside that enum — the decoding constraint makes it
as structurally impossible as emitting invalid JSON. Compare this to asking
in prose "please only reference ids from this list" and then checking the
response afterward: that approach can only ever *catch* a hallucinated id
after the fact (and only if whatever checks it remembers to). The enum
approach makes the failure mode unrepresentable in the first place, which is
exactly the same reasoning `swarm.workflow.js`'s `ONE_LINER_SCHEMA` uses to
force one-or-two-sentence output structurally rather than by instruction
alone (R5, `orchestration.md`).

One consequence worth stating plainly: `council.py`'s `validate_ballot`
still defensively checks for unknown ids anyway. This is not
redundant-because-untrusting — it is the same "structural enforcement, not
just prompted enforcement" caution applied to the *tally*, which reads
`council.json` off disk and has no way to know, just from the JSON, whether
some other, non-schema-constrained path wrote a ballot into that file later.
Defense in depth, not distrust of the schema mechanism itself.

## The prompts, exactly

Both prompts are built from the same `buildCandidateDigest(candidates)` —
one numbered line per candidate, its id in brackets, title, text, and
whatever provenance stats it carries (`models: haiku×3, sonnet×2`,
`agents: N`, `rank_score: 0.NN`) — so every councilor in every round is
judging from an identical reference list.

**Round 1** (`buildRound1Prompt(digest, problem, councilorName)`):
states the councilor's name, the full problem statement, the candidate
digest, and instructs judgment on exactly two axes — NOVELTY and
FEASIBILITY — explicitly ruling out tone/comfort/politeness as grounds for
ranking. Asks for a ranked top-3 nomination, each with a sharp, specific
argument. Nothing about round 2 is mentioned — a round-1 prompt has no way
to reference nominations that don't exist yet.

**Round 2** (`buildRound2Prompt(digest, problem, councilorName,
round1Results)`): repeats the problem and digest, then appends *every*
councilor's round-1 nominations and arguments verbatim, rendered by
councilor with each nomination on its own numbered line — including an
explicit `<councilor>: abstained (no valid round-1 nomination).` line for
any councilor whose round-1 result didn't survive validation, so round 2
never silently pretends an abstention didn't happen. The councilor is then
asked to weigh the other arguments against their own round-1 read, and cast
a final ballot: exactly 3 distinct ids, ranked best first, with a
justification that must engage with what was actually argued (not just
restate round 1).

## The schemas, exactly

```
buildNominationSchema(ids) ->
{
  type: 'object', required: ['nominations'],
  properties: { nominations: {
    type: 'array', minItems: 3, maxItems: 3,
    items: { type: 'object', required: ['id', 'argument'],
      properties: {
        id: { type: 'string', enum: ids },
        argument: { type: 'string', minLength: 1, maxLength: 500 },
      } },
  } },
}

buildBallotSchema(ids) ->
{
  type: 'object', required: ['ballot', 'justification'],
  properties: {
    ballot: { type: 'array', minItems: 3, maxItems: 3, uniqueItems: true,
              items: { type: 'string', enum: ids } },
    justification: { type: 'string', minLength: 1, maxLength: 700 },
  },
}
```

Array order in `nominations` and `ballot` **is** the ranking — there is no
separate `rank` field to keep in sync with position, by design; a
rank-as-position schema cannot drift out of order the way a
rank-as-integer-field schema could (e.g. two nominations both claiming
`rank: 1`).

## Council's own output shape (before the tally runs)

`council.workflow.js` returns, and the calling skill persists verbatim into
`council.json` (alongside the `candidates` array it built before invoking
the workflow):

```json
{
  "candidates": [ /* the calling skill's input, unchanged */ ],
  "round1": [
    { "councilor": "c1", "nominations": [ { "id": "O1", "argument": "..." }, ... ] },
    { "councilor": "c2", "nominations": null },
    { "councilor": "c3", "nominations": [ ... ] }
  ],
  "round2": [
    { "councilor": "c1", "ballot": ["O1", "S1", "B1"], "justification": "..." },
    { "councilor": "c2", "ballot": null, "justification": null },
    { "councilor": "c3", "ballot": ["S1", "O1", "B1"], "justification": "..." }
  ],
  "abstentions": ["c2"]
}
```

A `null` `nominations`/`ballot` marks a councilor whose agent call errored,
was skipped, or returned something that failed schema validation — recorded
as an abstention, never a crash (`normalizeCouncilResult`'s job). This is
the same null-tolerance discipline `swarm.workflow.js` applies to a
schema-rejected idea (`ideas.filter(Boolean)`), generalized to a
two-round, three-agent shape.

## The Borda tally (`council.py tally`)

Runs entirely after the workflow returns, over what is already on disk.
**Only round-2 ballots are scored** — see "Why two rounds" above for why
round 1 is informational, not a parallel scoring track.

- **Points:** rank 1 → 3, rank 2 → 2, rank 3 → 1 (`POINTS = (3, 2, 1)`,
  config not hardcoded law, per this skill's convention).
- **An abstained councilor** (null ballot, or a ballot that fails
  validation below) **contributes nothing** — not a zero vote for every
  candidate, just an absent one. A 2-of-3-councilor tally is a smaller but
  still valid tally, not a degraded one padded with fabricated zeros.
- **Every candidate appears in the tally**, including one that received
  zero votes — `tally` is a complete scoreboard, not a sparse list of only
  the candidates someone happened to vote for.

### Ballot validation (defensive, never crashes)

Before a round-2 ballot can contribute any points, `validate_ballot` cleans
it in this order — every branch that changes or drops something appends a
one-line, councilor-attributed note to `warnings`:

1. **Not a list at all** (missing, null, a string, ...) → dropped
   (abstained).
2. **Duplicate ids** → later duplicates removed, first occurrence order
   preserved.
3. **Unknown ids** (not in this run's candidate id list) → removed.
4. **Fewer than 3 distinct known ids remain** after steps 2–3 → the whole
   ballot is **dropped**, not partially scored. There is no principled way
   to award Borda points from a 1- or 2-item ballot without inventing a
   ranking the councilor never cast.
5. **More than 3 remain** (a wrong-length ballot that slipped past the
   schema, e.g. a non-compliant model) → **truncated** to the first 3,
   in the order given.

This is why the plan's own phrasing ("dropped or truncated") is a real
either/or, not a vague hedge: too-short is always a drop, too-long is always
a truncation, and both are always logged.

### Tie-break chain

Applied to order every candidate id (used both for the full `tally` view and
for selecting `top3`), in this order — each level only matters when every
level above it is exactly tied:

1. **Higher Borda total** wins.
2. **More firsts** (rank-1 votes) wins.
3. **More seconds** (rank-2 votes) wins.
4. **Higher candidate `rank_score`** wins (a candidate with no `rank_score`
   field, e.g. most baseline clusters, counts as `0.0` — not excluded,
   not treated as a disqualifier, just the bottom of that axis).
5. **Lexicographic id, ascending** — the final, always-decisive tie-break,
   since ids are unique by construction. This guarantees the whole chain
   always terminates in a total order, never a real tie in the output.

`method.tiebreak` in the written-back `council.json` is exactly
`["borda", "firsts", "seconds", "rank_score", "id"]` — this list is the
tie-break spec, not documentation of it; if you ever need to check what
order was actually applied to a specific run, read this field rather than
re-deriving it from this doc.

### What gets written back into `council.json`

`council.py tally --run-dir <dir>` reads `<dir>/council.json` (which already
holds `candidates`/`round1`/`round2`, written by the calling skill) and
writes these keys back into the *same* file, alongside the untouched input:

```json
{
  "tally": {
    "O1": { "borda": 8, "firsts": 2, "seconds": 0, "thirds": 2 },
    "S1": { "borda": 6, "firsts": 1, "seconds": 2, "thirds": 1 },
    "B1": { "borda": 4, "firsts": 0, "seconds": 2, "thirds": 2 }
  },
  "top3": [
    { "id": "O1", "borda": 8, "justifications": { "c1": "...", "c3": "..." } },
    { "id": "S1", "borda": 6, "justifications": { "c1": "...", "c2": "...", "c3": "..." } },
    { "id": "B1", "borda": 4, "justifications": { "c2": "..." } }
  ],
  "method": { "points": [3, 2, 1], "tiebreak": ["borda", "firsts", "seconds", "rank_score", "id"] },
  "warnings": []
}
```

`top3.justifications` maps `councilor -> that councilor's round-2
justification text`, included **only** for councilors whose *validated*
ballot actually contains that candidate id — a councilor whose ballot was
dropped in validation, or who simply didn't rank this candidate, is absent
from that entry's `justifications`, not present with an empty string. Fewer
than 3 candidates in the run means `top3` has fewer than 3 entries — it is
never padded.

`warnings` is **merged, not replaced**: any warnings already present in
`council.json` before `tally` ran (e.g. a prior stage recording why council
was skipped) are preserved, and the tally's own validation warnings are
appended after them.

The write is fully deterministic: `json.dumps(..., sort_keys=True,
ensure_ascii=False)` over the same input byte-for-byte across repeated runs
(list *element* order, e.g. candidate order or a ballot's ranking, is never
touched by `sort_keys` — only the top-level and nested dict *key* order is
normalized). Re-running `tally` over its own already-tallied output is
idempotent, not just deterministic across fresh copies of the input.

## Ledger note

Council spends **6 agents** against the run's shared ledger — three
councilors × two rounds — via `scripts/estimate.py spend <run_dir> 6
--stage council`, using the same spend-first rule as every other stage that
launches agents (`orchestration.md`'s Budget partitioning: decide-then-spend,
never spend-after-the-fact). This spend happens **before**
`Workflow({scriptPath: 'workflows/council.workflow.js', ...})` is ever
called, exactly like the blob-retry spend precedes its own
`Workflow(...)` call.

**Council is skipped entirely** (no workflow call, no spend attempt beyond
the denied one) in two cases:

- **Ledger denial** — `spend(..., 6, stage="council")` returns
  `allowed: false` (the run's shared counter doesn't have 6 agents of
  headroom left). The chat report and `report.md` must say plainly that
  council was skipped and why (ledger exhaustion), not silently omit the
  section.
- **Blob-retry exhaustion** — a run that reached Stage 4's blob retry loop
  and exhausted it (see `orchestration.md`'s Blob Retry section) without
  ever producing a non-empty `outliers.json` has no outlier candidates for
  council to rank in the first place; running council on baseline clusters
  alone, with no emergent-idea candidates at all, would silently misrepresent
  what the stage is for. Skip it and say so, the same way Stage 5's
  synthesis handles a degenerate baseline (`synthesis.md`'s terminal
  conditions table).

Synthesis (Stage 5) is separately newly-ledgered at `n=1` per this same
revision — this is documented here only to prevent double-counting
confusion when reading a run's `ledger.json`: council's 6 and synthesis's 1
are two different `spend` calls with two different `stage` labels
(`"council"`, `"synthesis"`), not one combined entry.

## Fixture-based manual verification checklist

There is no live-model harness for this doc (that's what
`council.workflow.test.js` and `test_council.py` already cover
deterministically); this checklist is for confirming a *real* run's
`council.json` matches this reference, mirroring `synthesis.md`'s
fixture-plus-manual-read style:

1. **Round-1 independence.** Open a real run's `council.json` and confirm
   every `round1[i].nominations[j].id` is drawn from that run's own
   `candidates` list (never a stale id from a different run) and that no
   two councilors' round-1 nominations are byte-identical in both id order
   and argument text — three genuinely independent reads should not produce
   verbatim-identical output even if they happen to agree on ranking.
2. **Round-2 engagement.** For at least one councilor whose round-2 ballot
   differs in ranking from their own round-1 nomination, confirm their
   round-2 `justification` references an argument attributable to a
   *different* councilor's round-1 entry (not just a restatement of their
   own round-1 argument) — this is the qualitative check that round 2 is
   doing real deliberation, not just re-submitting round 1.
3. **No hallucinated ids, structurally.** Confirm every id appearing
   anywhere in `round1`/`round2` is a member of `candidates` — this should
   be true by construction (the enum schema), so finding a violation here
   means the schema was bypassed somewhere, which is a bug to escalate, not
   patch around.
4. **Tally reproducibility.** Run `python scripts/council.py tally
   --run-dir <that run's dir>` a second time over the same `council.json`
   and confirm the file's bytes are unchanged (idempotence) — if they
   differ, the tally is not actually deterministic and that is a bug in
   `council.py`, not an acceptable "close enough."
5. **Abstention honesty.** If `abstentions` is non-empty, confirm the
   corresponding `round1`/`round2` entries actually show `null`
   nominations/ballot for that councilor (not a valid-looking entry that
   was miscategorized), and that `warnings` names the same councilor.
6. **Top3 justification provenance.** For each `top3` entry, confirm every
   councilor key in its `justifications` map actually ranked that candidate
   somewhere in their (validated) round-2 ballot — a justification
   attributed to a councilor who didn't vote for that candidate is a bug.

A run's council output passes this checklist when all six checks hold and
`council.json` contains no placeholder text (`TODO`, `<>` template markers)
anywhere in `round1`/`round2`/`top3`.
