// Pure-function tests for swarm.workflow.js, runnable standalone:
//   node .claude/skills/swarm-brainstorm/workflows/swarm.workflow.test.js
//
// swarm.workflow.js is NOT a normal importable ES module: past the `export
// const meta = {...}` block it is written as a Workflow-runtime function
// body (bare `args`/`agent`/`parallel`/`log` identifiers injected by the
// runtime, plus a top-level `return`), matching the shape of this repo's
// other shipped dynamic Workflow scripts. That body cannot be `import`ed or
// `require`d directly in plain Node.
//
// To test the *actual* pure helpers (ONE_LINER_SCHEMA, sliceSeeds,
// buildPrompt, resolveProvenanceIds, summarize) without a mock runtime, this
// file extracts the source between the `PURE HELPERS START` / `PURE HELPERS
// END` markers in swarm.workflow.js and evaluates just that slice. This
// tests the real, shipped code -- not a hand-copied duplicate that could
// drift out of sync.
//
// This repo has no JS test framework configured, so these use Node's
// built-in `node:test` + `node:assert/strict` (Node >= 18), which need no
// install step.

import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import test from 'node:test'
import assert from 'node:assert/strict'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const workflowPath = path.join(__dirname, 'swarm.workflow.js')
const source = readFileSync(workflowPath, 'utf8')

const START_MARKER = '// ---- PURE HELPERS START ----'
const END_MARKER = '// ---- PURE HELPERS END ----'
const startIdx = source.indexOf(START_MARKER)
const endIdx = source.indexOf(END_MARKER)
if (startIdx === -1 || endIdx === -1 || endIdx <= startIdx) {
  throw new Error(
    `Could not locate pure-helpers block in ${workflowPath} -- expected markers ${JSON.stringify(START_MARKER)} / ${JSON.stringify(END_MARKER)}. Did the markers get renamed or removed?`,
  )
}
const helperSource = source.slice(startIdx, endIdx)

// Evaluate the extracted block in a plain function body and hand back its
// top-level const/function bindings. No `args`/`agent`/`parallel`/`log` are
// referenced anywhere in this slice, by construction of the marker block.
const loadHelpers = new Function(
  `${helperSource}\nreturn { ONE_LINER_SCHEMA, KNOWN_MODELS, resolveModel, sliceSeeds, buildPrompt, resolveProvenanceIds, summarize };`,
)
const { ONE_LINER_SCHEMA, KNOWN_MODELS, resolveModel, sliceSeeds, buildPrompt, resolveProvenanceIds, summarize } =
  loadHelpers()

const IDEA_PATTERN = new RegExp(ONE_LINER_SCHEMA.properties.idea.pattern)

const SAMPLE_SEEDS = [
  {
    id: 'p01',
    persona: 'A grumpy pirate accountant obsessed with amortization schedules',
    constraints: ['no adjectives', 'budget: $5 total'],
    problem_slice: 'How might we make new-hire onboarding less confusing in week one?',
    temperature: 0.9,
  },
  {
    id: 'p02',
    persona: 'A caffeinated toddler who just discovered spreadsheets',
    constraints: ['max 10 words', 'must mention a crayon'],
    problem_slice: 'How might we make onboarding paperwork feel less like paperwork?',
    temperature: 1.1,
  },
  {
    id: 'p03',
    persona: 'A stoic lighthouse keeper who distrusts new technology',
    constraints: ['no exclamation marks', 'must reference the weather'],
    problem_slice: 'How might we make onboarding survive a slow internet connection?',
    temperature: 0.7,
  },
]

// ---- Test scenario 1: args parsing / provenance preservation ----

test('sliceSeeds: size smaller than seeds.length schedules exactly `size` seeds, in order', () => {
  const picked = sliceSeeds(SAMPLE_SEEDS, 2)
  assert.equal(picked.length, 2)
  assert.equal(picked[0].id, 'p01')
  assert.equal(picked[1].id, 'p02')
})

