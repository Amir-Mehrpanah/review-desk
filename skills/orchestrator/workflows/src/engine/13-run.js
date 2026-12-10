// ---------------------------------------------------------------- run
if (A.selfTest && A.selfTest.resave) { STATE = await load(A.selfTest.units || [], A.selfTest.partial || []); if (A.selfTest.mutate) A.selfTest.mutate(STATE, { copyGoalKey }); await save('self-test'); return { unsaved, agents: spent, summary: toStore() } }
// a new section under args.parent with the given paragraphs (goals, or goal fields): its plan nodes made, then (selfTest.draft: one text per
// paragraph) the drafts placed, saved, with the real commands
if (A.selfTest && A.selfTest.place) {
  STATE = await load([], [A.parent])
  const node = Object.assign({ title: A.heading, plan_status: 'trial', unit: 'section', goal: A.goal, goal_source: 'user', status: 'decomposed', file: A.file, heading: A.heading, after: A.afterNode })
  const err = await createRoot(node, STATE.nodes.get(A.parent))
  if (err) return { error: err }
  // a paragraph is its goal, or {goal, heading, ...}: its goal fields
  node.children = A.selfTest.place.map((g, k) => Object.assign({ id: node.id + '/' + (k + 1), unit: 'paragraph', goal_source: 'parent', status: 'goal-set', file: A.file }, typeof g === 'string' ? { goal: g } : g))
  const r = await scaffold(node)
  const placed = []
  for (const [k, text] of (A.selfTest.draft || []).entries()) if (node.children[k]) placed.push(await placeDraft(node.children[k], text))
  node.status = r.done ? 'scaffolded' : 'scaffold-failed'
  await save('self-test')
  await releaseLocks()
  return { id: node.id, children: node.children.map(c => c.id), done: r.done, reason: r.reason, placed, unsaved }
}
// the paragraph args.unit, its marker bare in its file, gets the draft selfTest.bare with the real commands
if (A.selfTest && A.selfTest.bare) {
  STATE = await load([A.unit], [])
  const node = STATE.nodes.get(A.unit)
  const wasBare = !!node.bare
  const error = await placeDraft(node, A.selfTest.bare)
  await releaseLocks()
  return { wasBare, error, place: node.place, notes }
}
if (A.selfTest) return { sha256: sha256(utf8(A.selfTest.text || '')) }
// a halted run ends with its defect, whatever the steps after it did with their failed calls
let out
// every exit the engine controls releases the run's file locks (finish() on the normal one)
try { out = await main(LEVEL) } catch (e) { await releaseLocks(); throw halted || e }
if (halted) { await releaseLocks(); throw halted }
return out
