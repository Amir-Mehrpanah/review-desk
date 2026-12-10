// ---------------------------------------------------------------- review page: post angles, read choices
// The review desk shows the plan tree with each node's goal data (`publish --plan-only` rereads them). The
// contract, all through the desk's CLI (DESK.config, when given, goes before the command as --config):
//   angles add PROJECT plan:<id> "label: summary" --outline TEXT --round N --rank K --ref <angle id>
//       prints `UNIT: N proposal(s); added ID`
//   publish PROJECT --plan-only                 after the tree is saved, so the page shows the new state
//   angles status PROJECT UNIT... --json        {units: [{unit, chosen, proposal, statement, outline, proposed_by,
//                                                chosen_by, edited, ref, round, comments: [{id, author, text}]}]}
//   plan status PROJECT ID trial                a paragraph the loop has written: its plan status (the plans tool,
//                                                the desk's one writer of it); the desk rereads the plan

const shq = s => "'" + String(s).replace(/'/g, "'\\''") + "'"

async function deskPost(nodes) {
  if (!nodes.length) return
  if (!DESK.project) {
    notes.push('no args.desk.project: the angles are only in the goal data of ' + nodes.map(n => n.id).join(', '))
    for (const n of nodes) { n.rounds = (n.rounds || []).concat(n.pending_round); delete n.pending_round }
    return
  }
  const q = shq
  const cmds = []
  for (const n of nodes) n.pending_round.angles.forEach((a, i) => {
    cmds.push(deskCmd() + ' angles add ' + q(DESK.project) + ' ' + q(deskUnit(n)) + ' ' + q(a.label + ': ' + a.summary) +
      ' --outline ' + q('Axis: ' + a.axis + '\nForegrounds: ' + a.foregrounds + '\nGives up: ' + a.gives_up) +
      ' --round ' + a.round + ' --rank ' + (a.rank || i + 1) + ' --ref ' + q(a.id))
  })
  const r = await call('Run these commands in order; each prints `UNIT: N proposal(s); added ID`. Do nothing else.\n\n' + cmds.join('\n') +
    '\n\nReturn, for every command in order, the unit and the added id.',
    { label: 'post angles (' + nodes.length + ' units)', phase: 'Save', model: 'haiku', effort: 'low',
      schema: { type: 'object', required: ['added'], properties: { added: { type: 'array', items: { type: 'object', required: ['unit', 'id'],
        properties: { unit: { type: 'string' }, id: { type: 'string' } } } } } },
      dry: () => ({ added: nodes.flatMap(n => n.pending_round.angles.map((a, i) => ({ unit: deskUnit(n), id: 'a-dry-' + n.id + '-' + i }))) }) })
  for (const n of nodes) {
    const ids = r.added.filter(x => x.unit === deskUnit(n)).map(x => x.id)
    n.pending_round.angles.forEach((a, i) => { a.desk_id = ids[i] || null })
    n.rounds = (n.rounds || []).concat(n.pending_round)
    delete n.pending_round
  }
}

const CHOICES = { type: 'object', required: ['units'], properties: { units: { type: 'array', items: { type: 'object', required: ['unit', 'chosen', 'comments'],
  properties: {
    unit: { type: 'string' },
    chosen: { type: 'boolean' },
    proposal: { type: 'string' }, statement: { type: 'string' }, outline: { type: 'string' },
    proposed_by: { type: 'string' }, chosen_by: { type: 'string' }, edited: { type: 'boolean', description: 'a reviewer edited the chosen proposal' },
    ref: { type: 'string', description: 'the angle id in the goal data the chosen proposal was posted for' }, round: { type: 'integer' }, time: { type: 'string' },
    comments: { type: 'array', items: { type: 'object', required: ['id', 'author', 'text'],
      properties: { id: { type: 'string' }, author: { type: 'string' }, text: { type: 'string' } } } },
  } } } } }

// After the goal data is saved: the desk rereads the plan tree and its goal data without a TeX build.
async function deskRefresh() {
  if (!DESK.project) return
  const r = await call('Run, and do nothing else:\n\n    ' + deskCmd() + ' publish ' + shq(DESK.project) + ' --plan-only\n\n' +
    'Return ok (whether it exited with status 0) and its last line of output.',
    { label: 'refresh review page', phase: 'Save', model: 'haiku', effort: 'low',
      schema: { type: 'object', required: ['ok'], properties: { ok: { type: 'boolean' }, output: { type: 'string' } } },
      dry: () => ({ ok: true, output: 'dry' }) })
  if (!r.ok) notes.push('the review page was not refreshed (' + (r.output || 'publish --plan-only failed') + '); the angles are posted, ' +
    'and run `' + deskCmd() + ' publish ' + DESK.project + ' --plan-only` to show them')
}

async function deskRead(nodes) {
  if (!nodes.length || !DESK.project) return []
  const units = nodes.map(deskUnit)
  return (await call('Run, and do nothing else:\n\n    ' + deskCmd() + ' angles status ' + shq(DESK.project) + ' ' + units.map(shq).join(' ') + ' --json\n\n' +
    'It prints JSON of the form {"units": [...]}. Return that object exactly as printed, every field and every comment text copied ' +
    'character for character.',
    { label: 'read angle choices', phase: 'Load', model: 'haiku', effort: 'low', schema: CHOICES,
      dry: () => ({ units: nodes.map(n => dryChoice(n)) }) })).units
}

function dryChoice(n) {
  const c = A.dryRunChoices || {}
  const pick = c[n.id] != null ? c[n.id] : c['*']
  if (pick == null) return { unit: deskUnit(n), chosen: false, comments: [] }
  if (typeof pick === 'string') return { unit: deskUnit(n), chosen: false, comments: [{ id: 'c-dry', author: 'user', text: pick }] }
  const all = anglesOf(n)
  const a = all[pick] || all[0]
  return { unit: deskUnit(n), chosen: true, proposal: a.desk_id, ref: a.id, statement: madeHere(a) ? a.label + ': ' + a.summary : a.id, outline: '', proposed_by: 'Claude', edited: false, comments: [] }
}

// A paragraph the loop has written goes on trial: its plan node's status (front matter `status:`, the plan status,
// never goal.status) becomes trial through the review desk (`plan status`), once its writer loop has run. A refusal
// is a run note, never a stop.
async function deskTrial(node) {
  if (!DESK.project || node.plan_status === 'trial' || isDone(node)) return      // a done node is never changed
  const r = await call('Run this one command and do nothing else:\n\n    ' + deskCmd() + ' plan status ' + shq(DESK.project) + ' ' + shq(node.id) + ' trial\n\n' +
    'Return ok (whether it exited with status 0) and its output.',
    { label: 'plan status ' + node.id + ' trial', phase: 'Save', model: 'haiku', effort: 'low',
      schema: { type: 'object', required: ['ok'], properties: { ok: { type: 'boolean' }, output: { type: 'string' } } },
      dry: () => ({ ok: true, output: node.id + ': ' + (node.plan_status || 'none') + ' -> trial' }) })
  if (r.ok) { node.plan_status = 'trial'; return }
  notes.push(node.id + ': written, but its plan status is not trial (' + (r.output || 'plan status failed') + '); run `' + deskCmd() +
    ' plan status ' + DESK.project + ' ' + node.id + ' trial`')
}
