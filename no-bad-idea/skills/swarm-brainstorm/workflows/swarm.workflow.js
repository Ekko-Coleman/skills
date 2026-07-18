export const meta = {
  name: 'swarm-brainstorm-swarm',
  description:
    'Fan out one agent per persona seed, on that seed\'s assigned model (a mixed opus/sonnet/haiku fleet), to produce a single one-or-two-sentence idea, returning ideas with id-based provenance and per-seed model for downstream lexical filtering and yield telemetry.',
  whenToUse:
    'Invoked by the swarm-brainstorm skill Stage 3 via Workflow({scriptPath: "workflows/swarm.workflow.js", args: {seeds, size, model, problem}}). seeds is the seeds.json array ({id, persona, constraints, problem_slice, temperature, model, ...}) -- each seed carries a per-seed "model" assigned by the orchestrator from estimate.py\'s model_sequence; size caps how many seeds get scheduled (defaults to all of them); model is now only a fallback used when a seed is missing a valid model (defaults to haiku if that fallback is also missing/invalid). problem is the full problem statement, passed through for the workflow run\'s own log trail only -- it is never forwarded into any individual agent prompt (R4: each agent sees only its own seed\'s persona, constraints, and problem_slice). Returns {ideas: [{text, persona_id, constraint_id, model}], scheduled, returned, by_model: {model: {scheduled, returned}}} as the literal tool result; the calling skill persists this verbatim to ideas.json before doing anything else with it.',
  phases: [
    { title: 'Swarm', detail: 'fan out one persona agent per seed, schema-forced to a one-or-two-sentence idea' },
  ],
}

// ==== Pure helpers (testable in isolation, without the Workflow runtime) ====
// Everything in this block reads only its own arguments -- no reference to the
// runtime-injected `args`, `agent`, `parallel`, or `log` identifiers below.
// A sibling Node test (swarm.workflow.test.js) extracts exactly this block by
// its start/end markers and evaluates it standalone, so keep it self-contained
// and keep the markers exact if you edit this file.
// ---- PURE HELPERS START ----

// R5: force exactly one or two sentences, structurally, not just by prompt
// instruction. The pattern requires 1-2 non-empty runs of "not a terminator"
// characters each closed by one of . ! ?, then only trailing whitespace to the
// end -- this rejects a third sentence, a bare fragment with no terminator,
// and any embedded newline (so multi-paragraph output fails validation too).
// Known limitation: an ellipsis ("...") or abbreviation-style multi-dot run
// inside a sentence can also fail this pattern (each "." reads as a
// terminator boundary); acceptable for a first build enforcing R5, revisit if
// real swarm output shows a high false-rejection rate from that case.
const ONE_LINER_SCHEMA = {
  type: 'object',
  required: ['idea'],
  properties: {
    idea: {
      type: 'string',
      minLength: 1,
      maxLength: 400,
      pattern: '^(?:[^.!?\\n]+[.!?]){1,2}\\s*$',
      description:
        'Exactly one or two sentences: this persona\'s single concrete brainstormed idea for its problem slice. No preamble, no explanation, no bullet list, no more than two sentences, no line breaks.',
    },
  },
}

// Config-not-law: the fleet's allowed model tiers, matching estimate.py's
// TIER_FLEETS keys. Kept as an array (not a Set) so it stays trivially
// JSON-serializable and greppable.
const KNOWN_MODELS = ['opus', 'sonnet', 'haiku']

// Precedence: seed.model (if it names a KNOWN_MODELS member, case-insensitive
// and trimmed) > fallback (validated the same way) > 'haiku'. Seeds normally
// carry a per-seed "model" assigned by the orchestrator from estimate.py's
// model_sequence; fallback is the workflow's own args.model, now used only
// when a seed lacks a valid model of its own.
function normalizeModel(value) {
  const s = typeof value === 'string' ? value.trim().toLowerCase() : ''
  return KNOWN_MODELS.includes(s) ? s : null
}

function resolveModel(seed, fallback) {
  return normalizeModel(seed && seed.model) || normalizeModel(fallback) || 'haiku'
}

// Keep exactly `size` seeds (or all of them if size is missing/invalid).
// Never mutates the input array.
function sliceSeeds(seeds, size) {
  const list = Array.isArray(seeds) ? seeds : []
  const n = typeof size === 'number' && Number.isFinite(size) ? Math.max(0, Math.floor(size)) : list.length
  return list.slice(0, n)
}