test('sliceSeeds: does not mutate the input array', () => {
  const copy = SAMPLE_SEEDS.slice()
  sliceSeeds(SAMPLE_SEEDS, 1)
  assert.deepEqual(SAMPLE_SEEDS, copy)
})

test('sliceSeeds: missing/invalid size falls back to scheduling every seed', () => {
  assert.equal(sliceSeeds(SAMPLE_SEEDS, undefined).length, SAMPLE_SEEDS.length)
  assert.equal(sliceSeeds(SAMPLE_SEEDS, NaN).length, SAMPLE_SEEDS.length)
  assert.equal(sliceSeeds(SAMPLE_SEEDS, -5).length, 0)
})

test('sliceSeeds: non-array seeds input degrades to an empty schedule, not a throw', () => {
  assert.deepEqual(sliceSeeds(undefined, 5), [])
  assert.deepEqual(sliceSeeds(null, 5), [])
})

test('resolveProvenanceIds: preserves the seed id as both persona_id and constraint_id by default', () => {
  const ids = resolveProvenanceIds(SAMPLE_SEEDS[0], 0)
  assert.deepEqual(ids, { persona_id: 'p01', constraint_id: 'p01' })
})

test('resolveProvenanceIds: honors explicit persona_id/constraint_id fields when a seed carries them', () => {
  const seed = { id: 'p04', persona_id: 'persona-x', constraint_id: 'constraint-y' }
  const ids = resolveProvenanceIds(seed, 3)
  assert.deepEqual(ids, { persona_id: 'persona-x', constraint_id: 'constraint-y' })
})

test('resolveProvenanceIds: falls back to a positional id for a malformed/missing seed rather than losing provenance', () => {
  const ids = resolveProvenanceIds(null, 7)
  assert.deepEqual(ids, { persona_id: 'seed-7', constraint_id: 'seed-7' })
})

test('end-to-end scheduling: picking 2 of 3 seeds preserves each idea\'s provenance id', () => {
  const picked = sliceSeeds(SAMPLE_SEEDS, 2)
  const simulatedIdeas = picked.map((seed, i) => ({
    text: `idea from ${seed.id}.`,
    ...resolveProvenanceIds(seed, i),
  }))
  assert.equal(simulatedIdeas.length, 2)
  assert.equal(simulatedIdeas[0].persona_id, 'p01')
  assert.equal(simulatedIdeas[0].constraint_id, 'p01')
  assert.equal(simulatedIdeas[1].persona_id, 'p02')
  assert.equal(simulatedIdeas[1].constraint_id, 'p02')
})

// ---- Test scenario 2: schema shape enforces R5 (one-or-two-sentence output) ----

test('ONE_LINER_SCHEMA pattern: accepts a single sentence', () => {
  assert.match('Give every new hire a scavenger hunt instead of a slide deck.', IDEA_PATTERN)
})

test('ONE_LINER_SCHEMA pattern: accepts exactly two sentences', () => {
  assert.match(
    'Give every new hire a scavenger hunt instead of a slide deck. Reward finishers with a crayon.',
    IDEA_PATTERN,
  )
})

test('ONE_LINER_SCHEMA pattern: rejects three or more sentences', () => {
  assert.doesNotMatch(
    'First idea here. Second idea here. Third idea here.',
    IDEA_PATTERN,
  )
})

test('ONE_LINER_SCHEMA pattern: rejects multi-paragraph output', () => {
  const multiParagraph = 'First paragraph with an idea.\n\nSecond paragraph elaborating further with more words.'
  assert.doesNotMatch(multiParagraph, IDEA_PATTERN)
})

test('ONE_LINER_SCHEMA pattern: rejects a bare fragment with no terminating punctuation', () => {
  assert.doesNotMatch('an idea with no ending punctuation', IDEA_PATTERN)
})

