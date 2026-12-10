// ---------------------------------------------------------------- planner: goal and angles, decompose, plan check

const ITEMS = { type: 'object', required: ['items'], properties: { items: { type: 'array', items: { type: 'object', required: ['severity', 'text'],
  properties: {
    severity: { enum: ['BLOCKING', 'TASTE'] },
    text: { type: 'string', description: 'the problem and the fix direction, one item' },
    rule: { type: 'string', description: 'the rule id behind it, if the rule text gives one' },
    sentence: { type: 'string', description: 'first five words of the sentence concerned, if one' },
    target: { type: 'string', description: 'node id of the child the item concerns, if any' },
    repeats: { type: 'string', description: 'a ledger id this item repeats, if any' },
    reintroduced: { type: 'boolean', description: 'true only if the latest change brought a ledger item back' },
  } } },
  unresolved: { type: 'array', items: { type: 'string' }, description: 'ids of applied ledger items that are still not resolved' } } }

const ANGLES = { type: 'object', required: ['takeaway', 'goal', 'goal_changed', 'angles'], properties: {
  takeaway: { type: 'object', required: ['text', 'motivation'], properties: {
    text: { type: 'string', description: 'the unit\'s main takeaway, one sentence, stated before any angle' },
    motivation: { type: 'string', description: 'how it follows from the motivation of the document or chapter and the parent\'s goal' } } },
  goal: { type: 'string', description: 'the unit\'s goal: what the reader knows or believes after it, one sentence; sharpened only if needed' },
  goal_changed: { type: 'boolean' }, goal_change: { type: 'string', description: 'what was sharpened and why, when goal_changed' },
  angles: { type: 'array', minItems: 2, maxItems: 4, items: { type: 'object', required: ['label', 'axis', 'summary', 'foregrounds', 'gives_up', 'serves_takeaway'],
    properties: { label: { type: 'string' }, axis: { type: 'string' }, summary: { type: 'string' }, foregrounds: { type: 'string' }, gives_up: { type: 'string' },
      serves_takeaway: { type: 'string', description: 'one line: how directly this angle serves the takeaway; the ranking follows this' } } } } } }

// the unit's place in the document: motivation, reader, enclosing units, siblings; goal data by value or by file and key
function context(node) {
  const anc = ancestors(node)
  const parent = anc[anc.length - 1]
  const sibs = parent ? liveChildren(parent) : []
  const i = sibs.indexOf(node)
  return [
    ['Motivation', ctxField(node, 'motivation')],
    ['Reader', ctxField(node, 'reader')],
    ['Enclosing units, outermost first (goal and chosen angle)', anc.map(n => fields(n, ['goal', 'heading'], { unit: n.unit, angle: angleText(n) }))],
    ['Place among its siblings', parent ? { index: i + 1, of: sibs.length, previous: sibs[i - 1] ? fields(sibs[i - 1], ['goal']) : null,
      next: sibs[i + 1] ? fields(sibs[i + 1], ['goal']) : null, narrative_role: field(node, 'narrative') } : null],
    ['Project terms file', A.termsFile],
    ['Point homes of the document (later entries for an id override earlier ones)', pointsView()],
  ]
}

