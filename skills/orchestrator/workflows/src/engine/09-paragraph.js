// ---------------------------------------------------------------- the paragraph loop (draft or revise)

// the writer's output keeps the prose (draft, round 1 of a new paragraph) apart from everything it reports (report);
// only draft reaches placeDraft, which refuses a draft that is not prose only (draftProblem)
const WRITER_OUT = { type: 'object', required: ['requests', 'words_before', 'words_after', 'report'], properties: {
  requests: { type: 'array', items: { type: 'object', required: ['item', 'resolution'], properties: { item: { type: 'string' }, resolution: { type: 'string' } } } },
  words_before: { type: 'integer' }, words_after: { type: 'integer' }, parked: { type: 'array', items: { type: 'string' } },
  report: { type: 'string', description: 'everything you report and nothing of the paragraph: the word count against the budget, a fact or point ' +
    'outside the brief you need, with the reason (for the parent to decide), a goal that cannot be met in the length; "" when there is nothing' },
  draft: { type: 'string', description: 'round 1 of a new paragraph only: the paragraph\'s prose as LaTeX and nothing else, one sentence per line: ' +
    'no marker line, no \\paragraph or other heading, no \\label line, no % comment, no word count or note' } } }
const FILTER_OUT = { type: 'object', required: ['outcomes'], properties: { outcomes: { type: 'array', items: { type: 'object', required: ['index', 'outcome'],
  properties: { index: { type: 'integer' }, outcome: { enum: ['apply', 'dropped', 'parked', 'for-user'] }, reason: { type: 'string' }, fix: { type: 'string' } } } } } }
const READ_OUT = { type: 'object', required: ['answers'], properties: { answers: { type: 'array', items: { type: 'object', required: ['question', 'answer'],
  properties: { question: { type: 'string' }, answer: { type: 'string' } } } } } }
const COMPARE_OUT = { type: 'object', required: ['purpose', 'issues'], properties: {
  purpose: { enum: ['match', 'partial', 'mismatch'] },
  issues: { type: 'array', items: { type: 'object', required: ['text', 'route'], properties: {
    text: { type: 'string' }, route: { enum: ['writer', 'planner', 'parked', 'user'] }, sentence: { type: 'string' }, rule: { type: 'string' }, target: { type: 'string' } } } } } }

// another run may write another paragraph of the same file at the same time: a writer changes the file only by exact
// replacements of its own paragraph's text (the Edit tool, refused when the file changed since it was read), never by
// writing the whole file
const EDIT_ONLY = 'Change the file only with the Edit tool, replacing text of this paragraph exactly as the file reads now; never write ' +
  'the whole file (no Write tool, sed, shell redirection or script): another run may be writing another paragraph of it at the same time. ' +
  'When an Edit is refused because the file changed, read it again and redo that Edit.'
const norm = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim().slice(0, 90)

