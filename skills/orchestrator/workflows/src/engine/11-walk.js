// ---------------------------------------------------------------- the walk

// a paragraph whose loop stopped failed in this run (draft refused, checks or a critic failed) is taken up by the next
// run, not by the next wave of this one: the same brief would fail the same way
const failedThisRun = new Set()
function leaves(node) { return node.unit === 'paragraph' ? [node] : liveChildren(node).flatMap(leaves) }

function frontier(node, acts) {
  if (isDone(node)) { refuseDone(node, 'not walked'); return acts }
  const askThis = ASK.includes(node.unit)
  if (node.status === 'goal-set') acts.push({ kind: askThis ? 'angles' : (node.unit === 'paragraph' ? 'plan-paragraph' : 'decompose'), node })
  else if (node.status === 'angles-proposed') acts.push({ kind: 'await', node })
  else if (node.status === 'variants-requested') acts.push({ kind: 'variants', node })
  // 'decomposed' is set and placed within one wave; found on load, the run that made it stopped before placing, so decompose again
  else if (node.status === 'angle-chosen' || node.status === 'decomposed') acts.push({ kind: node.unit === 'paragraph' ? 'plan-paragraph' : 'decompose', node })
  else if (['plan-checked', 'critic-failed', 'check-failed'].includes(node.status) && node.unit === 'paragraph' && !failedThisRun.has(node.id)) acts.push({ kind: 'write', node })
  else if (node.status === 'scaffolded') {
    const kids = liveChildren(node)      // a dropped child is not walked
    for (const c of kids) frontier(c, acts)
    if (kids.every(c => isDone(c) || c.status === 'done' || c.status === 'cap' || c.status === 'replan')) acts.push({ kind: 'unit', node })
  }
  return acts
}

async function applyChoices(waiting) {
  const got = await deskRead(waiting)
  for (const n of waiting) {
    const c = got.find(x => x.unit === deskUnit(n))
    if (!c) continue
    const handled = n.handled_comments || []
    if (c.chosen) {
      const mine = anglesOf(n).find(a => a.desk_id === c.proposal || (c.ref && a.id === c.ref))
      n.angle = mine && c.proposed_by === 'Claude' && !c.edited ? { chosen: mine.id } : { chosen: 'user', text: c.statement + (c.outline ? '\n' + c.outline : '') }
      n.status = 'angle-chosen'
      continue
    }
    const fresh = (c.comments || []).filter(x => !handled.includes(x.id) && x.author !== 'Claude')
    if (!fresh.length) continue
    n.handled_comments = handled.concat(fresh.map(x => x.id))
    // what the user's comment asks for is a judgement: an agent with the orchestrator's angle text decides
    const ji = await relay([['orchestrator', { step: 'angles', scale: 'single', agents: 'subagents' }]], n.id, 'angle feedback ' + n.id, 'Load')
    const j = await role('orchestrating agent', ji, [
      ['Unit', n.unit + ' ' + n.id], ['Goal', field(n, 'goal')],
      ['Proposed angles', proposedAngles(n)],
      ['User comments on the unit, verbatim', fresh.map(x => x.text)],
    ], 'Classify the feedback: variants (of one angle, named by id), rejection (new first-round angles), or unclear (ask the user).',
    { label: 'angle feedback ' + n.id, phase: 'Load', dry: () => ({ kind: 'variants', angle: (anglesOf(n)[0] || {}).id }),
      schema: { type: 'object', required: ['kind'], properties: { kind: { enum: ['variants', 'rejection', 'unclear'] },
        angle: { type: 'string' }, question: { type: 'string', description: 'for unclear: the question to ask the user' } } } })
    const request = fresh.map(x => x.text).join('\n')
    if (j.kind === 'unclear') { notes.push(n.id + ': the comment on the angles is unclear; ask the user: ' + (j.question || request)); continue }
    const base = anglesOf(n).find(a => a.id === j.angle)
    // the angle to vary is named by its id; the planner gets it in full from the run or the goal file (angleById)
    n.variant_request = j.kind === 'variants' && base ? { base_id: base.id, request } : { rejected: true, request }
    n.status = 'variants-requested'
  }
}

async function walk(root, summary) {
  let firstWave = true
  for (let wave = 1; wave <= 40; wave++) {
    const acts = frontier(root, [])
    const waiting = acts.filter(a => a.kind === 'await').map(a => a.node)
    if (firstWave && waiting.length) { await applyChoices(waiting); firstWave = false; wave--; continue }
    firstWave = false
    const work = acts.filter(a => a.kind !== 'await')
    if (!work.length) return waiting
    const est = [0, 0]
    for (const a of work) { const c = COST[{ angles: 'angles', variants: 'angles', decompose: 'decompose', 'plan-paragraph': 'decompose', write: 'paragraph', unit: 'unit' }[a.kind]]; est[0] += c[0]; est[1] += c[1] }
    budget_check([est[0] + 2, est[1] + 2], 'wave ' + wave + ' (' + work.map(a => a.kind + ' ' + a.node.id).join(', ') + ')')
    phase('Plan')
    waveResults = 0; waveNulls = 0
    const planning = work.filter(a => ['angles', 'variants', 'decompose', 'plan-paragraph'].includes(a.kind))
    await parallel(planning.map(a => async () => {
      if (a.kind === 'angles') return proposeAngles(a.node)
      if (a.kind === 'variants') { const v = a.node.variant_request; delete a.node.variant_request; return proposeAngles(a.node, v) }
      await decompose(a.node)
      if (a.node.unit !== 'paragraph') a.node.status = 'decomposed'   // sections and up still need their scaffold
    }))
    // a unit decomposed in this wave places its children now, in its file's lane, so every node is a plan node
    // before the wave saves
    phase('Write')
    const fileWork = planning.map(a => a.node).filter(n => n.status === 'decomposed').concat(work.filter(a => a.kind === 'write').map(a => a.node))
    const done = await lanes(fileWork, async n => {
      if (n.status === 'decomposed') {
        const r = await scaffold(n)
        n.status = r.done ? 'scaffolded' : 'scaffold-failed'
        if (!r.done) notes.push(n.id + ': its children were not all placed: ' + r.reason)
        return null
      }
      // written: the paragraph's plan status becomes trial (deskTrial), in its lane, before the wave saves
      return paragraphLoop(n, { mode: 'draft', scale: fileWork.length > 1 ? 'batch' : 'single', requests: A.requests, terms: A.terms })
        .then(async r => {
          if (r.status === 'check-failed' || r.status === 'critic-failed') failedThisRun.add(n.id)
          // a refused first draft wrote nothing: the paragraph is not on trial
          if (r.rounds > 0) await deskTrial(n)
          return r
        })
    })
    summary.paragraphs.push(...done.filter(Boolean))
    if (waveNulls && !waveResults) halt(NOTHING_MSG)   // a wave whose agents all returned nothing
    phase('Check')
    const units = work.filter(a => a.kind === 'unit').map(a => a.node)
    for (const u of units) summary.units.push(await unitCheck(u))      // unit checks may touch several files: one at a time
    const posted = planning.filter(a => a.node.pending_round).map(a => a.node)
    await deskPost(posted)
    await save('wave ' + wave)
    if (posted.length) await deskRefresh()
  }
  notes.push('stopped after 40 waves')
  return []
}