async function proposeAngles(node, variant) {
  const d = desc('planner', 'angles', node)
  const inj = await relay(brief_spec(d), node.id, 'planner angles ' + node.id, 'Plan')
  let feedback = null, out = null
  let previous = null
  for (let attempt = 1; attempt <= MAX_ROUNDS; attempt++) {
    out = await role('planner', inj, [
      ['Unit', node.unit + ' ' + node.id + (node.heading ? ' "' + node.heading + '"' : '')],
      ['Goal as given' + (node.goal_source === 'user' ? ' (the user\'s words)' : ' by the parent\'s decomposition'), field(node, 'goal')],
      ...context(node),
      ['Round', variant && !variant.rejected ? 'variants: close variants of the angle below that apply the user\'s request and keep the rest of it'
        : 'first: angles that are genuinely different ideas' + (variant ? '; the user rejected the earlier set' : '')],
      ['Angle to vary', variant && !variant.rejected ? angleById(node, variant.base_id) : null],
      ['User request, verbatim', variant ? (variant.request !== undefined ? variant.request : ref(node.id, ['goal.variant_request.request'])) : null],
      ['Previous attempt', previous],
      ['Problems with the previous attempt (a critic\'s BLOCKING items; resolve every one)', feedback],
    ], 'First state the unit\'s main takeaway and how it follows from the motivation; then return the goal (sharpened only if needed) and the angles, ranked by how directly each serves the takeaway.',
    { label: 'planner angles ' + node.id + (attempt > 1 ? ' retry' : ''), phase: 'Plan', schema: ANGLES,
      dry: () => ({ takeaway: { text: 'dry takeaway', motivation: 'dry' }, goal: node.goal, goal_changed: false, angles: [0, 1, 2].map(k => ({ label: 'dry angle ' + k, axis: 'dry', summary: 's', foregrounds: 'f', gives_up: 'g', serves_takeaway: 'd' })) }) })
    const dc = desc('critic', 'plan', node)
    const ci = await relay(brief_spec(dc, { step: 'angles' }), node.id, 'critic angles ' + node.id, 'Plan')
    const chk = await role('critic', ci, [
      ['Unit', node.unit + ' ' + node.id], ['Takeaway stated by the planner', out.takeaway], ['Goal', out.goal], ...context(node),
      ['Proposed angles', out.angles], ['Round', variant ? 'variants of one angle, by request' : 'first round'],
    ], 'Check the goal and the set of angles only (no decomposition exists yet). Return items; BLOCKING only for what must change.',
    { label: 'critic angles ' + node.id, phase: 'Plan', schema: ITEMS, dry: () => ({ items: [] }) })
    const blocking = chk.items.filter(x => x.severity === 'BLOCKING')
    if (!blocking.length) break
    feedback = blocking.map(x => x.text)
    previous = out
    if (attempt === MAX_ROUNDS) notes.push(node.id + ': angles posted with open critic items: ' + feedback.join(' | '))
  }
  node.takeaway = out.takeaway
  if (out.goal_changed) { copyGoalKey(node, 'goal_previous', 'goal'); node.goal = out.goal; node.goal_source = 'sharpened'; node.goal_change = out.goal_change }
  const base = anglesOf(node).length
  const roundNo = (node.rounds || []).reduce((m, r) => Math.max(m, r.round || 0), 0) + 1
  const close = variant && !variant.rejected
  node.pending_round = { round: roundNo, kind: close ? 'variant' : 'first', base: close ? variant.base_id : null, feedback: variant ? (variant.request || null) : null,
    angles: out.angles.map((a, i) => Object.assign({ id: 'A' + (base + i + 1), round: roundNo, rank: i + 1 }, a, close && variant.base_id ? { variant_of: variant.base_id } : {})) }
  node.status = 'angles-proposed'
}

function childSchema(unit, dims) {
  const roleDim = { part: 'part_role', paragraph: 'paragraph_role', sentence: 'sentence_role' }[unit]
  const props = {
    goal: { type: 'string', description: 'one declarative sentence: what this ' + unit + ' establishes, what the reader comes away with; never an instruction' },
    narrative: { type: 'string', description: 'its job among its siblings: what it takes from the one before and hands to the one after' },
    math: { type: 'boolean' }, supports: { type: 'array', items: { type: 'string' } },
  }
  const req = ['goal', 'narrative']
  if (roleDim) { props.role = { enum: dims[roleDim] }; req.push('role') }
  if (unit === 'paragraph') { props.shape = { enum: dims.shape }; req.push('shape') }
  if (unit === 'part' || unit === 'section') { props.heading = { type: 'string' }; req.push('heading') }
  if (unit === 'part') { props.file = { type: 'string', description: 'LaTeX file of this part, relative to the project root' }; req.push('file') }
  if (unit === 'section') props.file = { type: 'string', description: 'only when this section gets its own file' }
  if (unit === 'sentence') { props.topic = { type: 'string' }; props.stress = { type: 'string' }; req.push('topic', 'stress') }
  const out = { type: 'object', required: ['children'], properties: { children: { type: 'array', minItems: 1, items: { type: 'object', required: req, properties: props } } } }
  if (unit !== 'sentence') out.properties.points = POINTS_OUT
  return out
}

// the point homes a decomposition returns: each point this unit argues in full, with the child that is its home;
// a point already in the point homes and homed in this unit is moved to a child by its id
const POINTS_OUT = { type: 'array', description: 'one entry per point this unit argues in full: the child (1-based) that makes it in full; ' +
  'point: the point in one sentence, for a new point; point_id: the id of a point already in the point homes, to move its home to the child',
  items: { type: 'object', required: ['child'], properties: { child: { type: 'integer', minimum: 1 }, point: { type: 'string' }, point_id: { type: 'string' } } } }
// record what a decomposition returned; a later attempt of the same unit replaces its earlier one
function setPoints(node, list, kids) {
  STATE.points = (STATE.points || []).filter(p => p.owner !== node.id)
  ;(list || []).forEach((p, k) => {
    const home = (kids || node.children || [])[p.child - 1]
    if (!home || (!p.point && !p.point_id)) return
    STATE.points.push({ id: p.point_id || node.id + '#' + (k + 1), owner: node.id, point: p.point_id ? undefined : p.point, home })
  })
}

// what a decomposition returns, named in the planner's brief: a section returns either subsections or paragraphs
const CHILD_KIND = { part: 'parts, each with a heading and its own file', section: 'sections, each with a heading', paragraph: 'paragraphs, each with a role and a shape', sentence: 'the sentence plan: one entry per sentence, in order' }
const childKind = node => node.unit !== 'section' ? CHILD_KIND[childUnit(node)] : childUnit(node) === 'section'
  ? 'subsections of this section, each with a heading; each is split into its paragraphs later, so no paragraphs now'
  : 'paragraphs of this ' + levelOf(node) + ', each with a role and a shape; no subsections'

