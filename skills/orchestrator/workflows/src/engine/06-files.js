// ---------------------------------------------------------------- files: placement of new units, snapshots, checks (haiku agents)

// A paragraph is placed only by its marker line `% plan: <id>`: the paragraph is the lines below it up to the next
// blank line. A new paragraph is a plan node (`wfstore.py add-unit`, its goal only in the plan data) and enters the
// source only with its first draft: the marker line and the draft are inserted together (placeDraft). A heading and
// \label of a new part or section enter the same way, with the first paragraph drafted under it. A node whose marker
// is already in its file, bare (followed by a blank line or the file's end: node.bare), gets its draft directly below
// that marker, and no second marker line. A run that stops before a draft leaves the source as it was.
const marker = node => '% plan: ' + node.id
// \label{sec:<slug>} (ch: under \chapter) for a heading the loop writes; a nested section's label extends its
// parent section's (sec:<parent slug>:<slug>), so subsections of the same name under two sections stay apart
const slugOf = h => h.toLowerCase().replace(/\\[a-z]+|[{}$]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')
function labelOf(n) {
  const p = parentOf.get(n.id)
  if (n.unit === 'section' && p && p.unit === 'section' && p.label) return p.label + ':' + slugOf(n.heading)
  return (headingOf(n) === '\\chapter' ? 'ch:' : 'sec:') + slugOf(n.heading)
}
const where = node => node.file + ', the paragraph directly below the line `' + marker(node) + '` (up to the next blank line)'
const unitWhere = node => 'the ' + node.unit + (node.heading ? ' headed "' + node.heading + '"' : '') +
  ': its paragraphs are the ones below these marker lines, in order: ' + leaves(node).filter(l => l.place).map(l => l.file + ' `' + marker(l) + '`').join(', ')
const deskCmd = () => DESK.cmd + (DESK.config ? ' --config ' + shq(DESK.config) : '')
const PREFIX = { document: 'd', part: 'c', section: 's', paragraph: 'p' }
// a plan node with a status done is never written, by any path (docs/run.md)
const isDone = n => n.plan_status === 'done'
const DONE_NOTED = new Set()
function refuseDone(n, what) {
  if (!DONE_NOTED.has(n.id + what)) { DONE_NOTED.add(n.id + what); notes.push(n.id + ': plan status done, ' + what + '; a done unit is never written') }
}

const INSERTED = { type: 'object', required: ['ok', 'error', 'sha256'], properties: { ok: { type: 'boolean' }, error: { type: 'string' }, sha256: { type: 'string' } } }
const CREATED = { type: 'object', required: ['results'], properties: { results: { type: 'array', items: { type: 'object', required: ['ok', 'id', 'error'],
  properties: { ok: { type: 'boolean' }, id: { type: 'string' }, error: { type: 'string' } } } } } }

// insert lines into a file (wfstore.py insert: read, anchor and write under the file's short lock, so another run
// writing another paragraph of the file at once loses nothing), checked by their sha256. An item is a string (a line the engine
// writes: heading, label, marker) or [kind, text]: 'text' a line of a writer's draft, which wfstore.py checks again
// (draftProblem), 'above' a line to go directly above a bare marker (its run-in heading)
async function insertLines(node, file, at, items) {
  const its = items.map(t => typeof t === 'string' ? ['line', t] : t)
  const text = its.map(([, t]) => t).join('\n')
  const cmd = WFSTORE + ' insert --plans ' + shq(PLANS) + ' ' + shq(TEX + '/' + file) + ' ' + at.map(shq).join(' ') + its.map(([k, t]) => ' --' + k + ' ' + shq(t)).join('')
  const r = await call('Run this one command and do nothing else:\n\n    ' + cmd + '\n\nIt prints one JSON object; return its fields ok, error and sha256 exactly as printed.',
    { label: 'place ' + node.id, phase: 'Write', model: 'haiku', effort: 'low', schema: INSERTED,
      dry: () => ({ ok: true, error: '', sha256: sha256(utf8(text)) }) })
  if (!r.ok) return { error: r.error || 'insert failed' }
  if (r.sha256 !== sha256(utf8(text))) return { error: 'the lines written to ' + file + ' are not the lines given (sha256 differs); check the file by hand' }
  return {}
}

// commands that each print one id, run in order; the first refusal stops the rest. Returns [{ok, id, error}] in order.
async function createNodes(label, cmds, dryIds) {
  const r = await call('Run these commands one at a time, in order, and do nothing else. Each prints the new node id and exits 0, or ' +
    'prints why it refuses and exits non-zero; after a refusal run none of the rest.\n\n' + cmds.map(c => '    ' + c).join('\n') +
    '\n\nReturn results: one entry per command you ran, in order, with ok (whether it exited 0), id (the id it printed, or "") and error ' +
    '(what it printed when it refused, or "").',
    { label, phase: 'Write', model: 'haiku', effort: 'low', schema: CREATED,
      dry: () => ({ results: dryIds.map(id => ({ ok: true, id, error: '' })) }) })
  return cmds.map((_, k) => r.results[k] && r.results[k].ok && /^[A-Za-z0-9][\w.-]*$/.test(r.results[k].id) ? r.results[k] : { ok: false, id: '', error: (r.results[k] || {}).error || 'not run' })
}

// a unit's plan node, made by wfstore.py add-unit: no text in any source file, its goal in the plan data only, and no
// Source line until its heading is in the file (the desk would otherwise show the node as placed nowhere); `after`
// (a sibling's id) puts it after that sibling, else it is the last child
const addUnitCmd = (parent, u, after) => WFSTORE + ' add-unit ' + shq(PLANS) + ' --parent ' + shq(parent) + ' --unit ' + u.unit +
  ' --title ' + shq(u.unit === 'paragraph' ? String(u.goal || 'paragraph').split(/\s+/).join(' ').slice(0, 80) : u.heading || u.goal) +
  (u.file && u.label ? ' --file ' + shq(u.file) + ' --label ' + shq(u.label) : '') + (after ? ' --after ' + shq(after) : '')
// a new node joins its parent's children where its text goes: after node.after when that is a sibling, else last
function adopt(parent, node) {
  STATE.nodes.set(node.id, node)
  if (parent && !(parent.children || []).includes(node)) {
    const kids = (parent.children || []).slice()
    const i = node.after ? kids.findIndex(c => c.id === node.after) : -1
    kids.splice(i < 0 ? kids.length : i + 1, 0, node)
    parent.children = kids
  }
  reindex()
}

// the run's own new unit, made before anything else so its goal data has a node: only a plan node, no text in the
// source; a paragraph follows args.afterNode in the plan. Returns an error text, or null.
async function createRoot(node, parent) {
  const [r] = await createNodes('add unit under ' + parent.id, [addUnitCmd(parent.id, Object.assign({}, node, { label: node.heading_placed ? node.label : null }), node.unit === 'paragraph' ? node.after : null)],
    [parent.id + '-' + PREFIX[node.unit] + '1'])
  if (!r.ok) return 'the plan node could not be made: ' + r.error
  node.id = r.id
  adopt(parent, node)
  return null
}

// After a unit's decomposition: its new children become plan nodes, in order after the children it keeps. Nothing is
// written to a source file: a paragraph enters its file with its first draft, a heading with its first paragraph. A
// child with plan status done is kept as it is, never re-planned or re-placed.
// the ids a dry run gives new children: the first free number of each unit's prefix, as `add-unit` does
function dryIds(parentId, kids) {
  const used = new Set(STATE.nodes.keys()), n = {}
  return kids.map(c => { let k = n[c.unit] || 0; do k++; while (used.has(parentId + '-' + PREFIX[c.unit] + k)); n[c.unit] = k; used.add(parentId + '-' + PREFIX[c.unit] + k); return parentId + '-' + PREFIX[c.unit] + k })
}
async function scaffold(node) {
  const all = node.children || []
  const kids = all.filter(c => !isDone(c)), kept = all.filter(isDone)
  log('scaffold ' + node.id + ': ' + kids.map(c => c.unit + ' ' + (c.unit !== 'paragraph' && c.heading || c.goal)).join(' | '))
  const res = await createNodes('add units ' + node.id, kids.map(c => addUnitCmd(node.id, c, null)), dryIds(node.id, kids))
  const made = []
  kids.forEach((c, k) => { if (res[k].ok) { c.id = res[k].id; made.push(c) } })
  node.children = kept.concat(made)
  for (const c of made) adopt(node, c)
  if (made.length < kids.length) {
    const failed = res.find(x => !x.ok)
    return { done: false, reason: (kids.length - made.length) + ' of ' + kids.length + ' children could not be made (' + failed.error + ')' }
  }
  return { done: true }
}

// where a paragraph's first draft goes: after the paragraph of the nearest earlier sibling placed in its file (looking
// up through the units above it), else after the \label of its section; the units above it whose heading is not in the
// file yet are the chain, outermost first, their headings written in the same insert
function anchorOf(node) {
  const chain = []
  let cur = node
  for (;;) {
    if (cur.after) return { at: ['--after-node', cur.after], chain }
    const p = parentOf.get(cur.id)
    if (!p) return { at: ['--end'], chain }
    const sibs = liveChildren(p), i = sibs.indexOf(cur)
    for (let j = i - 1; j >= 0; j--) {
      const ls = leaves(sibs[j]).filter(l => (l.place || l.bare) && l.file === node.file)
      if (ls.length) return { at: ['--after-node', ls[ls.length - 1].id], chain }
    }
    if (p.unit === 'document' || !headingOf(p)) return { at: ['--end'], chain }
    if (p.heading_placed && p.label) return { at: ['--after-label', p.label], chain }
    chain.unshift(p)
    cur = p
  }
}

// The first draft of a new paragraph enters its file: the marker line and the draft together (one insert, sha256
// checked), preceded by the headings and labels of the units above it that are not in the file yet. A node whose
// marker is there already, bare, gets only the draft, directly below its marker. Returns an error text, or null.
async function placeDraft(node, draft) {
  if (isDone(node)) return 'plan status done'
  const bad = draftProblem(draft)
  if (bad) return bad
  await lockUnits([node.id], 'draft ' + node.id)
  const text = draft.split('\n').map(t => ['text', t])
  const head = runIn(node)
  if (node.bare) {
    const ins = await insertLines(node, node.file, ['--below-marker', node.id], (head ? [['above', head]] : []).concat(text))
    if (ins.error) return ins.error
    node.place = { file: node.file }
    delete node.bare
    await markPlaced(node, [])
    return null
  }
  const { at, chain } = anchorOf(node)
  const lines = []
  for (const a of chain) {
    if (!a.heading) return 'the ' + a.unit + ' ' + a.id + ' above it has no heading to write'
    a.label = a.label || labelOf(a)
    lines.push(headingOf(a) + '{' + a.heading + '}', '\\label{' + a.label + '}', '')
  }
  if (head) lines.push(head)
  lines.push(marker(node), ...text)
  const ins = await insertLines(node, node.file, at, lines)
  if (ins.error) return ins.error
  node.place = { file: node.file }
  for (const a of chain) a.heading_placed = true
  await markPlaced(node, chain)
  return null
}

// A draft is the paragraph's prose only: the engine writes every heading, label and marker line, and the writer's
// report is a field of its own. The same rule as wfstore.py's draft_problem, checked again there on insert.
const DRAFT_BAD = [[/^\s*%\s*plan:/, 'a `% plan:` marker line'], [/^\s*%/, 'a % comment line'],
  [/^\s*\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\s*[{[]/, 'a heading line'], [/^\s*\\label\{/, 'a \\label line'],
  [/^\s*word count/i, 'a "Word count" line']]
function draftProblem(draft) {
  for (const l of String(draft).split('\n')) for (const [re, what] of DRAFT_BAD) if (re.test(l)) return 'the draft is not prose only: it has ' + what + ' (`' + l.trim().slice(0, 60) + '`)'
  return null
}
// P:S-14: a paragraph's run-in heading is written only when its section or subsection has more than one paragraph
// and the paragraph has a heading (an untitled opener, P:S-15, or a continuation has none); one paragraph alone has none
function runIn(node) {
  const p = parentOf.get(node.id)
  const paras = p ? liveChildren(p).filter(c => c.unit === 'paragraph') : []
  return paras.length > 1 && node.heading ? '\\paragraph{' + node.heading + '}' : null
}

// the plan nodes now name what is in the file: a heading's label as its Source, the paragraph `place: marker` (kept
// when it has it already)
async function markPlaced(node, chain) {
  const cmds = chain.map(a => WFSTORE + ' source ' + shq(PLANS) + ' ' + shq(a.id) + ' --file ' + shq(node.file) + ' --label ' + shq(a.label)).concat([WFSTORE + ' marked ' + shq(PLANS) + ' ' + shq(node.id)])
  const res = await createNodes('mark ' + node.id, cmds, chain.map(a => a.id).concat([node.id]))
  const bad = res.find(x => !x.ok)
  if (bad) notes.push(node.id + ': drafted into ' + node.file + ', but its plan node was not updated (' + bad.error + '); run `' + cmds[res.indexOf(bad)] + '`')
  return null
}

const CHECKS = { type: 'object', required: ['found', 'error', 'words', 'sentences', 'changed', 'outside_changes', 'missing_cites', 'new_comments', 'removed_comments', 'pairs_file',
  'voice_flags', 'verbatim', 'verbatim_skipped'],
  properties: {
    found: { type: 'boolean' }, error: { type: 'string' }, words: { type: 'integer' }, sentences: { type: 'integer' },
    changed: { type: 'array', items: { type: 'object', required: ['id', 'first'], properties: { id: { type: 'string' }, first: { type: 'string' } } } },
    outside_changes: { type: 'array', items: { type: 'string' } }, missing_cites: { type: 'array', items: { type: 'string' } },
    new_comments: { type: 'array', items: { type: 'string' } }, removed_comments: { type: 'array', items: { type: 'string' } },
    pairs_file: { type: 'string' },
    voice_flags: { type: 'array', items: { type: 'string' } },
    verbatim: { type: 'array', items: { type: 'string' } }, verbatim_skipped: { type: 'string' },
  } }
const UNASKED = { type: 'object', required: ['unasked'], properties: { unasked: { type: 'array', items: { type: 'string' } } } }

async function snapshot(node, tag) {
  return call('Run: mkdir -p ' + SNAP + ' && cp ' + shq(TEX + '/' + node.file) + ' ' + SNAP + '/' + node.id + '.' + tag + '.tex\nReturn done=true when it succeeded.',
    { label: 'snapshot ' + node.id, phase: 'Write', model: 'haiku', effort: 'low',
      schema: { type: 'object', required: ['done'], properties: { done: { type: 'boolean' } } } })
}

// The diff, cite, comment and word checks are wfstore.py's, and so is the voice measurement (unit_check.py on the
// paragraph with the run's genre, unless args.voice is false); a model
// only judges, when the text is frozen, which changed sentences no request or item asked for. It reads the sentence
// pairs from the file the check wrote.
// the voice norms of the unit's genre: unit_check.py --genre kappa|thesis; a paper is measured by the default norms.
// The genre goes even with args.voice false: a kappa or thesis paragraph is always checked for an included paper as subject
const voiceGenre = node => ['kappa', 'thesis'].includes(genreOf(node)) ? ' --genre ' + genreOf(node) : ''
// the verbatim check: the project's verbatim gate (args.verbatimGate, a script SCRIPT MAIN.tex [PAPERS_DIR]) on the
// paragraph, with args.papers as its papers folder, else the gate's own default; without a gate it is skipped and
// the run report says so once
const projectPath = p => /^[/~$]/.test(p) ? p : ROOT + '/' + p
const verbatimArgs = () => A.verbatimGate ? ' --verbatim-gate ' + shq(projectPath(A.verbatimGate)) + (A.papers ? ' --papers ' + shq(projectPath(A.papers)) : '') : ''
let verbatimSkipNoted = false
async function mechanical(node, before, after, asked) {
  const snap = t => SNAP + '/' + node.id + '.' + t + '.tex'
  // the document's bibliography: args.bib, else the .bib files its main file declares (args.main, else the one .tex
  // with \documentclass directly in the LaTeX root), never every .bib under the root
  const bib = A.bib && A.bib.length ? A.bib.map(b => ' --bib ' + shq(b)).join('') : A.main ? ' --main ' + shq(TEX + '/' + A.main) : ' --tex-root ' + shq(TEX)
  const r = await call('Run this command and do nothing else:\n\n    ' + WFSTORE + ' check ' + shq(TEX + '/' + node.file) + ' --node ' + shq(node.id) + (NONCE ? ' --plans ' + shq(PLANS) + ' --nonce ' + shq(NONCE) : '') + ' ' + snap(before) + ' ' + snap(after) + bib +
    (VOICE ? ' --voice' : '') + voiceGenre(node) + verbatimArgs() +
    '\n\nIt prints one JSON object; return its fields.',
    { label: 'checks ' + node.id, phase: 'Check', model: 'haiku', effort: 'low', schema: CHECKS,
      dry: () => ({ found: true, error: '', words: 120, sentences: 4, changed: [{ id: 'c1', first: 'dry sentence' }], outside_changes: [], missing_cites: [], new_comments: [],
        removed_comments: A.dryFrozenSlip && after === 'r2' ? ['% CHECK(user) keep'] : [], pairs_file: snap(after) + '.pairs.json',
        voice_flags: VOICE && A.dryVoiceFlag && after === 'r1' ? [A.dryVoiceFlag] : [],
        verbatim: A.verbatimGate && A.dryVerbatim && after === 'r1' ? [A.dryVerbatim] : [],
        verbatim_skipped: A.verbatimGate ? '' : 'no --verbatim-gate given: the paragraph was not checked for text shared with the papers' }) })
  if (!r.found) return { failed: r.error || 'the check could not find the paragraph' }
  if (r.verbatim_skipped && !verbatimSkipNoted) { verbatimSkipNoted = true; notes.push('verbatim check skipped (no args.verbatimGate): ' + r.verbatim_skipped) }
  let unasked = []
  if (asked && r.changed.length) {
    const j = await call('Read the JSON file ' + r.pairs_file + ' (run `cat` on it). It lists the sentences of one paragraph that changed in the last ' +
      'writer round, each with an id, its text before and its text after. The writer was asked for these changes only:\n' + asked.map(t => '- ' + t).join('\n') +
      '\n\nReturn unasked: the ids of the changed sentences that none of the listed changes asks for. A sentence changed only as part of a requested ' +
      'change (split, merged, moved, or reworded because a neighbour changed) is asked for. Change no file.',
      { label: 'frozen ' + node.id + ' ' + after, phase: 'Check', model: 'sonnet', effort: 'low', schema: UNASKED,
        dry: () => ({ unasked: A.dryFrozenSlip && after === 'r2' ? ['c1'] : [] }) })
    unasked = r.changed.filter(c => j.unasked.includes(c.id))
  }
  return { words: r.words, sentences: r.sentences, changed_sentences: r.changed.map(c => c.first), outside_changes: r.outside_changes, missing_cites: r.missing_cites,
    new_comments: r.new_comments, removed_comments: r.removed_comments, voice_flags: r.voice_flags, verbatim: r.verbatim || [], unasked, beforeFile: snap(before) }
}