// R4: build a prompt from ONLY this seed's persona, constraints, and problem
// slice -- deliberately never touches a full problem statement even if one
// were (incorrectly) attached to the seed object itself.
function buildPrompt(seed) {
  const persona = (seed && typeof seed.persona === 'string' && seed.persona.trim()) || 'a brainstorm participant'
  const rawConstraints = seed && seed.constraints
  const constraintList = Array.isArray(rawConstraints)
    ? rawConstraints
    : rawConstraints
      ? [String(rawConstraints)]
      : []
  const constraintText = constraintList.length ? constraintList.map(c => `- ${c}`).join('\n') : '- (none given)'
  const problemSlice = (seed && typeof seed.problem_slice === 'string' && seed.problem_slice.trim()) || ''

  return [
    `You are: ${persona}`,
    '',
    'Constraints you must obey:',
    constraintText,
    '',
    `Problem (this is the only context you get): ${problemSlice}`,
    '',
    'Respond with exactly one or two sentences: a single concrete idea from your perspective that obeys every constraint above. No preamble, no hedging, no explanation of your reasoning, no more than two sentences.',
  ].join('\n')
}

// KTD1/KTD8: provenance travels as ids, never echoed persona/constraint text.
// A seed's own `id` is the join key for both persona and constraint text in
// seeds.json (one seed == one persona + its attached constraints); honor
// explicit persona_id/constraint_id fields if a seed ever carries them
// separately, falling back to the seed's `id`, and finally to a positional
// fallback id so a malformed seed still produces traceable (if degraded)
// provenance rather than silently dropping the idea.
function resolveProvenanceIds(seed, index) {
  const fallback = `seed-${index}`
  const id = (seed && seed.id) || fallback
  const personaId = (seed && seed.persona_id) || id
  const constraintId = (seed && seed.constraint_id) || id
  return { persona_id: personaId, constraint_id: constraintId }
}

// KTD1/KTD8/R6: the shape the skill's ideas.json checkpoint pins. `scheduled`
// is how many agents were fanned out; `returned` is how many produced a
// schema-valid idea -- the gap between them is yield telemetry (schema
// rejections, rate-limit degradation) the ledger needs, not just spawn count.
// `by_model` breaks that same scheduled/returned yield down per fleet model
// (scheduled from pickedModels, returned from kept ideas' own `model`
// fields) so a mixed opus/sonnet/haiku fleet's per-model yield is visible,
// not just the aggregate.
function summarize(picked, kept, pickedModels) {
  const models = Array.isArray(pickedModels) ? pickedModels : []
  const by_model = {}
  for (const m of models) {
    if (!by_model[m]) by_model[m] = { scheduled: 0, returned: 0 }
    by_model[m].scheduled += 1
  }
  for (const idea of kept) {
    const m = idea && idea.model
    if (!m) continue
    if (!by_model[m]) by_model[m] = { scheduled: 0, returned: 0 }
    by_model[m].returned += 1
  }
  return { ideas: kept, scheduled: picked.length, returned: kept.length, by_model }
}
// ---- PURE HELPERS END ----

// ==== Runtime-dependent fan-out (needs the Workflow runtime's injected
// `args`, `agent`, `parallel`, `log`) ====

// Observed in the live smoke test (U4/U10 runbook): some callers of
// Workflow(...) deliver `args` as a JSON-encoded string rather than an
// already-parsed object, even though the tool's own contract says callers
// should pass a structured value. Normalize defensively rather than trusting
// the caller -- this costs nothing when args already arrives parsed.
const parsedArgs = typeof args === 'string' ? JSON.parse(args) : args

if (!parsedArgs || !Array.isArray(parsedArgs.seeds)) {
  throw new Error(
    'swarm.workflow.js requires args: {seeds: Array<{id, persona, constraints, problem_slice}>, size?, model?, problem?}',
  )
}

const picked = sliceSeeds(parsedArgs.seeds, parsedArgs.size)
const pickedModels = picked.map(seed => resolveModel(seed, parsedArgs.model))
const problemLen = typeof parsedArgs.problem === 'string' ? parsedArgs.problem.length : 0

log(
  `swarm: scheduling ${picked.length} of ${parsedArgs.seeds.length} seed(s) across a mixed fleet ` +
    `(${pickedModels.join(', ') || 'none'}). ` +
    `Full problem statement (${problemLen} chars) received but intentionally NOT forwarded to any agent prompt (R4) -- ` +
    `each agent sees only its own seed's problem_slice.`,
)

const ideas = await parallel(
  picked.map((seed, i) => () =>
    agent(buildPrompt(seed), {
      label: `swarm:${(seed && seed.id) || i}`,
      phase: 'Swarm',
      model: pickedModels[i],
      effort: 'low',
      schema: ONE_LINER_SCHEMA,
    }).then(result => {
      const text = result && typeof result.idea === 'string' ? result.idea.trim() : ''
      if (!text) return null
      return { text, ...resolveProvenanceIds(seed, i), model: pickedModels[i] }
    }),
  ),
)

const kept = ideas.filter(Boolean)
log(`swarm: ${kept.length}/${picked.length} agent(s) returned a schema-valid idea`)

return summarize(picked, kept, pickedModels)
