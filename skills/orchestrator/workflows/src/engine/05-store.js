// ---------------------------------------------------------------- the store: goal data on the plan tree (haiku agents)

// A unit's goal data is <plansDir>/<id>.goal.json beside its plan node <id>.md (docs/store.md). wfstore.py owns the
// files. The script holds only the control data it steers by (`wfstore.py summary`: ids, order, statuses, numbers,
// short fields, the names of the other keys), returned in pieces by haiku agents through a schema, each piece and the whole checked by its sha256; the
// working agents read the rest of the goal data from the files themselves (05a-goal-refs.js). A save sends only what
// this run changed, as ops wfstore.py applies per file, atomically, under the file's lock.
const WFSTORE = A.wfstore || 'python3 -I $HOME/.claude/skills/orchestrator/workflows/wfstore.py'
const HEX64 = { type: 'string', pattern: '^[0-9a-f]{64}$' }
const STR = { type: 'string' }, STRS = { type: 'array', items: STR }, INT = { type: 'integer' }, BOOL = { type: 'boolean' }
const ROLE = { anyOf: [STR, STRS] }
// the goal keys the control flow reads; the same list as CONTROL in wfstore.py
const CONTROL = ['unit', 'status', 'role', 'shape', 'part_role', 'genre', 'math', 'heading', 'heading_placed', 'label', 'file',
  'after', 'goal_source', 'angle', 'handled_comments', 'variant_request']
const SUMMARY_NODE = { type: 'object', required: ['id'], properties: {
  id: STR, children: STRS, plan_status: STR, partial: BOOL, marker: { type: 'string', description: 'the file of the node\'s marker line' },
  goal: { type: 'object', properties: { unit: STR, status: STR, role: ROLE, shape: STR, part_role: STR, genre: STR, math: BOOL, heading: STR,
    heading_placed: BOOL, label: STR, file: STR, after: STR, goal_source: STR, angle: { type: 'object', properties: { chosen: STR } },
    handled_comments: STRS, variant_request: { type: 'object', properties: { base_id: STR, rejected: BOOL } } } },
  text_keys: STRS, context: { type: 'object', properties: { genre: STR, keys: STRS } },
  rounds: { type: 'array', items: { type: 'object', properties: { round: INT, angles: { type: 'array', items: { type: 'object', properties: { id: STR, desk_id: STR } } } } } },
  sentences: { type: 'array', items: { type: 'object', properties: { id: STR, role: ROLE } } },
  ledger: { type: 'object', properties: { rounds: INT, entries: INT } }, revisions: INT } }

// the summary's canonical form, as wfstore.py's prune and canonical: no null, false, 0, empty string, list or object,
// keys sorted, so the sha256 is the same whatever empty field a copy leaves out
function prune(v) {
  if (Array.isArray(v)) return v.map(prune)
  if (v && typeof v === 'object') {
    const o = {}
    for (const k of Object.keys(v)) { const x = prune(v[k]); if (!isEmpty(x)) o[k] = x }
    return o
  }
  return v
}
const isEmpty = x => x == null || x === false || x === 0 || x === '' || (Array.isArray(x) && !x.length) || (typeof x === 'object' && !Array.isArray(x) && !Object.keys(x).length)
function canonical(v) {
  if (Array.isArray(v)) return '[' + v.map(canonical).join(',') + ']'
  if (v && typeof v === 'object') return '{' + Object.keys(v).sort().map(k => JSON.stringify(k) + ':' + canonical(v[k])).join(',') + '}'
  return JSON.stringify(v)
}
const summaryHash = st => sha256(utf8(canonical(prune({ problems: st.problems || [], nodes: st.nodes || [] }))))

// what the files hold beyond the control data, per loaded node: the other goal keys, the context keys, the counts of
// revision records and ledger entries
const DISK = new Map()
// what the files hold as far as this run knows: key -> JSON (goal fields, context, sentences, ledger fields, entries)
// or count (lists the run appends to); set at load, moved on after each save
const saved = new Map()
let STATE_HEAD = ''
const dryOps = []              // a dry run's saves, in order (the result's `ops`)

