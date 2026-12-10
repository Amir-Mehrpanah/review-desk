// ---------------------------------------------------------------- entry

async function main(LEVEL) {
  if (!ROOT || !PLANS) throw new Error('args.root (absolute project root) and args.plansDir (absolute plan tree folder) are required')
  phase('Load')
  const summary = { paragraphs: [], units: [] }
  if (LEVEL === 'revise-paragraph') return reviseEntry(summary)
  if (!DESK.project) throw new Error('args.desk.project is required: the review desk sets the plan status of a written paragraph')
  let node
  if (A.unit) {
    // an existing plan node: its goal data, or, for a node without any, a goal from args
    STATE = await load([A.unit], [])
    node = STATE.nodes.get(A.unit)
    if (node.unit && node.unit !== LEVEL) throw new Error(A.unit + ' is a ' + node.unit + ', not a ' + LEVEL)
    if (!node.status) {
      if ((node.children || []).length && LEVEL !== 'paragraph') throw new Error(A.unit + ' already has plan children and no goal data: the loop plans no ' +
        'children beside existing ones; revise its paragraphs with revise-paragraph')
      if (!A.goal) throw new Error('args.goal (the user\'s words: what this ' + LEVEL + ' must say) is required: ' + A.unit + ' has no goal yet')
      if (LEVEL !== 'paragraph' && HEADING[LEVEL] && !A.label) throw new Error('args.label (the \\label of its heading in the file) is required for an existing ' + LEVEL)
      Object.assign(node, await rootFields(LEVEL, node), LEVEL === 'paragraph' ? {} : { heading_placed: !!A.label, label: A.label })
    }
  } else {
    // a new unit under args.parent: its plan node is made before anything else
    if (!A.parent) throw new Error('args.parent (the plan node the new ' + LEVEL + ' goes under) or args.unit (an existing plan node) is required')
    if (!A.goal) throw new Error('args.goal (the user\'s words: what this ' + LEVEL + ' must say) is required for a new unit')
    STATE = await load([], [A.parent])
    await lockFiles([A.file], 'new ' + LEVEL + ' under ' + A.parent)     // before the new unit is placed in it
    const parent = STATE.nodes.get(A.parent)
    node = Object.assign({ title: A.heading || A.goal, plan_status: 'trial' }, await rootFields(LEVEL, null), { heading_placed: false })
    if (!ctxHolder(parent)) node.context = { motivation: A.motivation, reader: A.reader, genre: A.genre }
    else if (A.motivation || A.reader) notes.push('the context above ' + A.parent + ' is kept; args.motivation and args.reader were not used')
    const err = await createRoot(node, parent)
    if (err) throw new Error('the new ' + LEVEL + ' could not be made: ' + err)
  }
  if (isDone(node)) {
    refuseDone(node, 'not written')
    summary.refused = [node.id]
    return finish(node, [], summary)
  }
  // a paragraph not drafted yet has no marker line, or a bare one: it enters its file with its first draft
  const unplaced = [node].concat(leaves(node)).filter(n => n.unit === 'paragraph' && !n.place && !isDone(n) && ledgerOf(n.id).rounds > 0)
  if (unplaced.length) throw new Error('no paragraph below a marker line `% plan: <id>` (none, more than one, or a bare one after drafted rounds) for ' +
    unplaced.map(n => n.id).join(', '))
  // every file the run will write, before any agent writes: the unit's own and those of its loaded descendants
  await lockFiles([...STATE.nodes.values()].filter(n => !n.partial).map(n => n.file), node.id)
  const waiting = await walk(node, summary)
  return finish(node, waiting, summary)
}

// the goal fields of a unit the run starts from args; a part or section keeps its file, a placed paragraph's file is its marker's
async function rootFields(LEVEL, existing) {
  const placed = existing && (existing.place || existing.bare)
  if (LEVEL !== 'document' && !A.file && !placed) throw new Error('args.file (LaTeX file, relative to args.texRoot) is required for a ' + LEVEL)
  // position, parent_position and part_role are read off the plan tree (desc); a part_role given in args.descriptor
  // is the user's record. The classifier gives only the judgement dimensions the descriptor leaves open: the unit's
  // own role (a part's is its part_role) and a paragraph's shape, with genre and math when not given.
  const d = Object.assign({}, A.descriptor || {})
  const judged = LEVEL === 'part' ? ['part_role'] : LEVEL === 'paragraph' ? ['paragraph_role', 'shape'] : []
  if (A.classify !== false && judged.some(k => !d[k])) {
    const c = await classify('Write a ' + LEVEL + ': ' + A.goal, 'File ' + A.file + '. ' + (A.motivation || ''))
    for (const k of judged.concat(['genre', 'math'])) if (d[k] == null && c[k] != null) d[k] = c[k]
  }
  const f = { unit: LEVEL, goal: A.goal, goal_source: 'user', status: 'goal-set', file: placed ? existing.file : A.file, heading: A.heading, after: A.afterNode,
    part_role: LEVEL === 'part' ? undefined : (A.descriptor || {}).part_role, genre: A.genre || d.genre,
    role: LEVEL === 'part' ? d.part_role : LEVEL === 'paragraph' ? d.paragraph_role : undefined,
    shape: LEVEL === 'paragraph' ? d.shape : undefined, math: A.math || d.math === 'yes' || undefined,
    budget: A.budget == null ? undefined : Number(A.budget) }
  for (const k of Object.keys(f)) if (f[k] === undefined) delete f[k]
  return f
}

