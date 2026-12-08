import express from 'express'
import { createServer } from 'node:http'
import { Server } from 'socket.io'
import chokidar from 'chokidar'
import { readFile, writeFile, rename, readdir, stat, mkdir } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const ROOT = join(__dirname, '..')
const DATA_DIR = join(ROOT, 'data')
const GRAPH_FILE = join(DATA_DIR, 'graph.json')
const HOST = process.env.HOST || '127.0.0.1'
const PORT = Number(process.env.PORT || 4001)
const LOCAL_ORIGIN_RE = /^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/
const LOCAL_HOST_RE = /^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/

const app = express()
app.use(express.json({ limit: '10mb' }))
app.use((req, res, next) => {
  res.setHeader('X-Content-Type-Options', 'nosniff')
  res.setHeader('Referrer-Policy', 'no-referrer')
  res.setHeader('X-Frame-Options', 'DENY')
  const host = String(req.headers.host || '').toLowerCase()
  if (!LOCAL_HOST_RE.test(host)) {
    res.status(403).json({ error: 'forbidden host' })
    return
  }
  const origin = req.headers.origin
  if (origin !== undefined && !LOCAL_ORIGIN_RE.test(String(origin))) {
    res.status(403).json({ error: 'forbidden origin' })
    return
  }
  next()
})
app.use(express.static(join(ROOT, 'dist')))
app.use('/media', express.static(join(DATA_DIR, 'media'), { immutable: true, maxAge: '1y' }))

// The stdlib prod server owns /events; in dev, socket.io carries updates, so
// this stub just keeps EventSource from erroring in the console.
app.get('/events', (_req, res) => {
  res.set({ 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
  res.write(': connected\n\n')
  const keep = setInterval(() => res.write(': keep\n\n'), 30000)
  res.on('close', () => clearInterval(keep))
})

const httpServer = createServer(app)
const io = new Server(httpServer, {
  cors: {
    origin: (origin, cb) => {
      if (!origin || LOCAL_ORIGIN_RE.test(origin)) cb(null, true)
      else cb(new Error('forbidden origin'))
    },
  },
})

function isValidGraph(g) {
  return !!g && typeof g === 'object' && Array.isArray(g.nodes) && Array.isArray(g.edges)
}

let lastSelfWrite = 0

async function ensureDataDir() {
  await mkdir(DATA_DIR, { recursive: true })
}

async function loadGraph() {
  try {
    const raw = await readFile(GRAPH_FILE, 'utf-8')
    const parsed = JSON.parse(raw)
    return isValidGraph(parsed) ? parsed : { nodes: [], edges: [] }
  } catch {
    return { nodes: [], edges: [] }
  }
}

async function saveGraph(graph) {
  if (!isValidGraph(graph)) throw new Error('graph must be {nodes: [], edges: []}')
  await ensureDataDir()
  const tmp = `${GRAPH_FILE}.tmp.${process.pid}.${Date.now()}`
  await writeFile(tmp, JSON.stringify(graph, null, 2))
  lastSelfWrite = Date.now()
  await rename(tmp, GRAPH_FILE)
  return graph
}

app.get('/api/graph', async (_req, res) => {
  try {
    res.json(await loadGraph())
  } catch (err) {
    res.status(500).json({ error: String(err?.message || err) })
  }
})

app.put('/api/graph', async (req, res) => {
  if (!isValidGraph(req.body)) {
    res.status(400).json({ error: 'graph must be {nodes: [], edges: []}' })
    return
  }
  try {
    const saved = await saveGraph(req.body)
    io.emit('graph:updated', saved)
    res.json({ ok: true, saved })
  } catch (err) {
    res.status(500).json({ error: String(err?.message || err) })
  }
})

app.get('/api/refs', async (_req, res) => {
  try {
    const refsDir = join(ROOT, 'refs')
    const entries = await readdir(refsDir, { withFileTypes: true })
    const refs = []
    for (const e of entries) {
      if (e.isDirectory()) {
        const s = await stat(join(refsDir, e.name))
        refs.push({ name: e.name, modified: s.mtime.toISOString() })
      }
    }
    res.json(refs)
  } catch {
    res.json([])
  }
})

io.on('connection', (socket) => {
  socket.on('graph:update', async (graph) => {
    if (!isValidGraph(graph)) return
    try {
      const saved = await saveGraph(graph)
      socket.broadcast.emit('graph:updated', saved)
    } catch {
      // ignore invalid or failed socket writes
    }
  })
})

// Watch the graph file so external edits propagate too
const watcher = chokidar.watch(GRAPH_FILE, { ignoreInitial: true })
watcher.on('change', async () => {
  if (Date.now() - lastSelfWrite < 300) return
  try {
    const raw = await readFile(GRAPH_FILE, 'utf-8')
    const parsed = JSON.parse(raw)
    if (isValidGraph(parsed)) io.emit('graph:updated', parsed)
  } catch {
    // ignore transient mid-write read errors
  }
})

await ensureDataDir()
if (!existsSync(GRAPH_FILE)) await saveGraph({ nodes: [], edges: [] })

httpServer.listen(PORT, HOST, () => {
  console.log(`server on http://${HOST}:${PORT}`)
})