async function decompose(node) {
  const unit = childUnit(node)
  const schema = childSchema(unit, await dims())
  // a subsection is written in its parent's file
  if (node.unit === 'section' && unit === 'section') delete schema.properties.children.items.properties.file
  // a part or section that has no heading yet gets one here, before its scaffold writes it
  const needsHeading = !node.heading && !!headingOf(node)
  if (needsHeading) {
    schema.properties.heading = { type: 'string', description: 'the heading of this ' + node.unit + ' itself: short, in title case like the ' +
      'neighbouring headings in ' + node.file + ', no LaTeX command' }
    schema.required.push('heading')
  }
  const d = desc('planner', 'decompose', node)
  const inj = await relay(brief_spec(d), node.id, 'planner decompose ' + node.id, 'Plan')
  // a child with plan status done is kept as it is: never re-planned, re-placed or returned again
  const kept = (node.children || []).filter(c => isDone(c) && c.unit === unit)
  let feedback = null
  for (let round = 1; round <= MAX_ROUNDS; round++) {
    const out = await role('planner', inj, [
      ['Unit', node.unit + ' ' + node.id + (node.heading ? ' "' + node.heading + '"' : '') + (node.file ? ', file ' + node.file : '')],
      ['Goal', field(node, 'goal')], ['Chosen angle' + (node.angle && node.angle.chosen === 'user' ? ' (the user\'s words)' : ''), angleText(node) || 'none: decompose from the goal'],
      ...context(node),
      ['Children this call returns', childKind(node)],
      ['Children already written, kept as they are (do not return them; the new children follow them)', kept.length ? kept.map(c => ({ id: c.id, goal: field(c, 'goal') })) : null],
      ['Problems with the previous decomposition', feedback],
    ], 'Return the ' + (unit === 'section' && node.unit === 'section' ? 'subsections' : unit + 's') + ' that realise the angle, in order' + (needsHeading ? ', and a heading for this ' + node.unit : '') +
      (unit !== 'sentence' ? '; and under points, for each point this unit argues in full, the child that is its home (a point already in the point homes by its point_id)' : '') + '.',
    { label: 'planner decompose ' + node.id + ' r' + round, phase: 'Plan', schema,
      dry: () => ({ heading: needsHeading ? 'Dry ' + node.unit + ' heading' : undefined, points: unit !== 'sentence' ? A.dryRunPoints : undefined, children: Array.from({ length: (A.dryRunFanout || {})[unit] || 3 }, (_, k) => dryChild(unit, k)) }) })
    if (needsHeading && out.heading) node.heading = out.heading
    // a sentence's id is its paragraph's plus .n<k>; a part, section or paragraph gets its plan id when it is made;
    // positions are read off the tree (positionOf), never stored
    const fresh = out.children.map((c, k) => Object.assign({
      id: unit === 'sentence' ? node.id + '.n' + (k + 1) : node.id + '/' + (k + 1), unit,
      goal_source: 'parent', status: 'goal-set', file: c.file || node.file,
    }, c, { file: c.file || node.file }))
    node.children = kept.concat(fresh)
    reindex()
    if (unit !== 'sentence') setPoints(node, out.points, fresh)
    const dc = desc('critic', 'plan', node)
    const ci = await relay(brief_spec(dc), node.id, 'critic plan ' + node.id, 'Plan')
    const chk = await role('critic', ci, [
      ['Unit', node.unit + ' ' + node.id], ['Goal', field(node, 'goal')], ['Chosen angle', angleText(node)], ...context(node),
      ['Decomposition', node.children.map(c => Object.assign({}, c, { children: undefined, status: undefined }))],
    ], 'Check the decomposition against the goal, the angle and the point homes (those this decomposition returned are in set_this_run, homed in its children). Return items; BLOCKING only for what must change.',
    { label: 'critic plan ' + node.id + ' r' + round, phase: 'Plan', schema: ITEMS, dry: () => ({ items: [] }) })
    const blocking = chk.items.filter(x => x.severity === 'BLOCKING')
    node.plan_rounds = round
    if (!blocking.length) { node.status = 'plan-checked'; return }
    feedback = blocking.map(x => x.text)
  }
  node.status = 'plan-checked'
  node.open_plan_items = feedback
  notes.push(node.id + ': decomposition kept after ' + MAX_ROUNDS + ' rounds with open items: ' + feedback.join(' | '))
}

function dryChild(unit, k) {
  const c = { goal: 'dry goal ' + unit + ' ' + (k + 1), narrative: 'dry' }
  if (unit === 'part') { c.role = 'method'; c.heading = 'Part ' + (k + 1); c.file = 'dry/part' + (k + 1) + '.tex' }
  if (unit === 'section') c.heading = 'Section ' + (k + 1)
  if (unit === 'paragraph') { c.role = 'method'; c.shape = 'point-first' }
  if (unit === 'sentence') { c.role = 'claim'; c.topic = 't'; c.stress = 's' }
  return c
}
