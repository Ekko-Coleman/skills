// Pure-function tests for council.workflow.js, runnable standalone:
//   node .claude/skills/swarm-brainstorm/workflows/council.workflow.test.js
//
// council.workflow.js is NOT a normal importable ES module: past the `export
// const meta = {...}` block it is written as a Workflow-runtime function
// body (bare `args`/`agent`/`parallel`/`log` identifiers injected by the
// runtime, plus a top-level `return`), matching the shape of this repo's
// other shipped dynamic Workflow scripts (see swarm.workflow.js /
// swarm.workflow.test.js, whose conventions this file mirrors exactly).
// That body cannot be `import`ed or `require`d directly in plain Node.
//
// To test the *actual* pure helpers (buildCandidateDigest,
// buildNominationSchema, buildBallotSchema, buildRound1Prompt,
// buildRound2Prompt, normalizeCouncilResult) without a mock runtime, this
// file extracts the source between the `PURE HELPERS START` / `PURE HELPERS
// END` markers in council.workflow.js and evaluates just that slice. This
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
const workflowPath = path.join(__dirname, 'council.workflow.js')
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
  `${helperSource}\nreturn { buildCandidateDigest, buildNominationSchema, buildBallotSchema, buildRound1Prompt, buildRound2Prompt, normalizeCouncilResult };`,
)
const {
  buildCandidateDigest,
  buildNominationSchema,
  buildBallotSchema,
  buildRound1Prompt,
  buildRound2Prompt,
  normalizeCouncilResult,
} = loadHelpers()

