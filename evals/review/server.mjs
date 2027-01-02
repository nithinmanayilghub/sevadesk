// The review app: read saved Agent chats and write notes about what went wrong.
//   node evals/review/server.mjs            -> http://localhost:4747
//   --port 4748 --state other.json          -> a separate copy for tests
import { existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'
import { apply, emptyState } from './store.mjs'

const HERE = dirname(fileURLToPath(import.meta.url))
const { values } = parseArgs({
  options: {
    port: { type: 'string', default: '4747' },
    state: { type: 'string', default: join(HERE, 'notes.json') },
    records: { type: 'string', default: join(HERE, 'records.json') },
  },
})
const readState = () => (existsSync(values.state) ? JSON.parse(readFileSync(values.state, 'utf8')) : emptyState())
const saveState = (state) => {
  // Write a second file, then swap: a crash never leaves half a file.
  writeFileSync(`${values.state}.tmp`, JSON.stringify(state, null, 1))
  renameSync(`${values.state}.tmp`, values.state)
}

const server = createServer(async (req, res) => {
  const send = (status, body, type = 'application/json') => {
    res.writeHead(status, { 'content-type': `${type}; charset=utf-8`, 'cache-control': 'no-store' })
    res.end(type === 'application/json' ? JSON.stringify(body) : body)
  }
  try {
    // Only this computer, and only this page: another website must not write notes.
    const allowed = [`localhost:${values.port}`, `127.0.0.1:${values.port}`]
    if (!allowed.includes(req.headers.host)) return send(403, { error: 'wrong host' })
    const path = req.url.split('?')[0]
    if (req.method === 'GET' && path === '/') return send(200, readFileSync(join(HERE, 'index.html')), 'text/html')
    if (req.method === 'GET' && path === '/api/data') {
      return send(200, { ...JSON.parse(readFileSync(values.records, 'utf8')), state: readState() })
    }
    if (req.method === 'POST' && path === '/api/op') {
      if (!req.headers['content-type']?.startsWith('application/json')) return send(415, { error: 'send JSON' })
      const chunks = []
      for await (const chunk of req) chunks.push(chunk)
      const op = JSON.parse(Buffer.concat(chunks).toString('utf8'))
      const next = apply(readState(), op) // read and save with no await between: no lost updates
      saveState(next)
      return send(200, next)
    }
    return send(404, { error: 'not found' })
  } catch (error) {
    return send(400, { error: error.message })
  }
})
server.listen(Number(values.port), '127.0.0.1', () => console.log(`Review app: http://localhost:${values.port}`))
