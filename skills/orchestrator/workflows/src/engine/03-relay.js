// ---------------------------------------------------------------- relay: the resolve command in each brief, its hash checked

// The script never holds rule text. It fixes the descriptor; each role agent's brief carries the exact command
// `relay.py resolve <descriptor>`, and the agent runs it first and applies its output as the rules for its task.
// One small agent per distinct descriptor per run returns only the manifest numbers (file count, lines, hash); each
// role agent returns the hash of the manifest line it got, and a hash that differs halts the run (halt, 01-agent.js).
const MANIFEST = {
  type: 'object',
  required: ['ok', 'file_count', 'total_lines', 'hash'],
  properties: {
    ok: { type: 'boolean', description: 'false when the command exited non-zero' },
    error: { type: 'string', description: 'stderr and exit code when ok is false' },
    file_count: { type: 'integer' }, total_lines: { type: 'integer' },
    hash: { type: 'string', pattern: '^([0-9a-f]{16})?$' },
  },
}
const relayCache = new Map()

function requestString(spec) {
  return spec.map(([skill, d]) => [skill].concat(Object.keys(d).filter(k => d[k] != null && d[k] !== false)
    .map(k => k + '=' + (Array.isArray(d[k]) ? d[k].join(',') : d[k]))).join(' ')).join(' + ')
}

// the rules of one role call: its resolve command and the manifest hash the command prints
async function relay(spec, nodeId, label, phase) {
  const req = requestString(spec)
  if (!relayCache.has(req)) relayCache.set(req, manifest(req, label, phase))
  const m = await relayCache.get(req)
  deliveries.push({ node: nodeId, label, request: req, hash: m.hash, files: m.files, lines: m.lines })
  return m
}

async function manifest(req, label, phase) {
  const r = await call(
    'Run this one command and report its result. Do nothing else.\n\n' +
    '    python3 ' + RELAY + ' resolve ' + req + ' --files-only --format json\n\n' +
    'If it exits 0, its stdout is a JSON object: return its fields file_count, total_lines and hash exactly as printed, ' +
    'with ok=true. If it exits non-zero, return ok=false, error=<exit code and stderr>, zeros and an empty hash.',
    { label: 'relay ' + label, phase, model: 'haiku', effort: 'low', schema: MANIFEST, dry: () => fakeManifest(req) })
  if (!r.ok) throw new Error('relay refused `' + req + '`: ' + (r.error || 'no error text'))
  return { request: req, command: 'python3 ' + RELAY + ' resolve ' + req, hash: r.hash, files: r.file_count, lines: r.total_lines }
}

function fakeManifest(req) {
  return { ok: true, file_count: 1, total_lines: 1, hash: sha256(utf8(req)).slice(0, 16) }
}

// The prompt of a working agent: role line, the resolve command, task slots, output line. A slot whose goal data is
// in a goal file names the file and keys (05a-goal-refs.js), and the brief says once how to read them.
function brief(name, rules, slots, output) {
  const parts = ['You are the ' + name + ' in a writing workflow.', '--- RULES ---',
    'Before anything else, run this one command and apply its output as the rules for this task:\n\n    ' + rules.command + '\n\n' +
    'Its output is the rule text: files under `===== relay: <skill> / <file> =====` markers, then one line ' +
    '`===== relay manifest: files=N lines=N hash=H request=[...] =====`. Run this command exactly as written: ' +
    'change no part of it, run no other relay command and open no skill file yourself. ' +
    'Return the H of the manifest line as relay_hash. If the command exits non-zero, do not do the task: ' +
    'return relay_hash as "failed: <exit code and stderr>" and the least the other fields allow.',
    '--- TASK ---']
  if (slots.some(([, v]) => hasRef(v))) parts.push(READ_NOTE)
  for (const [k, v] of slots) {
    if (v == null || v === '' || (Array.isArray(v) && !v.length)) continue
    parts.push(k + ':\n' + (typeof v === 'string' ? v : JSON.stringify(v, null, 1)))
  }
  parts.push('--- OUTPUT ---', output)
  return parts.join('\n\n')
}