const SETUP_OUT = { type: 'object', required: ['takeaway', 'requests', 'terms', 'removed', 'user_sentences', 'decisions', 'math'], properties: {
  takeaway: { type: 'string', description: 'the paragraph\'s takeaway: one declarative sentence about its content, what the reader must come away with ' +
    '(derived from the paragraph text unless a takeaway is given). Never an instruction or the edit task; that belongs in requests' },
  requests: { type: 'array', items: { type: 'string' }, description: 'the edit task: the user\'s requests and % comments, verbatim' },
  terms: { type: 'array', items: { type: 'string' } }, removed: { type: 'array', items: { type: 'string' } },
  user_sentences: { type: 'array', items: { type: 'string' } }, decisions: { type: 'array', items: { type: 'string' } }, math: { type: 'boolean' } } }
const reviseList = () => A.paragraphs || (A.unit ? [{ unit: A.unit, purpose: A.purpose, requests: A.requests, previous: A.previous, descriptor: A.descriptor }] : [])

async function reviseEntry(summary) {
  let list = reviseList()
  if (!list.length || list.some(p => !p.unit)) throw new Error('revise-paragraph needs args.paragraphs [{unit, purpose?, requests?}] or args.unit: plan node ids')
  // a revision loads only its own paragraphs in full; each must be placed by exactly one marker before any agent works on it
  STATE = await load(list.map(p => p.unit), [])
  // a unit with plan status done is never written: it is left out and named in the result
  const refused = list.filter(p => STATE.nodes.get(p.unit) && isDone(STATE.nodes.get(p.unit))).map(p => p.unit)
  for (const id of refused) refuseDone(STATE.nodes.get(id), 'not revised')
  summary.refused = refused
  list = list.filter(p => !refused.includes(p.unit))
  const unplaced = list.filter(p => !STATE.nodes.get(p.unit).place || STATE.nodes.get(p.unit).unit !== 'paragraph')
  if (unplaced.length) throw new Error('not a paragraph placed by one marker line `% plan: <id>`: ' + unplaced.map(p => p.unit).join(', '))
  await lockFiles(list.map(p => STATE.nodes.get(p.unit).file), list.map(p => p.unit).join(','))
  budget_check([list.length * (COST.paragraph[0] + 2), list.length * (COST.paragraph[1] + 2)], 'revising ' + list.length + ' paragraph(s)')
  const nodes = []
  const setupFailed = {}
  phase('Load')
  await parallel(list.map((p, i) => async () => {
    const node = STATE.nodes.get(p.unit)
    node.status = node.status || 'goal-set'
    // two fields, never mixed: the goal is the paragraph's takeaway (what it says); the edit task is the requests.
    // Whether a takeaway is one is the critics' judgement, not code's: a purpose given replaces the recorded goal, and
    // a recorded goal stays in the goal file (the set-up agent reads it there).
    const requests = [].concat(p.requests || A.requests || [])
    const purpose = p.purpose
    const recorded = field(node, 'goal')
    const given = purpose || recorded
    // set-up: the task record (takeaway, verbatim requests and % comments, terms, removed tokens, user sentences, decisions)
    const si = await relay([['orchestrator', { step: 'setup', scale: list.length > 1 ? 'batch' : 'single', agents: 'subagents' }], ['academic-writing', { run_step: 'setup' }]],
      node.id, 'setup ' + node.id, 'Load')
    let rec
    try {
      rec = await role('set-up agent', si, [
        ['Paragraph', where(node)], ['Takeaway given (return it unchanged)', given], ['User requests, verbatim (the edit task; never the takeaway)', requests.length ? requests : null],
        ['Previous version, if the user edited it', p.previous], ['Project terms file', A.termsFile],
      ], 'Read the paragraph and its section. Return the task record. Do not edit anything.',
      { label: 'setup ' + node.id, phase: 'Load', schema: SETUP_OUT,
        dry: () => ({ takeaway: typeof given === 'string' ? given : 'Dry: X explains Y.', requests, terms: [], removed: [], user_sentences: A.dryUserSentences || [], decisions: [], math: false }) })
    } catch (e) { node.status = 'setup-failed'; setupFailed[i] = e.message; return }
    if (purpose) { node.goal = purpose; node.goal_source = 'user' }
    else if (!recorded) { node.goal = rec.takeaway; node.goal_source = 'setup' }
    node.requests = rec.requests
    node.math = node.math || rec.math
    // position, parent_position and part_role are read off the plan tree (desc). The judgement dimensions come from
    // the recorded goal data, else the descriptor given, else the classifier
    const told = p.descriptor || A.descriptor || {}
    node.role = node.role || told.paragraph_role; node.shape = node.shape || told.shape
    node.part_role = node.part_role || told.part_role
    const d = !node.role || !node.shape
      ? await classify('Revise this paragraph: ' + where(node) + '. Takeaway: ' + (node.goal !== undefined ? node.goal : rec.takeaway), 'Requests: ' + rec.requests.join(' | ')) : {}
    node.role = node.role || d.paragraph_role; node.shape = node.shape || d.shape
    if (!ctxOf(node).genre && !node.genre && (told.genre || A.genre || d.genre)) node.genre = told.genre || A.genre || d.genre
    nodes[i] = { node, rec }
  }))
  reindex()
  // a paragraph whose set-up failed is left out and reported, never run without its task record
  list.forEach((p, i) => { if (!nodes[i]) notes.push('set-up failed, paragraph not revised: ' + p.unit + (setupFailed[i] ? ' (' + setupFailed[i] + ')' : '')) })
  phase('Write')
  const res = await lanes(nodes.filter(Boolean).map(x => x.node), n => {
    const { rec } = nodes.find(x => x && x.node === n)
    // each paragraph is saved as soon as it ends, so a run that stops early keeps every finished ledger
    return paragraphLoop(n, { mode: 'revise', requests: rec.requests, terms: rec.terms, removed: rec.removed, userSentences: rec.user_sentences,
      decisions: rec.decisions, scale: nodes.length > 1 ? 'batch' : 'single' }).then(async res => { await save('paragraph ' + n.id); return res })
  })
  summary.paragraphs.push(...res)
  await save('end')
  return finish(null, [], summary)
}