// the summary is copied in pieces of whole nodes of at most this many canonical characters (wfstore.py summary
// --piece-chars), each by its own agent and checked by its own sha256, so that no agent copies a long text
const PIECE_CHARS = A.summaryPieceChars || 2500
const SUMMARY_INDEX = { type: 'object', required: ['sha256', 'pieces', 'head'], properties: { sha256: HEX64, pieces: INT, head: STR } }
const SUMMARY_PIECE = { type: 'object', required: ['piece', 'pieces', 'sha256', 'problems', 'nodes'], properties: {
  piece: INT, pieces: INT, sha256: HEX64, problems: STRS, nodes: { type: 'array', items: SUMMARY_NODE } } }

// units: loaded in full with their descendants; partial: loaded with their ancestors, for context only. One agent
// runs `wfstore.py summary --pieces-to`, which writes the summary in pieces beside the run's files and prints its
// sha256 and the number of pieces; one agent per piece, in parallel, returns that piece through its schema. A piece
// whose copy differs from its own sha256 is asked for once more, then the run stops; the joined pieces are checked
// against the whole summary's sha256.
async function load(units, partial) {
  let st
  if (DRY) { spent++; log('[dry ' + spent + '] load summary'); st = A.dryRunStore ? JSON.parse(JSON.stringify(A.dryRunStore)) : dryStore(units, partial) }
  else {
    const where = PLANS + ' came back changed (its sha256 differs)'
    const idx = await call('Run these two commands and report. Do nothing else.\n\n    ' + WFSTORE + ' summary ' + shq(PLANS) + ' ' + shq(TEX) +
      partial.map(p => ' --partial ' + shq(p)).join('') + units.map(u => ' ' + shq(u)).join('') + ' --pieces-to ' + shq(WORK) + ' --piece-chars ' + PIECE_CHARS +
      '\n    git -C ' + ROOT + ' rev-parse HEAD\n\nThe first command prints one JSON object with the fields sha256 and pieces. ' +
      'Return those two fields exactly as printed, and head: the commit hash the second command printed (or "").',
      { label: 'load summary', phase: 'Load', model: 'haiku', effort: 'low', schema: SUMMARY_INDEX })
    const n = idx.pieces
    if (!Number.isInteger(n) || n < 1 || n > 500) throw new Error('the summary of the plan tree in ' + where + ': ' + JSON.stringify(n) + ' pieces')
    const file = WORK + '/summary.' + idx.sha256.slice(0, 12) + '.json'
    const pieces = await parallel(Array.from({ length: n }, (_, k) => async () => {
      const i = k + 1
      for (let attempt = 1; attempt <= 2; attempt++) {
        const r = await call((attempt > 1 ? 'Attempt 2: the first copy differed from what the command printed. ' : '') +
          'Run this one command and report. Do nothing else.\n\n    ' + WFSTORE + ' summary-piece ' + shq(file) + ' ' + i +
          '\n\nIt prints one JSON object with the fields piece, pieces, sha256, problems and nodes. Return those five fields exactly as printed, ' +
          'every id, number and string as it is.', { label: 'load summary piece ' + i + '/' + n, phase: 'Load', model: 'haiku', effort: 'low', schema: SUMMARY_PIECE })
          .catch(() => null)
        if (r && r.piece === i && r.pieces === n && summaryHash(r) === r.sha256) return r
      }
      return null
    }))
    const bad = pieces.map((p, k) => p ? 0 : k + 1).filter(Boolean)
    if (bad.length) halt('the summary of the plan tree in ' + PLANS + ': piece(s) ' + bad.join(', ') + ' of ' + n +
      ' came back changed twice (a copy differs from the sha256 the piece carries); run again')
    st = { sha256: idx.sha256, problems: [].concat(...pieces.map(p => p.problems || [])), nodes: [].concat(...pieces.map(p => p.nodes || [])), head: idx.head }
    if (summaryHash(st) !== st.sha256) throw new Error('the summary of the plan tree in ' + where + '; run again')
    STATE_HEAD = st.head || ''
  }
  if (st.problems && st.problems.length) throw new Error('the plan tree cannot be used as it is: ' + st.problems.join('; '))
  const state = fromSummary(st)
  for (const [k, v] of snapshotOf(state)) saved.set(k, v)
  return state
}

// a dry run without a store: bare plan nodes; a unit loaded in full is a paragraph placed in args.dryRunPlaces[id] (or dry.tex)
function dryStore(units, partial) {
  const st = id => (A.dryRunDone || []).includes(id) ? 'done' : 'trial'      // args.dryRunDone: plan ids with plan status done
  return { problems: [], nodes: partial.map(id => ({ id, plan_status: st(id), partial: true }))
    .concat(units.map(id => ({ id, plan_status: st(id), marker: (A.dryRunPlaces || {})[id] || 'dry.tex' }))) }
}