async function paragraphLoop(node, task) {
  const mode = task.mode                         // 'draft' | 'revise'
  const L = ledgerOf(node.id)
  if (isDone(node)) {
    refuseDone(node, 'not written')
    return { id: node.id, status: 'refused-done', rounds: L.rounds, from: L.rounds + 1, open: [] }
  }
  // a new paragraph is not in its file: its first draft is made in the run and enters the file with its marker line,
  // or directly below its bare marker (placeDraft); a run that stops before it leaves the file as it was
  const pending = mode === 'draft' && !node.place && L.rounds === 0
  if (!node.place && !pending) {
    notes.push(node.id + ': no marker line `% plan: ' + node.id + '` in ' + node.file + ' for a paragraph already drafted; not written')
    return { id: node.id, status: 'check-failed', rounds: L.rounds, from: L.rounds + 1, open: ['no marker line'] }
  }
  // cap on this loop's writer rounds: task.maxRounds (a unit check's single round), else args.maxRounds (MAX_ROUNDS)
  const maxRounds = task.maxRounds || MAX_ROUNDS
  const first = L.rounds + 1
  let items = task.items || []
  let tag = pending ? 'none' : 'r' + L.rounds       // 'none': no snapshot, the paragraph is not in the file yet
  let blindDone = 0, status = 'cap'
  const reports = []             // the writer's reports of this loop, for the run report
  if (!pending) await snapshot(node, tag)
  for (let round = first; round < first + maxRounds; round++) {
    L.rounds = round
    // writer
    const step = mode === 'draft' && round === 1 ? 'draft' : 'revise'
    const newDraft = pending && round === 1
    const wd = desc('writer', step, node, VOICE ? { voice: 'author' } : {})
    const wi = await relay(brief_spec(wd), node.id, 'writer ' + step + ' ' + node.id, 'Write')
    const now = new Set(items.map(e => e.id))
    const settled = ledgerView(node.id, e => !now.has(e.id) && e.outcome !== 'taste', 'those whose outcome is not taste')
    const wout = await role('writer', wi, [
      ['Paragraph', node.id + (newDraft ? ', for ' + node.file + ': it is not in the file yet, the engine places your draft there' : ', in ' + where(node))],
      ['Goal of the paragraph', field(node, 'goal')],
      ...briefOf(node),
      ['Run-in heading (the engine writes it above the marker line; never write it yourself)', runIn(node) || (newDraft ? 'none' : null)],
      ['Chosen angle', angleText(node)],
      ...context(node),
      ['Sentence plan (role, topic, stress, goal), in order', sentencePlan(node, ['role', 'topic', 'stress', 'goal'])],
      ['User requests, verbatim', round === first ? task.requests : null],
      ['User terms to keep verbatim', task.terms], ['Tokens the user removed, not to be re-added', task.removed],
      ['User-written sentences', task.userSentences], ['User decisions already made', task.decisions],
      ['Round', newDraft ? 'first draft of a new paragraph: return the paragraph\'s prose as LaTeX in the field draft (one paragraph, no blank line); the engine writes ' +
        'the run-in heading and the marker line above it, so the draft has no heading, \\label, marker or other % line, and no word count: those go in report; edit no file' : 'round ' + round],
      ['Items to apply, nothing else', items.length ? items.map(e => (e.id ? e.id + ': ' : '') + e.text + (e.fix ? ' (fix: ' + e.fix + ')' : '')) : null],
      ['Settled in the ledger, not to be undone', round > 1 ? settled : null],
      ['Scope', newDraft ? 'Write only this paragraph; no file is edited in this round. Do not compile or commit.'
        : 'Edit only this paragraph in ' + node.file + '. No other paragraph, no other file. Do not compile or commit. ' + EDIT_ONLY],
    ], newDraft ? 'Return the draft (prose only), one line per request or item with how it was resolved, the word counts before and after, anything you parked for a neighbour, and in report everything else you have to say.'
      : 'Edit the file in place (the paragraph\'s prose only: leave its marker line and the heading above it as they are), then return one line per request or item with how it was resolved, the word counts before and after, anything you parked for a neighbour, and in report everything else you have to say.',
    { label: 'writer ' + node.id + ' r' + round, phase: 'Write', schema: WRITER_OUT,
      dry: p => { if (/frozen sentence changed/.test(p) && /restored verbatim: % CHECK/.test(p)) log('writer told to restore ' + node.id); return Object.assign({ requests: [], words_before: 0, words_after: 120, report: '' }, newDraft ? { draft: (A.dryDrafts || {})[node.id] || 'Dry draft of ' + node.id + '.' } : {}) } })
    if (wout.report) reports.push('r' + round + ': ' + wout.report)
    node.status = 'written'
    if (newDraft) {
      // the draft enters the file now, with its marker line; the checks below read it there. Nothing is stripped from
      // it: a draft that is not prose only is refused by placeDraft
      const draft = String(wout.draft || '').trim()
      const why = !draft ? 'the writer returned no draft' : /\n\s*\n/.test(draft) ? 'the draft has a blank line, it is more than one paragraph' : await placeDraft(node, draft)
      if (why) {
        status = 'check-failed'
        L.rounds = 0          // nothing was written: the next run drafts again from round 1
        items = [{ text: 'the first draft was not placed: ' + why }]
        notes.push(node.id + ': the first draft was not placed in ' + node.file + ' (' + why + '); the file is unchanged')
        break
      }
    }
    const next = 'r' + round
    // approved text is frozen: after the first draft, a change no request or item asked for is reverted
    // (not in the first draft, nor in the first round of a run that carries user requests: the user asked for a rework)
    const asked = (mode === 'draft' && round === 1) || (round === first && task.requests && task.requests.length) ? null
      : items.map(e => e.text + (e.fix ? ' (fix: ' + e.fix + ')' : ''))
    const mech = await mechanical(node, tag, next, asked)
    if (mech.failed) {
      status = 'check-failed'
      items = [{ text: 'round ' + round + ' was not checked: ' + mech.failed }]
      notes.push(node.id + ' round ' + round + ': ' + mech.failed + '; the paragraph is not done')
      break
    }
    tag = next
    // critics, per step, in parallel
    const steps = ['rules', 'claims'].concat(VOICE ? ['voice'] : []).concat(node.math ? ['math'] : [])
    // the items applied in the last round: this run's, and the file's when that round was the last of an earlier run
    const applied = ledgerView(node.id, e => e.outcome === 'apply' && e.round === round - 1, round === first ? 'those with outcome apply and round ' + (round - 1) : null)
    const ledger = ledgerView(node.id)
    const crit = await parallel(steps.map(s => async () => {
      const extra = Object.assign({}, s === 'voice' ? { voice: 'author' } : {}, mode === 'revise' ? { revise: 'yes' } : {})
      const spec = s === 'math'
        ? [['academic-critique', desc('critic', 'math', node, extra)], ['rigorous-math', { task: 'verify', output: 'report' }]]
        : brief_spec(desc('critic', s, node, extra))
      const ci = await relay(spec, node.id, 'critic ' + s + ' ' + node.id, 'Check')
      const r = await role('critic', ci, [
        ['Paragraph', node.id + ', in ' + where(node)], ['Goal of the paragraph', field(node, 'goal')], ...briefOf(node), ...context(node),
        ['Sentence plan (give the id as target when an item concerns one planned sentence)', sentencePlan(node, ['id', 'role', 'topic', 'stress'])],
        ['User-written sentences', task.userSentences], ['User decisions already made', task.decisions],
        ['Ledger', round > 1 ? ledger : null],
        ['Scope', round > 1 ? { changed_sentences: mech.changed_sentences, check_resolved: applied } : 'the whole paragraph'],
      ], 'Do not edit. Return items tagged BLOCKING or TASTE, and the ids of applied items that are not resolved.',
      { label: 'critic ' + s + ' ' + node.id + ' r' + round, phase: 'Check', schema: ITEMS,
        dry: () => A.dryCriticFail === s ? null : ({ items: round < first + (A.dryRunRounds || 1) - 1 && s === 'rules' ? [{ severity: 'BLOCKING', text: 'dry item r' + round, sentence: 'dry sentence' }] : [], unresolved: [] }) })
      return r && r.items.map(x => Object.assign({ source: s }, x)).concat((r.unresolved || []).map(id => ({ source: s, severity: 'BLOCKING', text: 'unresolved ' + id, repeats: id, reintroduced: true })))
    }))
    // a round counts only when every critic step of it ran: with one missing, the paragraph can neither converge nor
    // go back to the writer on a partial reading, so it stops as critic-failed and the next run takes it up again
    const missing = steps.filter((s, i) => !crit[i])
    if (missing.length) {
      status = 'critic-failed'
      items = missing.map(s => ({ text: 'critic step ' + s + ' did not run in round ' + round + '; the round was not judged' }))
      notes.push(node.id + ' round ' + round + ': critic step ' + missing.join(', ') + ' failed twice; the paragraph is not done')
      break
    }
    let found = crit.filter(Boolean).flat()
    // mechanical failures are facts from the diff: they go to the writer without the filter
    const forced = []
    for (const l of mech.outside_changes) forced.push({ source: 'checks', severity: 'BLOCKING', text: 'change outside the paragraph must be reverted: ' + l })
    for (const k of mech.missing_cites) forced.push({ source: 'checks', severity: 'BLOCKING', text: 'citation key not in the bibliography: ' + k })
    for (const c of mech.new_comments) forced.push({ source: 'checks', severity: 'BLOCKING', text: 'new comment line must go: ' + c })
    for (const c of mech.removed_comments) forced.push({ source: 'checks', severity: 'BLOCKING', text: 'deleted comment line must be restored verbatim: ' + c })
    for (const u of mech.unasked) forced.push({ source: 'checks', severity: 'BLOCKING', sentence: u.first,
      text: 'frozen sentence changed without an item; restore the sentence that now starts "' + u.first + '" to its text in ' + mech.beforeFile + ', verbatim' })
    // the voice norms are binding and measured by code: each flag goes to the writer, a user-written sentence's too
    const ownWords = task.userSentences && task.userSentences.length
      ? '; on a user-written sentence keep the user\'s words and meet the limit by the smallest change (split the sentence, move a clause)' : ''
    // a run of words shared with an included paper is text the document may not reuse: the writer rewords it
    for (const v of mech.verbatim) forced.push({ source: 'checks', severity: 'BLOCKING', text: 'verbatim text from an included paper, reword it in your own words: ' + v })
    // an included paper as the subject of a verb: the authors are the actors, so "we" becomes the subject
    for (const f of mech.voice_flags) forced.push({ source: 'voice-check', severity: 'BLOCKING', text: (/^paper as subject/.test(f)
      ? 'an included paper is the grammatical subject of a verb (W:N-B8): '
      : 'voice norm crossed, bring it within the norm: ') + f + ownWords })
    // per-sentence checks, only when a sentence keeps failing after round one
    if (round > 1) {
      const targets = [...new Set(found.filter(x => x.severity === 'BLOCKING' && x.target).map(x => x.target))]
        .map(id => (node.children || []).find(c => c.id === id)).filter(Boolean).slice(0, 3)
      if (targets.length) log(node.id + ': per-sentence checks on ' + targets.map(s => s.id).join(', '))
      const extra = await parallel(targets.map(sn => async () => {
        const ci = await relay(brief_spec(desc('critic', 'rules', sn, mode === 'revise' ? { revise: 'yes' } : {})), node.id, 'critic sentence ' + sn.id, 'Check')
        const r = await role('critic', ci, [['Sentence', 'the sentence planned as ' + sn.id + ' in ' + where(node)],
          ['Its plan', sentenceOf(node, sn, ['role', 'topic', 'stress', 'goal'])], ['Ledger', ledger]],
          'Do not edit. Return items tagged BLOCKING or TASTE for this sentence only.',
        { label: 'critic sentence ' + sn.id + ' r' + round, phase: 'Check', schema: ITEMS, dry: () => ({ items: [] }) })
        return r.items.map(x => Object.assign({ source: 'sentence', target: sn.id }, x))
      }))
      if (extra.some(x => !x)) {
        status = 'critic-failed'
        items = [{ text: 'a per-sentence critic did not run in round ' + round + '; the round was not judged' }]
        notes.push(node.id + ' round ' + round + ': a per-sentence critic failed twice; the paragraph is not done')
        break
      }
      found = found.concat(extra.flat())
    }
    items = (await filterItems(node, found, round, task)).concat(forced.map(x => record(node.id, x, round, 'apply')))
    if (items.length) { if (round >= first + maxRounds - 1) { status = 'cap'; break } continue }
    // converged on the critics: blind reader, then compare
    if (blindDone >= 2) { status = 'converged'; break }
    blindDone++
    const b = await blind(node, mode)
    if (!b.forWriter.length) { status = b.forPlanner.length ? 'replan' : 'done'; break }
    items = await filterItems(node, b.forWriter.map(t => ({ source: 'blind', severity: 'BLOCKING', text: t })), round, task)
    if (!items.length) { status = b.forPlanner.length ? 'replan' : 'done'; break }
    if (round >= first + maxRounds - 1) { status = 'cap'; break }
  }
  node.status = status === 'done' || status === 'converged' ? 'done' : status
  L.status = node.status
  L.open = items.map(e => e.text)
  L.deliveries = L.deliveries.concat(deliveries.filter(d => d.node === node.id).map(d => ({ label: d.label, request: d.request, hash: d.hash })))
  // one revision record per loop (docs/store.md)
  addRevision(node.id, { mode, from: first, to: L.rounds, status: node.status, open: L.open, requests: task.requests || [] })
  return Object.assign({ id: node.id, status: node.status, rounds: L.rounds, from: first, open: L.open }, reports.length ? { writer_report: reports } : {})
}

