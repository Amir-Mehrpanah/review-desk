// ---------------------------------------------------------------- goal data in briefs: by value, or by file and key

// The script holds each node's control data and what this run made (05-store.js). A brief gives a working agent each
// goal field the run holds by value; a field that is only in a node's goal file it names by that file and the keys to
// read there ({goal_data, read}), and the agent reads it with its own tools. No store text is copied by an agent.
const goalFile = id => PLANS + '/' + id + '.goal.json'
const ref = (id, read) => ({ goal_data: goalFile(id), read })
const hasRef = v => v != null && JSON.stringify(v).includes('"goal_data":')
const READ_NOTE = 'A field given as {goal_data, read} is in that goal file (JSON) of the plan tree ' + PLANS +
  ': read the keys listed under read from it yourself, and take them as if they were written here. Change no goal file.'
const fileHas = (n, k) => ((DISK.get(n.id) || {}).text_keys || []).includes(k)
const pick = (o, keys) => { const r = {}; for (const k of keys) if (o[k] !== undefined) r[k] = o[k]; return r }

// one goal field of a node: its value, else where to read it, else null (the node has none)
function field(n, k) {
  if (n[k] !== undefined) return n[k]
  return fileHas(n, k) ? ref(n.id, ['goal.' + k]) : null
}
// goal fields of a node as one object: those the run holds by value, the others by file and keys
function fields(n, keys, extra) {
  const o = { id: n.id }
  for (const [k, v] of Object.entries(extra || {})) if (v != null) o[k] = v
  const read = []
  for (const k of keys) { if (n[k] !== undefined) o[k] = n[k]; else if (fileHas(n, k)) read.push('goal.' + k) }
  return read.length ? Object.assign(o, ref(n.id, read)) : o
}
// a field of the document context (motivation, reader), from the node that holds it
function ctxField(node, k) {
  const h = ctxHolder(node)
  if (!h) return null
  if (h.context[k] !== undefined) return h.context[k]
  return ((DISK.get(h.id) || {}).context_keys || []).includes(k) ? ref(h.id, ['context.' + k]) : null
}

// an angle this run made is held whole; one from the file is held as its ids only
const madeHere = a => a.label !== undefined
// the angle with this id among the node's rounds, in full
function angleById(n, id) {
  const a = anglesOf(n).find(x => x.id === id)
  if (!a) return null
  return madeHere(a) ? id + ' ' + a.label + ': ' + a.summary + ' (axis ' + a.axis + '; foregrounds ' + a.foregrounds + '; gives up ' + a.gives_up + ')'
    : ref(n.id, ['the angle with id ' + id + ' in rounds[].angles[] (label, summary, axis, foregrounds, gives_up)'])
}
// the node's chosen angle: its label and summary, or the user's own text
function angleText(n) {
  if (!n.angle) return null
  if (n.angle.text) return n.angle.text
  if (n.angle.chosen === 'user') return ref(n.id, ['goal.angle.text'])
  const a = anglesOf(n).find(x => x.id === n.angle.chosen)
  if (!a) return null
  return madeHere(a) ? a.label + ': ' + a.summary : ref(n.id, ['the angle with id ' + a.id + ' in rounds[].angles[] (label, summary)'])
}
// every angle proposed for the node: those this run made by value, the file's by file and key
function proposedAngles(n) {
  const all = anglesOf(n)
  const here = all.filter(madeHere).map(a => pick(a, ['id', 'label', 'summary']))
  if (here.length === all.length) return here
  return Object.assign(ref(n.id, ['rounds[].angles[] (id, label, summary)']), here.length ? { proposed_this_run: here } : {})
}

// a paragraph's sentence plan: by value when this run planned it (a planned sentence has its goal), else in the file
const planHere = n => (n.children || []).every(c => c.goal !== undefined)
function sentencePlan(n, keys) {
  return planHere(n) ? (n.children || []).map(c => pick(c, keys)) : ref(n.id, ['sentences[] (' + keys.join(', ') + ')'])
}
function sentenceOf(n, s, keys) {
  return s.goal !== undefined ? pick(s, keys) : ref(n.id, ['the sentence with id ' + s.id + ' in sentences[] (' + keys.join(', ') + ')'])
}
// a unit's live children, each with these goal fields
const childFields = (node, keys) => liveChildren(node).map(c => fields(c, keys))

// a unit's ledger for a brief: this run's entries (those `keep` selects) as lines, and the file's earlier entries
// L1..L<base> by file and key, `which` saying which of them count
function ledgerView(id, keep, which) {
  const lines = ledgerOf(id).entries.filter(keep || (() => true)).map(e => e.id + ' [' + e.outcome + '] ' + e.text)
  const base = ledgerBase(id)
  if (!base || which === null) return lines
  return Object.assign(ref(id, ['ledger.entries L1-L' + base + (which ? ', ' + which : '') + ' (id, outcome, text)']), { this_run: lines })
}

// the point homes (docs/store.md): where each point of the document is made in full. The file <plansDir>/points.json
// holds them; a brief names the file and gives this run's by value. STATE.points holds what this run's decompositions
// returned, in order, {id, owner, point, home: the child node}; the last entry for an id is the one that counts.
const POINTS_FILE = () => PLANS + '/points.json'
function pointsNow(st) {
  const last = new Map()
  for (const p of (st || STATE).points || []) last.set(p.id, p)
  return [...last.values()]
}
function pointsView() {
  const here = pointsNow().map(p => pick({ id: p.id, point: p.point, home: p.home.id }, ['id', 'point', 'home']))
  return Object.assign({ points_file: POINTS_FILE(), read: 'read it yourself (JSON {version, points: [{id, point, home}]}, home a plan node id); ' +
    'no file means no point has a home yet. Each point is made in full only in its home node and its descendants; ' +
    'any other node refers to the home by a cross-reference of at most one clause.' }, here.length ? { set_this_run: here } : {})
}