// the summary as nodes: the control goal fields flattened onto the node; a paragraph's file is its marker's. A bare
// marker (r.bare: followed by a blank line or the file's end) is the place of a paragraph not written yet: the node has
// no place, its file is the marker's and bare is set, and its first draft goes directly below that marker (placeDraft)
function fromSummary(st) {
  const nodes = new Map(), ledger = {}, revisions = {}, kids = new Map()
  DISK.clear()
  for (const r of st.nodes) {
    const n = Object.assign({}, r.goal || {}, { id: r.id, plan_status: r.plan_status, partial: !!r.partial,
      place: r.marker ? { file: r.marker } : null, context: r.context ? { genre: r.context.genre } : null, rounds: r.rounds || [] })
    if (n.place) { n.file = n.place.file; n.unit = n.unit || 'paragraph' }
    if (n.place && r.bare) { n.place = null; n.bare = true }
    if (n.unit === 'paragraph') n.children = (r.sentences || []).map(s => Object.assign({ unit: 'sentence' }, s))
    if (!n.partial) {
      if (r.ledger) ledger[r.id] = { rounds: r.ledger.rounds || 0 }
      revisions[r.id] = []
    }
    DISK.set(r.id, { text_keys: r.text_keys || [], context_keys: r.context ? r.context.keys || [] : [],
      revisions: r.revisions || 0, entries: r.ledger ? r.ledger.entries || 0 : 0 })
    nodes.set(r.id, n)
    kids.set(r.id, r.children || [])
  }
  for (const n of nodes.values()) {
    const ks = kids.get(n.id).map(id => nodes.get(id)).filter(Boolean)
    if (n.unit !== 'paragraph' && ks.length) n.children = ks
  }
  STATE = { nodes, ledger, revisions, points: [] }
  reindex()
  return STATE
}

// a dry run hands the next one what `wfstore.py summary` would print after its saves
function toStore() {
  const nodes = [...STATE.nodes.values()].map(n => {
    const d = DISK.get(n.id) || { text_keys: [], context_keys: [], revisions: 0, entries: 0 }
    const g = goalOf(n)
    const goal = {}
    for (const k of CONTROL) if (g[k] !== undefined) goal[k] = g[k]
    if (goal.angle) goal.angle = { chosen: goal.angle.chosen }
    if (goal.variant_request) goal.variant_request = { base_id: goal.variant_request.base_id, rejected: goal.variant_request.rejected }
    const L = STATE.ledger[n.id]
    return prune({ id: n.id, children: n.unit === 'paragraph' ? [] : (n.children || []).map(c => c.id), plan_status: n.plan_status, partial: n.partial,
      marker: n.place ? n.place.file : n.bare ? n.file : null, bare: !!n.bare, goal,
      text_keys: [...new Set(d.text_keys.concat(Object.keys(g).filter(k => !CONTROL.includes(k))))].sort(),
      context: n.context ? { genre: n.context.genre, keys: [...new Set(d.context_keys.concat(Object.keys(n.context).filter(k => k !== 'genre')))].sort() } : null,
      rounds: (n.rounds || []).map(r => ({ round: r.round, angles: (r.angles || []).map(a => ({ id: a.id, desk_id: a.desk_id })) })),
      sentences: n.partial || n.unit !== 'paragraph' ? [] : (n.children || []).map(s => ({ id: s.id, role: s.role })),
      ledger: L ? { rounds: L.rounds, entries: d.entries + (L.entries || []).length } : null,
      revisions: n.partial ? 0 : d.revisions + (STATE.revisions[n.id] || []).length })
  })
  return { problems: [], nodes }
}

// what goal.json holds of a node: its own fields (a placed paragraph's file is its marker's, never stored; one not drafted yet
// has no marker, so its file is stored)
const NOT_GOAL = new Set(['id', 'title', 'plan_status', 'partial', 'place', 'bare', 'context', 'rounds', 'children', 'pending_round'])
function goalOf(n) {
  const g = {}
  for (const k of Object.keys(n)) if (!NOT_GOAL.has(k) && n[k] !== undefined && !(k === 'file' && n.unit === 'paragraph' && (n.place || n.bare))) g[k] = n[k]
  return g
}
const sentencesOf = n => (n.children || []).map(s => { const o = Object.assign({}, s); delete o.unit; delete o.children; return o })

