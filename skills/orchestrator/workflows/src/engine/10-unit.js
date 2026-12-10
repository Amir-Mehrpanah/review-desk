// ---------------------------------------------------------------- unit check for document, part, section

async function unitCheck(node) {
  const L = ledgerOf(node.id)
  const first = L.rounds + 1
  const record = status => { L.status = status; addRevision(node.id, { mode: 'unit-check', from: first, to: L.rounds, status, open: [], requests: [] }) }
  for (let round = first; round < first + MAX_ROUNDS; round++) {      // MAX_ROUNDS rounds per run, as a paragraph's loop
    L.rounds = round
    const ci = await relay(brief_spec(desc('critic', 'rules', node)), node.id, 'critic unit ' + node.id, 'Check')
    const r = await role('critic', ci, [
      ['Unit', node.unit + ' ' + node.id + ', ' + unitWhere(node)], ['Goal', field(node, 'goal')], ['Chosen angle', angleText(node)], ...context(node),
      ['Children in order', childFields(node, ['goal', 'role', 'narrative'])],
      ['Ledger', ledgerView(node.id)],
    ], 'Do not edit. Return items tagged BLOCKING or TASTE; give the paragraph node id as target for each.',
    { label: 'critic unit ' + node.id + ' r' + round, phase: 'Check', schema: ITEMS, dry: () => ({ items: [] }) })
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
    await lanes([...byLeaf.keys()], p => paragraphLoop(p, { mode: 'revise', items: byLeaf.get(p), maxRounds: 1, scale: 'batch' }))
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