async function finish(node, waiting, summary) {
  await releaseLocks()           // the run writes no file after this
  if (unsaved) notes.push('NOT SAVED (' + unsaved.why + '): the pending ops are in the result under unsaved.ops; save them to a file and run `' +
    WFSTORE + ' apply ' + PLANS + ' FILE SHA256` by hand')
  const touched = [...STATE.nodes.values()].filter(n => !n.partial).map(n => n.id)
  const base = { unit: node ? node.id : null, plans: PLANS, goal_files: touched.map(id => PLANS + '/' + id + '.goal.json'), agents: spent, notes,
    relay: deliveries.map(d => ({ node: d.node, label: d.label, request: d.request, hash: d.hash })) }
  if (unsaved) base.unsaved = unsaved
  if (summary.refused && summary.refused.length) base.refused = summary.refused
  if (DRY) { base.store = toStore(); base.ops = dryOps }
  if (waiting.length) {
    return Object.assign(base, {
      status: 'waiting-for-angle-choice',
      waiting: waiting.map(n => ({ node: n.id, unit: n.unit, desk_unit: deskUnit(n), goal: n.goal !== undefined ? n.goal : goalFile(n.id) + ' (goal.goal)', angles: anglesOf(n).map(a => madeHere(a) ? a.id + ' ' + a.label : a.id) })),
      progress: summary,
      resume: 'Choose an angle for each waiting unit on the review page (or comment on the unit to ask for variants), then run the same workflow ' +
        'again with args.unit = ' + (node && node.id) + ' (a new unit now has its plan node) and a new args.nonce; do not pass resumeFromRunId.',
    })
  }
  // checks before the report: nothing committed during the run
  let committed = false
  if (!DRY && STATE_HEAD) {
    const h = await call('Run `git -C ' + ROOT + ' rev-parse HEAD` and return the hash.', { label: 'head check', phase: 'Report', model: 'haiku', effort: 'low',
      schema: { type: 'object', required: ['head'], properties: { head: { type: 'string' } } } })
    committed = h.head !== STATE_HEAD
  }
  phase('Report')
  const ri = await relay([['orchestrator', { step: 'report', scale: summary.paragraphs.length > 1 ? 'batch' : 'single', agents: 'subagents' }], ['academic-writing', { run_step: 'report' }]],
    node ? node.id : 'revise', 'report', 'Report')
  // only this run: the paragraphs it touched and the ledger entries of its own rounds
  const ledgers = {}
  for (const p of summary.paragraphs) {
    const L = ledgerOf(p.id)
    ledgers[p.id] = { status: p.status, rounds_this_run: (p.from || 1) + '-' + p.rounds, open: p.open,
      entries: L.entries.filter(e => e.round >= (p.from || 1)) }
  }
  const report = await role('reporter', ri, [
    ['Scope', 'Report on this run only: the paragraphs and rounds below. Earlier runs on these paragraphs are not part of it.'],
    ['Run summary', summary], ['Ledgers of the paragraphs touched, this run\'s rounds', ledgers], ['Run notes', notes.concat(committed ? ['a commit was made during the run'] : [])],
    ['Goal data files', base.goal_files], ['Snapshots', SNAP],
  ], 'Write the report to the user as plain text, in the field report.', { label: 'report', phase: 'Report',
    schema: { type: 'object', required: ['report'], properties: { report: { type: 'string' } } }, dry: () => ({ report: 'dry report' }) })
  return Object.assign(base, { status: 'done', progress: summary, report: report.report, committed })
}