// a goal key copied to another (the goal as given kept as goal_previous): by value when the run holds it, else by
// wfstore.py in the file, before the ops of the same save set the new value
const copies = new Map()       // node id -> {destination key: source key}
function copyGoalKey(n, dst, src) {
  if (n[src] !== undefined) { n[dst] = n[src]; return }
  copies.set(n.id, Object.assign(copies.get(n.id) || {}, { [dst]: src }))
  const d = DISK.get(n.id)
  if (d && !d.text_keys.includes(dst)) d.text_keys.push(dst)
}

// the state as [key, value]: what a save compares with what the files hold. A node loaded in part gives only its context.
const key = (...parts) => parts.join('\u0001')
function snapshotOf(st) {
  const out = []
  // the point homes this run set, each once its home is a plan node (a child gets its plan id when it is placed)
  for (const p of pointsNow(st)) if (st.nodes.get(p.home.id) === p.home)
    out.push([key('p', p.owner, p.id), JSON.stringify(pick({ id: p.id, point: p.point, home: p.home.id }, ['id', 'point', 'home']))])
  for (const n of st.nodes.values()) {
    out.push([key('c', n.id), JSON.stringify(n.context || null)])
    if (n.partial) continue
    const g = goalOf(n)
    for (const k of Object.keys(g)) out.push([key('g', n.id, k), JSON.stringify(g[k])])
    out.push([key('n', n.id, 'rounds'), (n.rounds || []).length])
    if (n.unit === 'paragraph') out.push([key('s', n.id), JSON.stringify(sentencesOf(n))])
    out.push([key('n', n.id, 'revisions'), (st.revisions[n.id] || []).length])
    const L = st.ledger[n.id]
    if (!L) continue
    out.push([key('l', n.id), JSON.stringify({ rounds: L.rounds, status: L.status, open: L.open })])
    out.push([key('n', n.id, 'deliveries'), (L.deliveries || []).length])
    for (const e of L.entries || []) out.push([key('e', n.id, e.id), JSON.stringify(e)])
  }
  return out
}

// the ops that bring the files to the state: only what differs from what they hold (a new node's file holds nothing)
const ABSENT = { c: 'null', s: '[]', n: 0, p: 'null' }
function opsOf(st) {
  const now = snapshotOf(st)
  const cur = new Map(now)
  const ops = []
  const goal = new Map()        // node -> {set, unset}
  const g = id => goal.get(id) || (goal.set(id, { op: 'goal', node: id, set: {}, unset: [] }), goal.get(id))
  const points = new Map()      // owner -> {op: 'points', node, items}
  for (const [k, v] of now) {
    const [kind, id, name] = k.split('\u0001')
    if ((saved.has(k) ? saved.get(k) : ABSENT[kind]) === v) continue
    const n = st.nodes.get(id)
    if (kind === 'c') ops.push({ op: 'set', node: id, key: 'context', value: n.context || null })
    else if (kind === 'g') g(id).set[name] = JSON.parse(v)
    else if (kind === 's') ops.push({ op: 'set', node: id, key: 'sentences', value: sentencesOf(n) })
    else if (kind === 'l') ops.push({ op: 'ledger', node: id, fields: JSON.parse(v) })
    else if (kind === 'e') ops.push({ op: 'entry', node: id, entry: JSON.parse(v) })
    else if (kind === 'p') (points.get(id) || (points.set(id, { op: 'points', node: id, items: [] }), points.get(id))).items.push(JSON.parse(v))
    else if (kind === 'n') {
      const list = (name === 'rounds' ? n.rounds : name === 'revisions' ? st.revisions[id] : st.ledger[id].deliveries) || []
      ops.push({ op: 'append', node: id, key: name === 'deliveries' ? 'ledger.deliveries' : name, items: list.slice(saved.get(k) || 0) })
    }
  }
  // a goal key the files hold that the node no longer has
  for (const k of saved.keys()) {
    const [kind, id, name] = k.split('\u0001')
    if (kind === 'g' && !cur.has(k) && st.nodes.has(id) && !st.nodes.get(id).partial) g(id).unset.push(name)
  }
  for (const [id, c] of copies) g(id).copy = c
  for (const o of goal.values()) ops.push(o)
  for (const o of points.values()) ops.push(o)
  return { ops, now }
}

// parts of at most ~6,000 characters, cut at line ends; each part ends with a newline
function chunks(text) {
  const out = []
  let cur = ''
  for (const l of text.split(/(?<=\n)/)) {
    if (cur && cur.length + l.length > 6000) { out.push(cur); cur = '' }
    cur += l
  }
  if (cur) out.push(cur)
  return out
}

