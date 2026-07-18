export const meta = {
  name: 'swarm-brainstorm-council',
  description:
    'Two-round, 3-councilor deliberation over a fixed set of candidate strategies: round 1 is three independent parallel agents each nominating a ranked top-3 (novelty + feasibility) with arguments; round 2 shows every councilor all round-1 nominations/arguments verbatim and asks for a final ranked ballot. Candidate ids are schema-enum-constrained so a hallucinated id is structurally impossible. Returns {round1, round2, abstentions} for the calling skill to persist into council.json and hand to council.py\'s deterministic Borda tally -- this workflow itself does no tallying.',
  whenToUse:
    'Invoked by the swarm-brainstorm skill\'s Council stage via Workflow({scriptPath: "workflows/council.workflow.js", args: {candidates, problem}}). candidates is council.json\'s candidate list ({id, kind: "baseline"|"outlier"|"strategy", title, text, models?, agent_count?, rank_score?} -- B*/O*/S* stable ids). problem is the full problem statement, shown to every councilor (unlike swarm.workflow.js\'s per-seed isolation, council judgment needs the whole problem to weigh novelty/feasibility). All three councilor agents in both rounds omit the `model` key entirely so they inherit the calling conversation\'s active model (coordinator roles run on the active model, not a pinned tier) -- do not add a `model:` key to any agent() call in this file. The calling skill spends the council ledger stage (n=6) BEFORE calling this Workflow, and skips the call entirely on denial or blob-retry-exhaustion runs.',
  phases: [
    {
      title: 'Council Round 1',
      detail: 'three independent councilors each nominate a ranked top-3 candidate list by novelty + feasibility, with a sharp argument per nomination',
    },
    {
      title: 'Council Round 2',
      detail: 'three councilors see every round-1 nomination and argument verbatim, then cast a final ranked ballot',
    },
  ],
}

// ==== Pure helpers (testable in isolation, without the Workflow runtime) ====
// Everything in this block reads only its own arguments -- no reference to the
// runtime-injected `args`, `agent`, `parallel`, or `log` identifiers below.
// A sibling Node test (council.workflow.test.js) extracts exactly this block
// by its start/end markers and evaluates it standalone, so keep it
// self-contained and keep the markers exact if you edit this file.
// ---- PURE HELPERS START ----

// Compact provenance-stats suffix for one candidate's digest line, e.g.
// "(baseline; models: haiku×3, sonnet×2; agents: 5; rank_score: 0.82)".
// Accepts `models` as either a {model: count} dict (the shape council.json's
// candidates carry) or a plain array of model names, for robustness against
// either shape upstream. Returns null (no stats emitted) when nothing usable
// is present, so a bare candidate still renders a clean digest line.
function _formatModelStats(candidate) {
  const models = candidate && candidate.models
  if (models && typeof models === 'object' && !Array.isArray(models)) {
    const parts = Object.keys(models)
      .sort()
      .map(m => `${m}×${models[m]}`)
    if (parts.length) return parts.join(', ')
    return null
  }
  if (Array.isArray(models) && models.length) {
    return models.join(', ')
  }
  return null
}

// Compact numbered digest of every candidate, including provenance stats, so
// both rounds' prompts (and the human reading the transcript) see the same
// fixed reference list. Order is the input order -- this digest does not
// re-rank anything; ranking is exclusively the councilors' job.
function buildCandidateDigest(candidates) {
  const list = Array.isArray(candidates) ? candidates : []
  return list
    .map((c, i) => {
      const id = (c && c.id) || `candidate-${i + 1}`
      const kind = (c && typeof c.kind === 'string' && c.kind.trim()) || 'unknown'
      const title = (c && typeof c.title === 'string' && c.title.trim()) || '(untitled)'
      const text = (c && typeof c.text === 'string' && c.text.trim()) || '(no text given)'
      const stats = []
      const modelStats = _formatModelStats(c)
      if (modelStats) stats.push(`models: ${modelStats}`)
      if (c && typeof c.agent_count === 'number' && Number.isFinite(c.agent_count)) {
        stats.push(`agents: ${c.agent_count}`)
      }
      if (c && typeof c.rank_score === 'number' && Number.isFinite(c.rank_score)) {
        stats.push(`rank_score: ${c.rank_score.toFixed(2)}`)
      }
      const statsSuffix = stats.length ? `; ${stats.join('; ')}` : ''
      return `${i + 1}. [${id}] ${title} -- ${text} (${kind}${statsSuffix})`
    })
    .join('\n')
}