// Also assert the file never re-introduces a pinned `model:` key on a
// councilor agent() call -- coordinator roles must inherit the active
// session model, per the plan's frozen contract. Scoped to the
// runtime-dependent section (after PURE HELPERS END) so prose in the `meta`
// block or helper comments that merely *talks about* `model:` (backtick-
// quoted, no real object-key usage) can't produce a false positive here.
test('council.workflow.js: the runtime fan-out never sets a `model:` key on an agent() call', () => {
  const runtimeSource = source.slice(endIdx)
  const agentCallCount = (runtimeSource.match(/agent\(/g) || []).length
  assert.ok(agentCallCount >= 2, 'expected to find at least the round-1 and round-2 agent() calls')
  assert.doesNotMatch(
    runtimeSource,
    /\bmodel\s*:/,
    'agent() call options in the runtime fan-out must omit `model` so councilors inherit the active session model',
  )
})

const SAMPLE_CANDIDATES = [
  {
    id: 'B1',
    kind: 'baseline',
    title: 'Batch onboarding checklist',
    text: 'Give every new hire the same paperwork checklist on day one.',
    models: { haiku: 3, sonnet: 2 },
    agent_count: 5,
    rank_score: 0.41,
  },
  {
    id: 'O1',
    kind: 'outlier',
    title: 'Scavenger hunt onboarding',
    text: 'Turn week-one paperwork into a scavenger hunt with a prize.',
    models: { haiku: 1 },
    agent_count: 1,
    rank_score: 0.82,
  },
  {
    id: 'S1',
    kind: 'strategy',
    title: 'Buddy-system rollout',
    text: 'Pair every new hire with a peer buddy for the first two weeks.',
    models: { opus: 1 },
    agent_count: 1,
    rank_score: 0.77,
  },
]

const SAMPLE_IDS = SAMPLE_CANDIDATES.map(c => c.id)

// ---- Test scenario 1: candidate digest ----

test('buildCandidateDigest: includes every candidate id, title, and text', () => {
  const digest = buildCandidateDigest(SAMPLE_CANDIDATES)
  for (const c of SAMPLE_CANDIDATES) {
    assert.match(digest, new RegExp(`\\[${c.id}\\]`))
    assert.match(digest, new RegExp(c.title))
    assert.match(digest, new RegExp(c.text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
  }
})

test('buildCandidateDigest: includes provenance stats (models, agent_count, rank_score)', () => {
  const digest = buildCandidateDigest(SAMPLE_CANDIDATES)
  assert.match(digest, /haiku×3/)
  assert.match(digest, /sonnet×2/)
  assert.match(digest, /agents: 5/)
  assert.match(digest, /rank_score: 0\.41/)
})

test('buildCandidateDigest: degrades gracefully on missing/malformed candidates', () => {
  assert.doesNotThrow(() => buildCandidateDigest(undefined))
  assert.doesNotThrow(() => buildCandidateDigest(null))
  assert.equal(buildCandidateDigest(undefined), '')
  const digest = buildCandidateDigest([null, {}])
  assert.match(digest, /candidate-1/)
  assert.match(digest, /\(untitled\)/)
})

// ---- Test scenario 2: schemas enum-constrain candidate ids ----

test('buildNominationSchema: id enum is exactly the candidate id list', () => {
  const schema = buildNominationSchema(SAMPLE_IDS)
  assert.deepEqual(schema.properties.nominations.items.properties.id.enum, SAMPLE_IDS)
})

test('buildNominationSchema: nominations array requires exactly 3 items', () => {
  const schema = buildNominationSchema(SAMPLE_IDS)
  assert.equal(schema.properties.nominations.minItems, 3)
  assert.equal(schema.properties.nominations.maxItems, 3)
  assert.deepEqual(schema.required, ['nominations'])
  assert.deepEqual(schema.properties.nominations.items.required, ['id', 'argument'])
})

test('buildNominationSchema: argument has a maxLength around 500', () => {
  const schema = buildNominationSchema(SAMPLE_IDS)
  assert.equal(schema.properties.nominations.items.properties.argument.maxLength, 500)
})

test('buildBallotSchema: id enum is exactly the candidate id list', () => {
  const schema = buildBallotSchema(SAMPLE_IDS)
  assert.deepEqual(schema.properties.ballot.items.enum, SAMPLE_IDS)
})

test('buildBallotSchema: ballot requires minItems 3, maxItems 3, and uniqueItems true', () => {
  const schema = buildBallotSchema(SAMPLE_IDS)
  assert.equal(schema.properties.ballot.minItems, 3)
  assert.equal(schema.properties.ballot.maxItems, 3)
  assert.equal(schema.properties.ballot.uniqueItems, true)
})

test('buildBallotSchema: justification has a maxLength around 700, and both fields are required', () => {
  const schema = buildBallotSchema(SAMPLE_IDS)
  assert.equal(schema.properties.justification.maxLength, 700)
  assert.deepEqual(schema.required, ['ballot', 'justification'])
})

test('buildNominationSchema/buildBallotSchema: degrade to an empty enum rather than throwing on bad input', () => {
  assert.doesNotThrow(() => buildNominationSchema(undefined))
  assert.doesNotThrow(() => buildBallotSchema(null))
  assert.deepEqual(buildNominationSchema(undefined).properties.nominations.items.properties.id.enum, [])
  assert.deepEqual(buildBallotSchema(null).properties.ballot.items.enum, [])
})

// ---- Test scenario 3: prompt content ----

test('buildRound1Prompt: contains every candidate id and the problem statement', () => {
  const problem = 'How might we make new-hire onboarding less confusing in week one?'
  const digest = buildCandidateDigest(SAMPLE_CANDIDATES)
  const prompt = buildRound1Prompt(digest, problem, 'c1')
  for (const id of SAMPLE_IDS) {
    assert.match(prompt, new RegExp(`\\[${id}\\]`))
  }
  assert.match(prompt, /How might we make new-hire onboarding less confusing in week one\?/)
  assert.match(prompt, /NOVELTY/)
  assert.match(prompt, /FEASIBILITY/)
})

test('buildRound1Prompt: names the councilor and degrades gracefully on missing input', () => {
  assert.doesNotThrow(() => buildRound1Prompt(undefined, undefined, undefined))
  const prompt = buildRound1Prompt('', '', 'c2')
  assert.match(prompt, /You are c2/)
})

test('buildRound2Prompt: contains all round-1 arguments verbatim', () => {
  const problem = 'How might we make onboarding paperwork feel less like paperwork?'
  const digest = buildCandidateDigest(SAMPLE_CANDIDATES)
  const round1Results = [
    {
      councilor: 'c1',
      nominations: [
        { id: 'O1', argument: 'The scavenger hunt argument is uniquely memorable and cheap to run.' },
        { id: 'S1', argument: 'The buddy system is the most feasible near-term change.' },
        { id: 'B1', argument: 'The checklist is safe but not novel at all.' },
      ],
    },
    {
      councilor: 'c2',
      nominations: [
        { id: 'S1', argument: 'Buddy pairing has the clearest evidence base among the three.' },
        { id: 'O1', argument: 'Scavenger hunts risk feeling gimmicky at scale.' },
        { id: 'B1', argument: 'Checklists are the conventional-wisdom baseline, correctly ranked last.' },
      ],
    },
    { councilor: 'c3', nominations: null },
  ]
  const prompt = buildRound2Prompt(digest, problem, 'c3', round1Results)
  assert.match(prompt, /The scavenger hunt argument is uniquely memorable and cheap to run\./)
  assert.match(prompt, /The buddy system is the most feasible near-term change\./)
  assert.match(prompt, /The checklist is safe but not novel at all\./)
  assert.match(prompt, /Buddy pairing has the clearest evidence base among the three\./)
  assert.match(prompt, /Scavenger hunts risk feeling gimmicky at scale\./)
  assert.match(prompt, /Checklists are the conventional-wisdom baseline, correctly ranked last\./)
  // The requesting councilor's own abstention state (if any) should not
  // crash prompt construction, and every candidate id should still appear.
  for (const id of SAMPLE_IDS) {
    assert.match(prompt, new RegExp(`\\[${id}\\]`))
  }
})

test('buildRound2Prompt: renders an explicit abstention line for a councilor with no round-1 nomination', () => {
  const digest = buildCandidateDigest(SAMPLE_CANDIDATES)
  const round1Results = [
    { councilor: 'c1', nominations: null },
    { councilor: 'c2', nominations: [] },
  ]
  const prompt = buildRound2Prompt(digest, 'a problem', 'c3', round1Results)
  assert.match(prompt, /c1: abstained \(no valid round-1 nomination\)\./)
  assert.match(prompt, /c2: abstained \(no valid round-1 nomination\)\./)
})

test('buildRound2Prompt: degrades gracefully when round1Results is missing/malformed', () => {
  assert.doesNotThrow(() => buildRound2Prompt('digest', 'problem', 'c1', undefined))
  assert.doesNotThrow(() => buildRound2Prompt('digest', 'problem', 'c1', null))
  const prompt = buildRound2Prompt('digest', 'problem', 'c1', undefined)
  assert.match(prompt, /no round-1 nominations available/)
})

// ---- Test scenario 4: normalizeCouncilResult tolerates null councilors ----

test('normalizeCouncilResult: a fully successful run has no abstentions', () => {
  const round1 = [
    { councilor: 'c1', nominations: [{ id: 'O1', argument: 'a' }, { id: 'S1', argument: 'b' }, { id: 'B1', argument: 'c' }] },
    { councilor: 'c2', nominations: [{ id: 'S1', argument: 'd' }, { id: 'O1', argument: 'e' }, { id: 'B1', argument: 'f' }] },
    { councilor: 'c3', nominations: [{ id: 'B1', argument: 'g' }, { id: 'O1', argument: 'h' }, { id: 'S1', argument: 'i' }] },
  ]
  const round2 = [
    { councilor: 'c1', ballot: ['O1', 'S1', 'B1'], justification: 'j1' },
    { councilor: 'c2', ballot: ['S1', 'O1', 'B1'], justification: 'j2' },
    { councilor: 'c3', ballot: ['B1', 'O1', 'S1'], justification: 'j3' },
  ]
  const result = normalizeCouncilResult(round1, round2)
  assert.deepEqual(result.abstentions, [])
  assert.equal(result.round1.length, 3)
  assert.equal(result.round2.length, 3)
})

test('normalizeCouncilResult: a null entry in round1 is recorded as an abstention, not a crash', () => {
  const round1 = [
    { councilor: 'c1', nominations: [{ id: 'O1', argument: 'a' }, { id: 'S1', argument: 'b' }, { id: 'B1', argument: 'c' }] },
    null,
    { councilor: 'c3', nominations: [{ id: 'B1', argument: 'g' }, { id: 'O1', argument: 'h' }, { id: 'S1', argument: 'i' }] },
  ]
  const round2 = [
    { councilor: 'c1', ballot: ['O1', 'S1', 'B1'], justification: 'j1' },
    { councilor: 'c2', ballot: null, justification: null },
    { councilor: 'c3', ballot: ['B1', 'O1', 'S1'], justification: 'j3' },
  ]
  assert.doesNotThrow(() => normalizeCouncilResult(round1, round2))
  const result = normalizeCouncilResult(round1, round2)
  assert.ok(result.abstentions.includes('c2'))
  // The null round1 entry has no councilor name to recover, so it falls back
  // to a positional placeholder rather than losing the abstention entirely.
  assert.equal(result.round1.length, 3)
  assert.deepEqual(result.round1[1].nominations, [])
})

test('normalizeCouncilResult: null nominations/ballot fields (not just null entries) are treated as abstentions', () => {
  const round1 = [{ councilor: 'c1', nominations: null }]
  const round2 = [{ councilor: 'c1', ballot: null, justification: null }]
  const result = normalizeCouncilResult(round1, round2)
  assert.deepEqual(result.round1, [{ councilor: 'c1', nominations: [] }])
  assert.deepEqual(result.round2, [{ councilor: 'c1', ballot: [], justification: '' }])
  assert.deepEqual(result.abstentions, ['c1'])
})

test('normalizeCouncilResult: a councilor abstaining in both rounds appears once in abstentions', () => {
  const round1 = [{ councilor: 'c2', nominations: null }]
  const round2 = [{ councilor: 'c2', ballot: null, justification: null }]
  const result = normalizeCouncilResult(round1, round2)
  assert.deepEqual(result.abstentions, ['c2'])
})

test('normalizeCouncilResult: completely missing/malformed round1 or round2 degrades to empty arrays, not a throw', () => {
  assert.doesNotThrow(() => normalizeCouncilResult(undefined, undefined))
  assert.doesNotThrow(() => normalizeCouncilResult(null, null))
  const result = normalizeCouncilResult(undefined, undefined)
  assert.deepEqual(result, { round1: [], round2: [], abstentions: [] })
})