const WROTE = { type: 'object', required: ['parts'], properties: {
  parts: { type: 'array', items: { type: 'object', required: ['file', 'sha256'], properties: { file: { type: 'string' }, sha256: HEX64 } } } } }
const APPLIED = { type: 'object', required: ['ok', 'error'], properties: { ok: { type: 'boolean' }, error: { type: 'string' } } }
const PARTS_PER_AGENT = 2      // one agent writes at most this many pieces (about 12,000 characters), so its output always fits

// Never throws: when the ops cannot be applied the run goes on, the ops stay pending and the next save sends them
// again (the working agents are given what this run made by value, so they never depend on a save); ops still pending at the end are in the result under `unsaved`. Saves run one at a time (lanes save
// after each paragraph). The pieces are written by agents in parallel, a few per agent, each piece checked by
// its sha256; only when every piece matches does one agent join them and apply the whole, checked again.
let unsaved = null
let saving = Promise.resolve()
function save(why) {
  const run = saving.then(() => saveNow(why))
  saving = run.catch(() => {})
  return run
}
async function saveNow(why) {
  if (halted) throw halted        // a halted run writes nothing more
  const { ops, now } = opsOf(STATE)
  const done = () => { saved.clear(); for (const [k, v] of now) saved.set(k, v); copies.clear(); unsaved = null }
  if (DRY) { spent++; log('[dry ' + spent + '] save (' + why + ')'); dryOps.push(...JSON.parse(JSON.stringify(ops))); done(); return }
  if (!ops.length) return
  const text = ops.map(o => JSON.stringify(o)).join('\n') + '\n'
  const want = sha256(utf8(text))
  const opsPath = WORK + '/ops.' + want.slice(0, 12) + '.jsonl'
  const ps = chunks(text).map((t, i) => ({ file: opsPath + '.part' + (i + 1), text: t, sha: sha256(utf8(t)) }))
  const groups = []
  for (let i = 0; i < ps.length; i += PARTS_PER_AGENT) groups.push(ps.slice(i, i + PARTS_PER_AGENT))
  const written = await parallel(groups.map((g, gi) => async () => {
    let todo = g
    for (let attempt = 1; attempt <= 3 && todo.length; attempt++) {
      const r = await call((attempt > 1 ? 'Attempt ' + attempt + '. ' : '') + 'Create each file below with the Write tool, exactly, character for character (run `mkdir -p ' + WORK + '` first). ' +
        'A file\'s content is every line between its `<<<PART path>>>` line and the next `<<<END>>>` line, ending with a newline; ' +
        'the marker lines are not part of it. Then run `sha256sum ' + todo.map(p => p.file).join(' ') + '` and do nothing else.\n\n' +
        'Return every file with the digest sha256sum printed for it.\n\n' + todo.map(p => '<<<PART ' + p.file + '>>>\n' + p.text + '<<<END>>>').join('\n'),
        { label: 'save pieces ' + (gi + 1) + '/' + groups.length + ' (' + why + ')', phase: 'Save', model: 'haiku', effort: 'low', schema: WROTE }).catch(() => ({ parts: [] }))
      const got = new Map(r.parts.map(x => [x.file, x.sha256]))
      todo = todo.filter(p => got.get(p.file) !== p.sha)
    }
    return !todo.length
  }))
  let ok = false, error = 'a piece could not be written faithfully'
  if (written.every(Boolean)) {
    const names = ps.map(p => p.file).join(' ')
    const r = await call('Run this one command and do nothing else:\n\n    cat ' + names + ' > ' + opsPath + ' && ' + WFSTORE + ' apply ' + shq(PLANS) + ' ' + opsPath + ' ' + want +
      ' && rm -f ' + names + ' ' + opsPath + '\n\nThe apply command prints one JSON object with a field ok. Return ok as printed and error, its error text ' +
      '(or the shell error, or "" when there is none).', { label: 'apply ' + ops.length + ' op(s) (' + why + ')', phase: 'Save', model: 'haiku', effort: 'low', schema: APPLIED }).catch(e => ({ ok: false, error: e.message }))
    ok = r.ok === true; error = r.error
  }
  if (ok) { done(); return }
  unsaved = { why, ops: text }
  log('could not save the goal data (' + why + '; ' + error + '); ' + ops.length + ' op(s) pending')
}
