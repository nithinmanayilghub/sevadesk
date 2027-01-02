// Collect saved eval chats into one file (records.json) for the review app.
//   node evals/review/build_records.mjs <folder with downloaded nightly runs> [out file]
// The folder holds <run id>/golden.json (from `gh run download <run id> -n eval-full-result`).
// The pass/fail checks and the expected answers are left out ON PURPOSE: a reviewer who sees
// them looks only for the mistakes that we already check.
import { existsSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const EVALS = join(HERE, '..')
const PROMPT = 'reply.v10' // the prompt in use: older chats show mistakes that may be fixed
const SAMPLE_RANDOM = 8
const SAMPLE_TOTAL = 20
const SEED = 20270102 // the same seed gives the same sample

const runsDir = process.argv[2]
const out = process.argv[3] ?? join(HERE, 'records.json')
const readJson = (path) => JSON.parse(readFileSync(path, 'utf8'))

const cards = {}
const goldenDir = join(EVALS, 'datasets', 'golden')
for (const file of readdirSync(goldenDir).filter((f) => f.endsWith('.json'))) {
  const card = readJson(join(goldenDir, file))
  cards[card.id] = card
}

// Newest first. The two local runs are from the current code; the nightly runs are from before
// the fix for doubled text (PR #153).
const runs = [
  { id: 'local', label: 'Local full run', current: true, path: join(EVALS, 'results', 'golden.json') },
  { id: 'smoke', label: 'Local smoke run', current: true, path: join(EVALS, 'results', 'golden_smoke.json') },
]
if (runsDir && existsSync(runsDir)) {
  for (const id of readdirSync(runsDir).sort().reverse()) {
    const path = join(runsDir, id, 'golden.json')
    if (existsSync(path)) runs.push({ id, label: `Nightly run ${id}`, current: false, path })
  }
}

const byChat = new Map() // the same case with the same chat is one record
for (const run of runs) {
  if (!existsSync(run.path)) continue
  const data = readJson(run.path)
  if (data.prompt_version !== PROMPT) continue
  for (const [key, outcome] of Object.entries(data.cases)) {
    const [caseId, play] = key.split('#')
    const card = cards[caseId]
    if (!card || !outcome.chat?.length) continue
    const same = `${caseId}|${outcome.result}|${JSON.stringify(outcome.chat)}`
    if (byChat.has(same)) {
      byChat.get(same).seen += 1
      continue
    }
    // missed_taps counts places in the case's conversation; find the matching Customer Message.
    const sent = card.conversation.map((m, position) => ({ ...m, position })).filter((m) => m.role === 'customer')
    let nth = 0
    const turns = outcome.chat.map(([role, text]) => {
      if (role !== 'customer') return { role, text }
      const source = sent[nth++]
      const tap = source?.tap ? (outcome.missed_taps.includes(source.position) ? 'missed' : 'tapped') : null
      return { role, text, tap }
    })
    byChat.set(same, {
      id: `${run.id}.${caseId}${play ? `.${play}` : ''}`,
      caseId,
      run: run.label,
      runDate: statSync(run.path).mtime.toISOString().slice(0, 10),
      current: run.current,
      business: card.business,
      scenario: card.scenario,
      language: card.language,
      result: outcome.result,
      missedTap: turns.some((t) => t.tap === 'missed'),
      seen: 1,
      turns,
    })
  }
}
const records = [...byChat.values()]

// --- The first sample: random chats, then chats that add something new. One per case. ---
let state = SEED
const random = () => {
  // mulberry32: a tiny random generator with a fixed seed
  state = (state + 0x6d2b79f5) | 0
  let t = Math.imul(state ^ (state >>> 15), 1 | state)
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296
}
const pool = records.filter((r) => r.current).map((r) => ({ r, order: random() }))
pool.sort((a, b) => a.order - b.order)
const sample = []
const take = (record, why) => sample.push({ id: record.id, why })
const taken = (record) => sample.some((s) => records.find((r) => r.id === s.id).caseId === record.caseId)
for (const { r } of pool) if (sample.length < SAMPLE_RANDOM && !taken(r)) take(r, 'random')
const slices = (r) => [
  `scenario ${r.scenario}`,
  `language ${r.language}`,
  `${r.scenario} in ${r.language}`,
  `result ${r.result}`,
  `business ${r.business}`,
  ...(r.missedTap ? [`missing button: ${r.caseId}`] : []),
  ...(r.turns.length >= 9 ? ['long chat'] : []),
]
while (sample.length < SAMPLE_TOTAL) {
  const have = new Set(sample.flatMap((s) => slices(records.find((r) => r.id === s.id))))
  const best = pool
    .filter(({ r }) => !taken(r))
    .map(({ r }) => ({ r, fresh: slices(r).filter((s) => !have.has(s)) }))
    .sort((a, b) => b.fresh.length - a.fresh.length)[0]
  if (!best) break
  take(best.r, best.fresh.at(-1) ?? 'more variety')
}

writeFileSync(out, JSON.stringify({ prompt: PROMPT, sample, records }, null, 1))
console.log(`${records.length} different chats (${pool.length} from the current code), sample ${sample.length}`)
