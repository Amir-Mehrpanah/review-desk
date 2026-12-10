// ---------------------------------------------------------------- the plan tree in memory

// One tree: the plan tree. A node is a plan node (id = its plan id) with its control data flattened onto it
// (docs/store.md) and the goal fields this run set; a paragraph's children are its planned sentences. STATE.nodes
// holds every loaded node; a node loaded in part (an ancestor or sibling of the run's units) is read for context only
// and only its context is ever saved.
let STATE = null      // {nodes: Map, ledger: {id: this run's view of the ledger record}, revisions: {id: [this run's revision records]}}
const parentOf = new Map()

function index(node, parent) {
  if (parent) parentOf.set(node.id, parent)
  for (const c of node.children || []) index(c, node)
}
function reindex() {
  parentOf.clear()
  for (const n of STATE.nodes.values()) if (!parentOf.has(n.id)) for (const c of n.children || []) index(c, n)
}
function find(node, id) {
  if (!node) return null
  if (node.id === id) return node
  for (const c of node.children || []) { const f = find(c, id); if (f) return f }
  return null
}
function ancestors(node) { const out = []; let p = parentOf.get(node.id); while (p) { out.unshift(p); p = parentOf.get(p.id) } return out }
// a section's nesting depth: 1 under a part or document, 2 under a section, and so on
const sectionDepth = node => 1 + ancestors(node).filter(a => a.unit === 'section').length
// the unit of a node's children: a section nested less deep than args.sectionLevels has sections (subsections)
const childUnit = node => node.unit === 'section' && sectionDepth(node) < SECTION_LEVELS ? 'section' : CHILD_UNIT[node.unit]
// the heading level of a node (HEADING's key): part, section, subsection, subsubsection
const levelOf = node => node.unit === 'section' ? 'sub'.repeat(sectionDepth(node) - 1) + 'section' : node.unit
const headingOf = node => HEADING[levelOf(node)]
// the node that holds the document context of a node: the nearest one, itself or above, that has a context
const ctxHolder = node => [node].concat(ancestors(node).reverse()).find(n => n.context) || null
function ctxOf(node) { const h = ctxHolder(node); return h ? h.context : {} }
const anglesOf = n => (n.rounds || []).flatMap(r => r.angles || [])
// a unit's ledger record as this run sees it (format v1): rounds (all so far), status and open, and the entries and
// deliveries of this run; the earlier entries are in the goal file (L1..L<base>, docs/store.md)
function ledgerOf(id) {
  const L = STATE.ledger[id] || (STATE.ledger[id] = {})
  for (const [k, v] of [['entries', []], ['rounds', 0], ['deliveries', []]]) if (L[k] === undefined) L[k] = v
  return L
}
const ledgerBase = id => (DISK.get(id) || {}).entries || 0
// a ledger id names an entry of this run or one of the file's L1..L<base>
const ledgerHas = (id, eid) => ledgerOf(id).entries.some(e => e.id === eid) || (/^L\d+$/.test(eid) && +eid.slice(1) >= 1 && +eid.slice(1) <= ledgerBase(id))
// one revision record per loop, numbered after those in the file
function addRevision(id, rec) {
  const revs = STATE.revisions[id] || (STATE.revisions[id] = [])
  revs.push(Object.assign({ run: ((DISK.get(id) || {}).revisions || 0) + revs.length + 1 }, rec))
}
const deskUnit = node => DESK.unitPrefix + node.id     // plan:<id>, the review desk's unit

// a node's children that count: a dropped plan node (plan status dropped) is neither walked nor counted for position
const liveChildren = n => (n.children || []).filter(c => c.plan_status !== 'dropped')
// position, parent_position and part_role are facts of the plan tree, read off it for every node (root of the run
// or not), never classified or taken from stored goal data. load() brings the siblings of each unit and of its parent.
function positionOf(node) {
  const p = parentOf.get(node.id)
  const sibs = p ? liveChildren(p) : []
  const i = sibs.indexOf(node)
  if (i < 0) return undefined
  return sibs.length === 1 ? 'sole' : i === 0 ? 'opening' : i === sibs.length - 1 ? 'closing' : 'body'
}
// the enclosing part's role as recorded (a part's own role), else the nearest part_role recorded on the node or above
function partRoleOf(node) {
  const chain = [node].concat(ancestors(node).reverse())
  const part = chain.find(n => n.unit === 'part' && (n.role || n.part_role))
  if (part) return part.role || part.part_role
  const r = chain.find(n => n.part_role)
  return r ? r.part_role : undefined
}

// a node's genre (paper, thesis, kappa): its own, else its document context's, else args.genre
const genreOf = node => node.genre || ctxOf(node).genre || A.genre
const noPartRole = new Set()
function desc(actor, step, node, extra) {
  const d = { actor, step, unit: node.unit }
  if (actor === 'blind-reader') return d                 // the reader's descriptor never carries more
  const anc = ancestors(node)
  const parent = anc[anc.length - 1]
  if (node.unit !== 'document') d.position = positionOf(node)
  if (node.unit === 'paragraph' || node.unit === 'sentence') d.parent_position = parent ? positionOf(parent) : undefined
  d.part_role = partRoleOf(node)
  if (!d.part_role && node.unit !== 'document' && node.unit !== 'sentence' && !noPartRole.has(node.id)) {
    noPartRole.add(node.id)
    notes.push(node.id + ': no part_role recorded on its enclosing part (goal data unit part with a role) or above it; no part-role rule text injected')
  }
  if (node.unit === 'paragraph') { d.paragraph_role = node.role; d.shape = node.shape }
  if (node.unit === 'sentence') { d.sentence_role = node.role; d.paragraph_role = parent && parent.role; d.shape = parent && parent.shape }
  d.genre = genreOf(node)
  if (node.math || anc.some(n => n.math && n.unit === 'paragraph')) d.math = 'yes'
  return Object.assign(d, extra || {})
}
// critic files live in academic-critique; a writer in the author's voice also gets its wording and punctuation norms
const brief_spec = (d, run) => {
  const spec = [[d.actor === 'critic' ? 'academic-critique' : 'academic-writing', d]]
  if (d.actor === 'writer' && d.voice) spec.push(['academic-critique', d])
  return run ? spec.concat([['orchestrator', run]]) : spec
}