// a new ledger entry, numbered after the file's L1..L<base> and this run's; target: the child or sentence it names
// (a unit check routes an item to the paragraph by it)
function record(id, item, round, outcome, reason) {
  const L = ledgerOf(id)
  const e = { id: 'L' + (ledgerBase(id) + L.entries.length + 1), round, source: item.source, severity: item.severity, sentence: item.sentence, target: item.target, text: item.text, outcome, reason, fix: item.fix }
  L.entries.push(e)
  return e
}

async function filterItems(node, found, round, task) {
  const L = ledgerOf(node.id)
  // code drops an item that repeats one of this run's entries in other words of the same text, or that names a ledger
  // entry it repeats (the critics read the file's earlier entries and name them); the filter judges the rest
  const known = new Map(L.entries.map(e => [norm(e.text), e]))
  const fresh = []
  for (const x of found) {
    if (x.severity !== 'BLOCKING') { record(node.id, x, round, 'taste'); continue }
    if (x.repeats && !x.reintroduced && ledgerHas(node.id, x.repeats)) continue
    if (known.has(norm(x.text)) && !x.reintroduced) continue
    if (fresh.some(f => norm(f.text) === norm(x.text))) continue
    fresh.push(x)
  }
  if (!fresh.length) return []
  const fi = await relay([['orchestrator', { step: 'filter', scale: task.scale || 'single', agents: 'subagents' }], ['academic-writing', { run_step: 'filter' }]],
    node.id, 'filter ' + node.id, 'Check')
  const r = await role('filter', fi, [
    ['Paragraph', node.id + ', in ' + where(node)], ['Goal', field(node, 'goal')],
    ['User decisions already made', task.decisions], ['User-written sentences', task.userSentences], ['User requests', task.requests],
    ['Ledger', ledgerView(node.id)],
    ['Items returned this round (index: item)', fresh.map((x, i) => i + ': [' + x.source + '] ' + x.text + (x.sentence ? ' (sentence "' + x.sentence + '")' : ''))],
  ], 'Return one outcome per index: apply (with the fix direction), dropped (with the reason), parked, or for-user.',
  { label: 'filter ' + node.id + ' r' + round, phase: 'Check', schema: FILTER_OUT,
    dry: () => ({ outcomes: fresh.map((x, i) => ({ index: i, outcome: 'apply', fix: 'dry' })) }) })
  const out = []
  fresh.forEach((x, i) => {
    const o = r.outcomes.find(y => y.index === i) || { outcome: 'for-user', reason: 'the filter gave no outcome' }
    const e = record(node.id, Object.assign({}, x, { fix: o.fix }), round, o.outcome, o.reason)
    if (o.outcome === 'apply') out.push(e)
  })
  return out
}