test('ONE_LINER_SCHEMA: maxLength enforces a hard cap on top of the sentence-count pattern', () => {
  assert.equal(ONE_LINER_SCHEMA.properties.idea.maxLength, 400)
  const tooLong = ('a'.repeat(401)) + '.'
  assert.ok(tooLong.length > ONE_LINER_SCHEMA.properties.idea.maxLength)
})

test('ONE_LINER_SCHEMA: idea is required', () => {
  assert.deepEqual(ONE_LINER_SCHEMA.required, ['idea'])
})

// ---- Test scenario 3: prompt isolation (R4) ----

test('buildPrompt: includes persona, constraints, and problem_slice', () => {
  const prompt = buildPrompt(SAMPLE_SEEDS[0])
  assert.match(prompt, /grumpy pirate accountant/)
  assert.match(prompt, /no adjectives/)
  assert.match(prompt, /budget: \$5 total/)
  assert.match(prompt, /How might we make new-hire onboarding less confusing in week one\?/)
})

test('buildPrompt: does NOT leak a full problem-statement red herring attached to the seed', () => {
  const fullBackstory =
    'FULL BACKSTORY: this company has 4000 employees across 12 offices and a legacy HR system built in 2004 that nobody understands anymore, and the onboarding process has been broken since a 2019 acquisition merged two completely different HR stacks together.'
  const seedWithRedHerring = {
    ...SAMPLE_SEEDS[0],
    // Red herring: a full problem statement smuggled onto the seed under a
    // plausible-looking field name. buildPrompt must ignore it and use only
    // problem_slice.
    problem: fullBackstory,
    problem_statement: fullBackstory,
  }
  const prompt = buildPrompt(seedWithRedHerring)
  assert.match(prompt, /How might we make new-hire onboarding less confusing in week one\?/)
  assert.doesNotMatch(prompt, /FULL BACKSTORY/)
  assert.doesNotMatch(prompt, /2004/)
  assert.doesNotMatch(prompt, /2019 acquisition/)
})

test('buildPrompt: degrades gracefully on a missing/malformed seed instead of throwing', () => {
  assert.doesNotThrow(() => buildPrompt({}))
  assert.doesNotThrow(() => buildPrompt(null))
  const prompt = buildPrompt(null)
  assert.match(prompt, /a brainstorm participant/)
})

// ---- Test scenario 4: yield reporting ----

test('summarize: returns {ideas, scheduled, returned, by_model} with returned <= scheduled', () => {
  const picked = [{ id: 'p01' }, { id: 'p02' }, { id: 'p03' }]
  const kept = [{ text: 'idea one.', persona_id: 'p01', constraint_id: 'p01', model: 'haiku' }] // simulate 2 schema rejections
  const pickedModels = ['haiku', 'haiku', 'haiku']
  const result = summarize(picked, kept, pickedModels)
  assert.deepEqual(result, {
    ideas: kept,
    scheduled: 3,
    returned: 1,
    by_model: { haiku: { scheduled: 3, returned: 1 } },
  })
  assert.ok(result.returned <= result.scheduled)
})

test('summarize: full yield reports scheduled === returned', () => {
  const picked = [{ id: 'p01' }, { id: 'p02' }]
  const kept = [
    { text: 'idea one.', persona_id: 'p01', constraint_id: 'p01', model: 'sonnet' },
    { text: 'idea two.', persona_id: 'p02', constraint_id: 'p02', model: 'sonnet' },
  ]
  const result = summarize(picked, kept, ['sonnet', 'sonnet'])
  assert.equal(result.scheduled, 2)
  assert.equal(result.returned, 2)
})

test('summarize: zero scheduled (empty seed list) reports zero/zero, not an error', () => {
  const result = summarize([], [], [])
  assert.deepEqual(result, { ideas: [], scheduled: 0, returned: 0, by_model: {} })
})

// ---- Test scenario 5: resolveModel precedence and KNOWN_MODELS ----