// Round-1 nomination schema: array order IS the ranking (best first). The
// `id` enum is built from the live candidate id list, so a hallucinated id
// is a schema violation, not something downstream code has to catch.
function buildNominationSchema(ids) {
  const list = Array.isArray(ids) ? ids : []
  return {
    type: 'object',
    required: ['nominations'],
    properties: {
      nominations: {
        type: 'array',
        minItems: 3,
        maxItems: 3,
        items: {
          type: 'object',
          required: ['id', 'argument'],
          properties: {
            id: { type: 'string', enum: list },
            argument: {
              type: 'string',
              minLength: 1,
              maxLength: 500,
              description: 'A sharp, specific argument for why this candidate belongs at this rank.',
            },
          },
        },
        description:
          'Ranked top-3 nominations, best first -- array order is the ranking, not a separate rank field.',
      },
    },
  }
}

// Round-2 ballot schema: exactly 3 distinct enum-constrained ids plus a
// justification. `uniqueItems` structurally forbids a councilor from voting
// for the same candidate twice to pad their ballot.
function buildBallotSchema(ids) {
  const list = Array.isArray(ids) ? ids : []
  return {
    type: 'object',
    required: ['ballot', 'justification'],
    properties: {
      ballot: {
        type: 'array',
        minItems: 3,
        maxItems: 3,
        uniqueItems: true,
        items: { type: 'string', enum: list },
        description: 'Final ranked top-3 ballot, best first -- 3 distinct candidate ids.',
      },
      justification: {
        type: 'string',
        minLength: 1,
        maxLength: 700,
        description: 'How the other councilors\' round-1 arguments did or did not change your final ballot.',
      },
    },
  }
}

function buildRound1Prompt(digest, problem, councilorName) {
  const name = (typeof councilorName === 'string' && councilorName.trim()) || 'a councilor'
  const problemText = (typeof problem === 'string' && problem.trim()) || '(no problem statement given)'
  return [
    `You are ${name}, one of three independent judges on a council evaluating a fixed set of candidate strategies.`,
    '',
    `Problem: ${problemText}`,
    '',
    'Candidates under consideration (reference these ids only -- never invent one):',
    digest || '(no candidates)',
    '',
    'Judge every candidate independently on exactly two axes: NOVELTY (how far it departs from the obvious, conventional answer) and FEASIBILITY (whether a real version of it could actually be attempted). Do not judge on tone, comfort, or politeness.',
    '',
    'Nominate your ranked top 3 candidates, best first, each with a sharp, specific argument for why it belongs at that rank. This is your independent read -- you have not seen any other councilor\'s opinion yet.',
  ].join('\n')
}

// Render every councilor's round-1 nominations/arguments verbatim, in a
// stable order, for embedding into round 2's prompt. Tolerates a null/absent
// nomination list for an abstained councilor without dropping that
// councilor's row -- readers need to see who abstained, not just who voted.
function _formatRound1Nominations(round1Results) {
  const list = Array.isArray(round1Results) ? round1Results : []
  if (!list.length) return '(no round-1 nominations available)'
  return list
    .map(entry => {
      const councilor = (entry && entry.councilor) || 'a councilor'
      const nominations = entry && Array.isArray(entry.nominations) ? entry.nominations : []
      if (!nominations.length) return `${councilor}: abstained (no valid round-1 nomination).`
      const lines = nominations.map((nom, i) => {
        const id = (nom && nom.id) || '(unknown id)'
        const argument = (nom && typeof nom.argument === 'string' && nom.argument.trim()) || '(no argument given)'
        return `  ${i + 1}. ${id} -- ${argument}`
      })
      return `${councilor}:\n${lines.join('\n')}`
    })
    .join('\n')
}

function buildRound2Prompt(digest, problem, councilorName, round1Results) {
  const name = (typeof councilorName === 'string' && councilorName.trim()) || 'a councilor'
  const problemText = (typeof problem === 'string' && problem.trim()) || '(no problem statement given)'
  return [
    `You are ${name}, one of three independent judges on a council evaluating a fixed set of candidate strategies.`,
    '',
    `Problem: ${problemText}`,
    '',
    'Candidates under consideration (reference these ids only -- never invent one):',
    digest || '(no candidates)',
    '',
    'Every councilor, including you, already cast an independent round-1 nomination. Here is everyone\'s round-1 nominations and arguments, verbatim:',
    _formatRound1Nominations(round1Results),
    '',
    'Weigh the other councilors\' arguments against your own round-1 read. You may be persuaded to change your mind, or you may hold your ground -- either is fine -- but engage with what was actually argued rather than restating your round-1 ballot unconsidered.',
    '',
    'Cast your final ballot: exactly 3 distinct candidate ids, ranked best first, plus a justification explaining how the other arguments did or did not move you.',
  ].join('\n')
}

