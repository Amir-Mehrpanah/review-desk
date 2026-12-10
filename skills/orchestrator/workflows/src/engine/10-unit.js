// ---------------------------------------------------------------- unit check for document, part, section

// Once all children of a unit are written, one critic (step rules at the unit: for a section or subsection the
// critique's text/unit/section.md, the parent review) and the blind reader read the assembled unit; their items go
// back to the paragraphs they name through the revise path. A section or subsection gets one review and at most one
// revision round; a part or document up to MAX_ROUNDS. A done unit is never checked, a done paragraph never revised.
const BRIEF_KEYS = ['goal', 'role', 'narrative', 'heading', 'carries', 'budget', 'facts', 'exclude']
async function unitCheck(node) {
  const L = ledgerOf(node.id)
  if (isDone(node)) { refuseDone(node, 'not checked'); return { id: node.id, status: 'refused-done', rounds: L.rounds } }
  const first = L.rounds + 1
  const record = status => { L.status = status; addRevision(node.id, { mode: 'unit-check', from: first, to: L.rounds, status, open: [], requests: [] }) }
  const reviews = node.unit === 'section' ? 1 : MAX_ROUNDS
  for (let round = first; round < first + reviews; round++) {
    L.rounds = round
    const ci = await relay(brief_spec(desc('critic', 'rules', node)), node.id, 'critic unit ' + node.id, 'Check')
    const nested = liveChildren(node).some(c => c.unit !== 'paragraph')
    const r = await role('critic', ci, [
      ['Unit', node.unit + ' ' + node.id + ', ' + unitWhere(node)], ['Goal', field(node, 'goal')], ['Chosen angle', angleText(node)],
      ['Word budget of the unit', field(node, 'budget')], ...context(node),
      ['Children in order, with the brief each got (carries, budget, facts, exclude) and its run-in heading', childFields(node, BRIEF_KEYS)],
      ['Paragraphs in order, with their briefs', nested ? leaves(node).map(l => fields(l, BRIEF_KEYS)) : null],
      ['Ledger', ledgerView(node.id)],
    ], 'Read the children together against the unit\'s goal and the briefs they got. Do not edit. Return items tagged BLOCKING or TASTE; give the paragraph node id as target for each.',
    { label: 'critic unit ' + node.id + ' r' + round, phase: 'Check', schema: ITEMS, dry: () => ({ items: (A.dryUnitItems || {})[node.id] || [] }) })
    const b = await blind(node, 'draft')
    const found = r.items.concat(b.forWriter.map(t => ({ source: 'blind', severity: 'BLOCKING', text: t })))
      .concat(b.forPlanner.map(x => ({ source: 'blind', severity: 'BLOCKING', text: 'plan: ' + x.text, target: x.target })))
    const items = await filterItems(node, found, round, { scale: 'batch' })
    if (!items.length) { node.status = 'done'; record('done'); return { id: node.id, status: 'done', rounds: round } }
    // route items to the leaf paragraphs they name; paragraphs of one file in order
    const byLeaf = new Map()
    for (const e of items) {
      const leaf = (e.target && find(node, e.target)) || null
      if (leaf && isDone(leaf)) { refuseDone(leaf, 'not revised'); e.outcome = 'for-user'; continue }
      if (!leaf || leaf.unit !== 'paragraph') { notes.push(node.id + ': item with no paragraph target, for the user: ' + e.text); e.outcome = 'for-user'; continue }
      if (!byLeaf.has(leaf)) byLeaf.set(leaf, [])
      byLeaf.get(leaf).push(e)
    }
    const revised = await lanes([...byLeaf.keys()], p => paragraphLoop(p, { mode: 'revise', items: byLeaf.get(p), maxRounds: 1, scale: 'batch' }))
    // a section's one revision round ends its check: done when every revised paragraph converged
    if (reviews === 1) {
      const st = revised.every(x => x && x.status === 'done') ? 'done' : 'cap'
      node.status = st; record(st)
      return { id: node.id, status: st, rounds: round, revised: revised.filter(Boolean).map(x => x.id) }
    }
  }
  node.status = 'cap'
  record('cap')
  return { id: node.id, status: 'cap', rounds: L.rounds }
}

// one lane per file: work on one file runs in order, different files in parallel
async function lanes(nodes, fn) {
  const by = new Map()
  for (const n of nodes) { const k = n.file || '?'; if (!by.has(k)) by.set(k, []); by.get(k).push(n) }
  const res = await parallel([...by.values()].map(list => async () => { const out = []; for (const n of list) out.push(await fn(n)); return out }))
  return res.filter(Boolean).flat()
}