test('KNOWN_MODELS: lists exactly opus, sonnet, haiku', () => {
  assert.deepEqual(KNOWN_MODELS, ['opus', 'sonnet', 'haiku'])
})

test('resolveModel: seed.model wins when it is a known model', () => {
  assert.equal(resolveModel({ model: 'opus' }, 'sonnet'), 'opus')
})

test('resolveModel: falls back to args.model when seed.model is missing', () => {
  assert.equal(resolveModel({}, 'sonnet'), 'sonnet')
  assert.equal(resolveModel(null, 'opus'), 'opus')
})

test('resolveModel: falls back to haiku when both seed.model and fallback are missing/invalid', () => {
  assert.equal(resolveModel({}, undefined), 'haiku')
  assert.equal(resolveModel(null, null), 'haiku')
})

test('resolveModel: an unknown seed.model is ignored in favor of a valid fallback', () => {
  assert.equal(resolveModel({ model: 'gpt-5' }, 'sonnet'), 'sonnet')
})

test('resolveModel: an unknown seed.model and unknown fallback both fall through to haiku', () => {
  assert.equal(resolveModel({ model: 'gpt-5' }, 'gpt-5'), 'haiku')
})

test('resolveModel: seed.model is tolerant of case and surrounding whitespace', () => {
  assert.equal(resolveModel({ model: '  OPUS  ' }, 'haiku'), 'opus')
  assert.equal(resolveModel({ model: 'Sonnet' }, 'haiku'), 'sonnet')
})

test('resolveModel: fallback is tolerant of case and surrounding whitespace', () => {
  assert.equal(resolveModel({}, ' Opus '), 'opus')
})

test('resolveModel: non-string seed.model/fallback values are treated as absent, not thrown', () => {
  assert.doesNotThrow(() => resolveModel({ model: 42 }, 42))
  assert.equal(resolveModel({ model: 42 }, 42), 'haiku')
})

// ---- Test scenario 6: end-to-end model threading ----

test('end-to-end: each returned idea carries the model it was scheduled with', () => {
  const seeds = [
    { id: 'p01', model: 'opus' },
    { id: 'p02', model: 'bogus' },
    { id: 'p03' },
  ]
  const picked = sliceSeeds(seeds, 3)
  const pickedModels = picked.map(seed => resolveModel(seed, 'sonnet'))
  assert.deepEqual(pickedModels, ['opus', 'sonnet', 'sonnet'])

  const simulatedIdeas = picked.map((seed, i) => ({
    text: `idea from ${seed.id}.`,
    ...resolveProvenanceIds(seed, i),
    model: pickedModels[i],
  }))
  assert.equal(simulatedIdeas[0].model, 'opus')
  assert.equal(simulatedIdeas[1].model, 'sonnet')
  assert.equal(simulatedIdeas[2].model, 'sonnet')

  const result = summarize(picked, simulatedIdeas, pickedModels)
  assert.deepEqual(result.by_model, {
    opus: { scheduled: 1, returned: 1 },
    sonnet: { scheduled: 2, returned: 2 },
  })
})

test('summarize by_model: a model with zero returned ideas still reports its scheduled count', () => {
  const picked = [{ id: 'p01' }, { id: 'p02' }]
  const pickedModels = ['opus', 'opus']
  const kept = [] // both agents failed schema validation
  const result = summarize(picked, kept, pickedModels)
  assert.deepEqual(result.by_model, { opus: { scheduled: 2, returned: 0 } })
})

test('summarize by_model: a model that was never scheduled is absent from by_model', () => {
  const picked = [{ id: 'p01' }]
  const pickedModels = ['haiku']
  const kept = [{ text: 'idea.', persona_id: 'p01', constraint_id: 'p01', model: 'haiku' }]
  const result = summarize(picked, kept, pickedModels)
  assert.ok(!('opus' in result.by_model))
  assert.ok(!('sonnet' in result.by_model))
})