// Assemble the workflow's final return shape from each round's raw
// per-councilor results, tolerating a null/missing entry or a null/missing
// nominations|ballot field anywhere (a skipped or errored councilor is
// recorded as an abstention, never a crash). `abstentions` collects every
// councilor name that failed to produce a valid result in EITHER round --
// deduplicated, since a councilor who abstains in both rounds should only
// appear once.
function normalizeCouncilResult(round1, round2) {
  const r1 = Array.isArray(round1) ? round1 : []
  const r2 = Array.isArray(round2) ? round2 : []
  const abstentions = []
  const seenAbstentions = new Set()
  const markAbstained = name => {
    const label = (typeof name === 'string' && name.trim()) || 'unknown'
    if (!seenAbstentions.has(label)) {
      seenAbstentions.add(label)
      abstentions.push(label)
    }
  }

  const round1Out = r1.map((entry, i) => {
    const councilor = (entry && entry.councilor) || `c${i + 1}`
    const nominations = entry && Array.isArray(entry.nominations) ? entry.nominations : null
    if (!nominations) markAbstained(councilor)
    return { councilor, nominations: nominations || [] }
  })

  const round2Out = r2.map((entry, i) => {
    const councilor = (entry && entry.councilor) || `c${i + 1}`
    const ballot = entry && Array.isArray(entry.ballot) ? entry.ballot : null
    const justification = (entry && typeof entry.justification === 'string' && entry.justification) || ''
    if (!ballot) markAbstained(councilor)
    return { councilor, ballot: ballot || [], justification }
  })

  return { round1: round1Out, round2: round2Out, abstentions }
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

if (!parsedArgs || !Array.isArray(parsedArgs.candidates)) {
  throw new Error(
    'council.workflow.js requires args: {candidates: Array<{id, kind, title, text, models?, agent_count?, rank_score?}>, problem}',
  )
}

const candidates = parsedArgs.candidates
const ids = candidates.map((c, i) => (c && c.id) || `candidate-${i + 1}`)
const problem = typeof parsedArgs.problem === 'string' ? parsedArgs.problem : ''
const digest = buildCandidateDigest(candidates)
const nominationSchema = buildNominationSchema(ids)
const ballotSchema = buildBallotSchema(ids)

// Fixed 3-councilor roster. Coordinator roles (this whole workflow) run on
// the session's active model -- every agent() call below deliberately omits
// `model` so it inherits that model rather than pinning haiku/opus/etc.
const COUNCILORS = ['c1', 'c2', 'c3']

log(
  `council: round 1 -- ${COUNCILORS.length} councilor(s) independently nominating a ranked top-3 from ` +
    `${candidates.length} candidate(s), judging novelty + feasibility only. Councilor agents omit \`model\` ` +
    `and inherit the session's active model.`,
)

const round1 = await parallel(
  COUNCILORS.map(name => () =>
    agent(buildRound1Prompt(digest, problem, name), {
      label: `council:r1:${name}`,
      phase: 'Council Round 1',
      effort: 'high',
      schema: nominationSchema,
    }).then(result => ({
      councilor: name,
      nominations: result && Array.isArray(result.nominations) ? result.nominations : null,
    })),
  ),
)

const round1Yielded = round1.filter(r => r && r.nominations).length
log(`council: round 1 complete -- ${round1Yielded}/${COUNCILORS.length} councilor(s) returned a valid nomination`)

log(
  'council: round 2 -- each councilor is shown every round-1 nomination and argument verbatim, then casts a final ranked ballot.',
)

const round2 = await parallel(
  COUNCILORS.map(name => () =>
    agent(buildRound2Prompt(digest, problem, name, round1), {
      label: `council:r2:${name}`,
      phase: 'Council Round 2',
      effort: 'high',
      schema: ballotSchema,
    }).then(result => ({
      councilor: name,
      ballot: result && Array.isArray(result.ballot) ? result.ballot : null,
      justification: result && typeof result.justification === 'string' ? result.justification : null,
    })),
  ),
)

const round2Yielded = round2.filter(r => r && r.ballot).length
log(`council: round 2 complete -- ${round2Yielded}/${COUNCILORS.length} councilor(s) returned a valid ballot`)

return normalizeCouncilResult(round1, round2)