async function blind(node, mode) {
  const ri = await relay([['academic-writing', desc('blind-reader', 'read', node)]], node.id, 'blind read ' + node.id, 'Check')
  const loc = node.unit === 'paragraph' ? where(node) : unitWhere(node)
  const ans = await role('reader', ri, [['Text', loc]], 'Answer the questions in order.',
    { label: 'blind read ' + node.id, phase: 'Check', schema: READ_OUT, dry: () => ({ answers: [{ question: 'q', answer: 'a' }] }) })
  const ci = await relay([['academic-writing', { actor: 'blind-reader', step: 'compare', unit: node.unit }], ['orchestrator', { step: 'blind' }]], node.id, 'blind compare ' + node.id, 'Check')
  const cmp = await role('comparer', ci, [
    ['Unit', node.unit + ' ' + node.id + ' in ' + loc], ['Goal', field(node, 'goal')], ['Chosen angle', angleText(node)],
    ['Children in order (goal, topic, stress)', node.unit === 'paragraph' ? sentencePlan(node, ['id', 'goal', 'topic', 'stress']) : childFields(node, ['goal'])],
    ['Run', mode === 'revise' ? 'revision of existing text' : 'new text'],
    ['Reader answers', ans.answers],
  ], 'Compare and route each issue: writer, planner, parked or user; give the child id as target where one is concerned.',
  { label: 'blind compare ' + node.id, phase: 'Check', schema: COMPARE_OUT, dry: () => ({ purpose: 'match', issues: [] }) })
  const L = ledgerOf(node.id)
  for (const x of cmp.issues.filter(i => i.route === 'parked' || i.route === 'user')) record(node.id, { source: 'blind', severity: 'BLOCKING', text: x.text, sentence: x.sentence }, L.rounds, x.route === 'user' ? 'for-user' : 'parked')
  return { purpose: cmp.purpose, issues: cmp.issues,
    forWriter: cmp.issues.filter(i => i.route === 'writer').map(i => i.text + (i.rule ? ' [' + i.rule + ']' : '')).concat(cmp.purpose === 'mismatch'
      ? ['the reader did not recover the goal' + (node.goal !== undefined ? ': ' + node.goal : ' (goal.goal in ' + goalFile(node.id) + ')')] : []),
    forPlanner: cmp.issues.filter(i => i.route === 'planner') }
}