// One role agent: its brief, its output schema with relay_hash added, and the hash check. The hash is not in the
// brief, so only an agent that ran the command can return it; a different hash halts the run.
const RELAY_HASH = { type: 'string', description: 'the hash= value of the manifest line the resolve command printed' }
async function role(name, rules, slots, output, opts) {
  const schema = Object.assign({}, opts.schema, { required: (opts.schema.required || []).concat('relay_hash'),
    properties: Object.assign({}, opts.schema.properties, { relay_hash: RELAY_HASH }) })
  const dry = p => {
    const r = opts.dry ? opts.dry(p) : stub(opts.schema)
    return r == null ? r : Object.assign({ relay_hash: A.dryRunWrongHash === opts.label ? '0'.repeat(16) : rules.hash }, r)
  }
  const r = await call(brief(name, rules, slots, output), Object.assign({}, opts, { schema, dry }))
  if (r == null) return r
  if (r.relay_hash !== rules.hash) {
    halt('the rules of "' + opts.label + '" are not the resolved ones: the agent returned relay hash ' + JSON.stringify(r.relay_hash) +
      ' for `' + rules.request + '`, the manifest has ' + rules.hash + '. The run stopped; nothing was retried')
  }
  delete r.relay_hash
  return r
}

// The relay data that does not depend on the run is in RELAY_STATIC, embedded when the script was built. One agent
// returns the sha256 of the same commands' output; a digest is short and has a fixed form, so it is copied
// reliably. A different digest means the skills changed after the build, and the run stops before any work.
const STATIC_COMMANDS = '( python3 ' + RELAY + ' schema academic-writing; python3 ' + RELAY + ' schema --output academic-writing orchestrator; ' +
  'python3 ' + RELAY + ' describe academic-writing; python3 ' + RELAY + ' describe orchestrator; cat $(dirname ' + RELAY + ')/../classify.md ) | sha256sum'
const DIGEST = { type: 'object', required: ['sha256'], properties: { sha256: { type: 'string', pattern: '^[0-9a-f]{64}$' } } }
let STATIC_OK = null
function relayStatic() {
  if (!STATIC_OK) STATIC_OK = (async () => {
    let seen = ''
    for (let n = 1; n <= 3; n++) {
      const r = await call((n > 1 ? 'Attempt ' + n + '. ' : '') + 'Run this one command and return the 64-character digest it prints as sha256. Do nothing else.\n\n    ' + STATIC_COMMANDS,
        { label: 'skills unchanged since the build', phase: 'Load', model: 'haiku', effort: 'low', schema: DIGEST })
      if (r.sha256 === RELAY_STATIC.hash) return RELAY_STATIC
      if (r.sha256 === seen) break      // the same other digest twice: the skills did change
      seen = r.sha256
    }
    throw new Error('the skills changed after the workflow scripts were built (relay digest ' + seen.slice(0, 12) + ', built with ' +
      RELAY_STATIC.hash.slice(0, 12) + '): run `node build.mjs` in the orchestrator workflows folder and copy the scripts again')
  })()
  return STATIC_OK
}

async function dims() {
  if (DRY) return { part_role: ['method'], paragraph_role: ['method'], sentence_role: ['claim'], shape: ['point-first', 'point-last', 'list'] }
  return (await relayStatic()).dims
}

// classify free text into the judgement dimensions (a unit's own role, shape, genre, math); position, parent_position
// and part_role are read off the plan tree (desc), never classified
async function classify(request, ctxText) {
  if (DRY) { spent += 2; log('[dry ' + spent + '] classify'); return A.dryRunDescriptor || {} }
  const st = await relayStatic()
  const r = await call(st.instructions + '\n\nSKILLS:\n' + st.skills + '\n\nREQUEST:\n' + request + '\n\nCONTEXT:\n' + ctxText,
    { label: 'classify', phase: 'Load', model: 'haiku', schema: { type: 'object', required: ['result'], properties: { result: st.classifySchema } } })
  if (r.result.unclassifiable) { notes.push('classifier: ' + r.result.unclassifiable); return {} }
  const aw = (r.result.requests || []).find(x => x.skill === 'academic-writing')
  return aw ? aw.descriptor : {}
}
