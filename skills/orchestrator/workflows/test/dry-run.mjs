// Runs the level scripts outside the Workflow tool with stand-in hooks. No model is called.
//   node test/dry-run.mjs           all checks
// 1. syntax and forbidden calls; level scripts in step with src/engine/*.js
// 2. the script's sha256 against node's
// 3. dry runs (args.dryRun): write-section through its two angle pauses to done; a variant request;
//    write-document; revise-paragraph over two files; a refused run over the cap
// 4. the goal data on a real plan tree (wfstore.py summary/apply), the placement of new units with a stub of the
//    review desk's `plan add-node` (test/stub-review-desk.py), and the marker-based check
// 5. rule text: every role brief carries the resolve command with the script's descriptor and no rule text; a wrong
//    manifest hash from a role agent halts the run
// 6. a semi-real run: real relay commands for every manifest and every role brief (hash-checked), one schema-checked
//    summary load, stubbed working agents whose briefs name goal files instead of carrying their text
import { relayStatic } from '../src/relay-static.mjs'
import { readFileSync, writeFileSync, existsSync, mkdtempSync, mkdirSync, readdirSync, rmSync, statSync, utimesSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { execFileSync, spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'

const here = dirname(fileURLToPath(import.meta.url))
const wf = join(here, '..')
const RELAY = join(process.env.HOME, '.claude/skills/relay/scripts/relay.py')
const LEVELS = ['write-document', 'write-part', 'write-section', 'write-paragraph', 'revise-paragraph']
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
let failures = 0
const check = (name, fn) => Promise.resolve().then(fn).then(() => console.log('ok   ' + name), e => { failures++; console.log('FAIL ' + name + '\n     ' + (e.stack || e).toString().split("\n").slice(0, +(process.env.WF_LINES || 4)).join('\n     ')) })

function compile(level) {
  const src = readFileSync(join(wf, level + '.js'), 'utf8')
  assert.match(src, /^export const meta = \{/, 'must begin with export const meta')
  const body = src.replace(/^export const meta = /, 'const meta = ')
  return new AsyncFunction('args', 'agent', 'parallel', 'pipeline', 'phase', 'log', 'workflow', 'budget', body)
}

const parallel = async thunks => Promise.all(thunks.map(t => t().catch(e => { console.log('     (thunk threw: ' + e.message + ')'); return null })))
const pipeline = async (items, ...stages) => Promise.all(items.map(async (it, i) => { let r = it; for (const s of stages) r = await s(r, it, i); return r }))
async function run(level, args, agent = async () => { throw new Error('agent() called in a dry run') }, quiet = true) {
  const lines = []
  // a run that throws carries its log lines on the error
  const res = await compile(level)(args, agent, parallel, pipeline, () => {}, m => { lines.push(m); if (!quiet) console.log('     ' + m) }, async () => { throw new Error('no nesting') }, { total: null })
    .catch(e => { e.lines = lines; throw e })
  return { res, lines }
}

// sectionLevels 1 (a section of paragraphs, the earlier behaviour) unless a check says otherwise
// (the engine's defaults are maxRounds 2 and no angle pause at paragraphs; the earlier checks run with the former ones)
const base = { root: '/tmp/project', plansDir: '/tmp/plans', dryRun: true, desk: { project: 'paper' }, genre: 'paper', sectionLevels: 1,
  maxRounds: 10, askAngles: ['document', 'part', 'section', 'paragraph'] }

await check('level scripts: syntax, meta literal, no Date.now/Math.random, in step with src/engine/*.js', () => {
  const engine = readdirSync(join(wf, 'src/engine')).filter(f => f.endsWith('.js')).sort().map(f => readFileSync(join(wf, 'src/engine', f), 'utf8')).join('\n')
  for (const l of LEVELS) {
    const src = readFileSync(join(wf, l + '.js'), 'utf8')
    assert.ok(src.endsWith(engine), l + '.js is out of date: run node build.mjs')
    assert.ok(src.includes('const RELAY_STATIC = ' + JSON.stringify(relayStatic()) + '\n'), l + '.js carries relay data older than the skills: run node build.mjs')
    assert.doesNotMatch(src, /Date\.now|Math\.random|new Date\(\)/)
    assert.doesNotMatch(src, /user-decisions|catalogue-proposal|research\//, 'no research file may be referenced')
    const meta = src.slice(0, src.indexOf('\n}\n') + 2)
    assert.doesNotMatch(meta, /\$\{|\.\.\./, 'meta must be a pure literal')
    compile(l)
  }
})

await check('sha256 matches node crypto', async () => {
  const text = 'abc é — 𝔼[x]\n'.repeat(37)
  const { res } = await run('write-section', { selfTest: { text } })
  assert.equal(res.sha256, createHash('sha256').update(text, 'utf8').digest('hex'))
})

let state1, state2
// a dry run's result: `store` is the summary the next run loads, `ops` what its saves sent
const S = (res, id) => res.store.nodes.find(n => n.id === id)
// what this run wrote to one node's goal file, folded from its ops
function W(res, id) {
  const d = { goal: {}, rounds: [], revisions: [], ledger: { entries: [], deliveries: [] } }
  for (const o of res.ops.filter(o => o.node === id)) {
    if (o.op === 'goal') { for (const [k, v] of Object.entries(o.copy || {})) d.goal[k] = { copied_from: v }; Object.assign(d.goal, o.set); for (const k of o.unset) delete d.goal[k] }
    else if (o.op === 'set') d[o.key] = o.value
    else if (o.op === 'append' && o.key === 'ledger.deliveries') d.ledger.deliveries.push(...o.items)
    else if (o.op === 'append') d[o.key].push(...o.items)
    else if (o.op === 'ledger') Object.assign(d.ledger, o.fields)
    else if (o.op === 'entry') { const i = d.ledger.entries.findIndex(e => e.id === o.entry.id); if (i < 0) d.ledger.entries.push(o.entry); else d.ledger.entries[i] = o.entry }
  }
  return d
}
const prompts = (lines, label) => lines.filter(l => l.startsWith('[prompt ' + label + ']\n')).map(l => l.slice(l.indexOf('\n') + 1))
await check('write-section run 1: a new section under its parent gets its plan node, a goal and angles, then waits for the choice', async () => {
  const { res, lines } = await run('write-section', Object.assign({}, base, { parent: 'ch', goal: 'Show that X explains Y', file: 'sec/x.tex', descriptor: { part_role: 'method', position: 'body' } }))
  assert.equal(res.status, 'waiting-for-angle-choice')
  assert.equal(res.unit, 'ch-s1')
  assert.deepEqual(res.waiting.map(w => w.node), ['ch-s1'])
  assert.equal(res.waiting[0].desk_unit, 'plan:ch-s1')
  assert.equal(res.waiting[0].angles.length, 3)
  assert.ok(res.resume.includes('nonce') && res.resume.includes('args.unit = ch-s1'))
  assert.ok(lines.some(l => / add unit under ch$/.test(l)), lines.join('\n'))
  assert.equal(W(res, 'ch-s1').context.motivation, undefined)
  assert.deepEqual(S(res, 'ch').children, ['ch-s1'])
  assert.equal(lines.filter(l => / load summary$/.test(l)).length, 1, 'one summary load')
  state1 = res.store
  console.log('     agents: ' + res.agents)
})

const unitArgs = extra => Object.assign({}, base, { unit: 'ch-s1', dryRunStore: state1 }, extra)
await check('variant request: a comment on the unit gives close variants and waits again', async () => {
  const { res } = await run('write-section', unitArgs({ dryRunChoices: { 'ch-s1': 'like A1 but start from the example' } }))
  assert.equal(res.status, 'waiting-for-angle-choice')
  assert.equal(res.waiting[0].angles.length, 6)
  assert.deepEqual(S(res, 'ch-s1').rounds.map(x => x.round), [1, 2])
  const r = W(res, 'ch-s1').rounds      // the run appends its own round only
  assert.deepEqual(r.map(x => [x.round, x.kind, x.base]), [[2, 'variant', 'A1']])
  assert.equal(r[0].angles[0].variant_of, 'A1')
  assert.equal(r[0].feedback, 'like A1 but start from the example')
})

await check('write-section run 2: choice read, decomposed into 5 paragraphs made by the desk, paragraph angles, waits', async () => {
  const { res, lines } = await run('write-section', unitArgs({ dryRunChoices: { 'ch-s1': 1 }, dryRunFanout: { paragraph: 5, sentence: 4 } }))
  assert.equal(res.status, 'waiting-for-angle-choice')
  assert.equal(res.waiting.length, 5)
  assert.deepEqual(S(res, 'ch-s1').goal.angle, { chosen: 'A2' })
  const kids = S(res, 'ch-s1').children
  assert.deepEqual(kids, ['ch-s1-p1', 'ch-s1-p2', 'ch-s1-p3', 'ch-s1-p4', 'ch-s1-p5'])
  assert.ok(kids.every(k => W(res, k).goal.position === undefined), 'a position is read off the tree, never stored')
  assert.ok(kids.every(k => S(res, k).marker === undefined && W(res, k).goal.file === 'sec/x.tex'), 'a new paragraph has no marker and no text in its file yet; its file is in its goal data')
  assert.ok(!lines.some(l => l.startsWith('[dry ') && / place /.test(l)), 'nothing is written to the source before a draft')
  assert.ok(kids.every(k => S(res, k).text_keys.includes('goal') && S(res, k).goal.goal === undefined), 'the summary names the goal text, never carries it')
  assert.ok(lines.some(l => l.startsWith('scaffold ch-s1: ')) && lines.some(l => l.includes('add units ch-s1')))
  state2 = res.store
  console.log('     agents: ' + res.agents)
})

await check('write-section run 3: sentence plans, writers in order, critics, filter, blind reader, unit check, report', async () => {
  const { res, lines } = await run('write-section', unitArgs({ dryRunStore: state2, dryRunChoices: { '*': 0 }, dryRunFanout: { paragraph: 5, sentence: 4 }, dryRunRounds: 2 }))
  assert.equal(res.status, 'done', JSON.stringify(res.notes))
  assert.equal(res.progress.paragraphs.length, 5)
  assert.ok(res.progress.paragraphs.every(p => p.status === 'done' && p.rounds === 2))
  const d = W(res, 'ch-s1-p1')
  assert.equal(d.ledger.entries[0].outcome, 'apply')
  assert.ok(d.ledger.deliveries.length > 0 && d.ledger.deliveries.every(x => /^[0-9a-f]{16}$/.test(x.hash)))
  assert.equal(d.sentences.length, 4)
  assert.equal(d.sentences[0].id, 'ch-s1-p1.n1')
  const rev = d.revisions[d.revisions.length - 1]
  assert.deepEqual([rev.mode, rev.from, rev.to, rev.status], ['draft', 1, 2, 'done'])
  // paragraphs of one file run in order: writer p1 r1 precedes writer p2 r1
  const w = lines.filter(l => / writer ch-s1-p\d r1$/.test(l)).map(l => l.split(' writer ')[1])
  assert.deepEqual(w, ['ch-s1-p1 r1', 'ch-s1-p2 r1', 'ch-s1-p3 r1', 'ch-s1-p4 r1', 'ch-s1-p5 r1'])
  assert.ok(lines.some(l => l.includes('critic unit ch-s1 r1')) && lines.some(l => l.includes('blind read ch-s1')))
  assert.equal(S(res, 'ch-s1').goal.status, 'done')
  // each paragraph enters the file after its writer's first round and before its checks, with its marker
  const at = re => lines.findIndex(l => re.test(l))
  for (const k of [1, 2, 3, 4, 5]) {
    assert.ok(at(new RegExp(' writer ch-s1-p' + k + ' r1$')) < at(new RegExp(' place ch-s1-p' + k + '$')) && at(new RegExp(' place ch-s1-p' + k + '$')) < at(new RegExp(' checks ch-s1-p' + k + '$')), 'place p' + k)
  }
  assert.ok(res.store.nodes.filter(n => /^ch-s1-p\d$/.test(n.id)).every(n => n.marker === 'sec/x.tex'), 'a drafted paragraph is placed')
  // positions read off the tree: the section is ch's only child, its paragraphs opening, body, closing
  const pos = id => W(res, id).ledger.deliveries.find(x => x.label === 'writer draft ' + id).request
  assert.match(pos('ch-s1-p1'), / position=opening parent_position=sole /)
  assert.match(pos('ch-s1-p3'), / position=body parent_position=sole /)
  assert.match(pos('ch-s1-p5'), / position=closing parent_position=sole /)
  assert.ok(res.store.nodes.filter(n => /^ch-s1-p\d$/.test(n.id)).every(n => n.plan_status === 'trial'), 'written paragraphs are on trial')
  console.log('     agents: ' + res.agents + ' (relay deliveries reused from cache: ' + (res.relay.length - lines.filter(l => / relay /.test(l)).length) + ')')
})

// the resolve command of a role brief, and the request in it
const RESOLVE = /\n {4}python3 \$HOME\/\.claude\/skills\/relay\/scripts\/relay\.py resolve ((?:(?! --)[^\n])+)\n/
await check('rule text: every role brief carries the resolve command with the script\'s descriptor; no agent copies rule text', async () => {
  const { res, lines } = await run('write-section', unitArgs({ dryRunStore: state2, dryRunChoices: { '*': 0 }, dryRunFanout: { paragraph: 5, sentence: 4 }, dryRunRounds: 2, dryPrompts: true }))
  assert.equal(res.status, 'done', JSON.stringify(res.notes))
  const all = lines.filter(l => l.startsWith('[prompt '))
  // the descriptors the script resolved: those its manifest agents ran
  const requests = new Set(all.map(l => (l.match(/ resolve (.+) --files-only --format json\n/) || [])[1]).filter(Boolean))
  const roles = all.filter(l => /\]\nYou are the /.test(l))
  assert.ok(roles.length > 50, 'role briefs: ' + roles.length)
  for (const l of roles) {
    const label = l.slice(8, l.indexOf(']\n'))
    const m = l.match(RESOLVE)
    assert.ok(m, 'no resolve command in the brief of ' + label)
    assert.ok(requests.has(m[1]), label + ' runs a descriptor the script did not resolve: ' + m[1])
    assert.equal(l.split('relay.py resolve').length, 2, label + ': one resolve command')
  }
  for (const l of all) {
    assert.doesNotMatch(l, /relay manifest: files=\d/, 'rule text in a prompt')
    assert.doesNotMatch(l, /relay\.py resolve (?:(?!--files-only)[^\n])*--format json/, 'an agent asked for the rule text as JSON: ' + l.slice(0, 300))
  }
  const relayPrompts = all.filter(l => l.startsWith('[prompt relay '))
  assert.ok(relayPrompts.length > 0 && relayPrompts.every(l => / resolve .+ --files-only --format json\n/.test(l) && !/character for character|\btext\b/.test(l)),
    'a relay agent returns only the manifest')
  const w = prompts(lines, 'writer ch-s1-p1 r1')[0].match(RESOLVE)[1]
  assert.match(w, /^academic-writing actor=writer step=draft unit=paragraph position=opening /)
})

await check('rule text: a role agent that returns a different manifest hash halts the run; no agent runs after it', async () => {
  let lines = []
  const args = unitArgs({ dryRunStore: state2, dryRunChoices: { '*': 0 }, dryRunFanout: { paragraph: 5, sentence: 4 }, dryRunWrongHash: 'writer ch-s1-p2 r1' })
  await assert.rejects(compile('write-section')(args, null, parallel, pipeline, () => {}, m => lines.push(m), null, { total: null }),
    /the rules of "writer ch-s1-p2 r1" are not the resolved ones: the agent returned relay hash "0{16}"/)
  const at = lines.findIndex(l => / writer ch-s1-p2 r1$/.test(l))
  assert.ok(at > 0, 'the writer ran')
  // the one call after it releases the run's file locks
  assert.deepEqual(lines.slice(at + 1).filter(l => /^\[dry \d+\]/.test(l)), [lines.find(l => /^\[dry \d+\] unlock ch-s1$/.test(l))], 'agents after the halt: ' + lines.slice(at - 3, at + 8).join(' | '))
})

await check('dead agents: all-null calls halt the run after 8 consecutive nulls or a wave with no result; locks released', async () => {
  let n = 0, lines = []
  const args = unitArgs({ dryRunStore: state2, dryRunChoices: { '*': 0 }, dryRunFanout: { paragraph: 5, sentence: 4 }, dryNull: '^writer' })
  await assert.rejects(compile('write-section')(args, async () => { n++; return null }, parallel, pipeline, () => {}, m => lines.push(m), null, { total: null }),
    /agents return nothing, probably a usage limit.*same nonce/)
  assert.ok(n >= 1 && n <= 8 + 4, 'null calls before the halt: ' + n)
  assert.ok(lines.some(l => /^\[dry \d+\] unlock/.test(l)), 'locks released')
})

await check('heading: a section without one gets it from the decomposition; the scaffold writes heading, label and placeholders', async () => {
  const a = Object.assign({}, base, { parent: 'ch', goal: 'Name the modalities', file: 'sec/m.tex', descriptor: { part_role: 'introduction', position: 'body' } })
  const r1 = await run('write-section', a)
  const { res, lines } = await run('write-section', Object.assign({}, a, { unit: 'ch-s1', dryRunStore: r1.res.store, dryRunChoices: { 'ch-s1': 0 } }))
  assert.equal(S(res, 'ch-s1').goal.heading, 'Dry section heading')
  assert.equal(S(res, 'ch-s1').goal.heading_placed, undefined, 'the heading enters the file with the first drafted paragraph, not at the scaffold')
  assert.ok(lines.includes('scaffold ch-s1: paragraph dry goal paragraph 1 | paragraph dry goal paragraph 2 | paragraph dry goal paragraph 3'), lines.filter(l => l.startsWith('scaffold')).join('\n'))
  // the paragraphs written: the first insert carries the heading and label, the second only its marker and draft
  const w = await run('write-section', Object.assign({}, a, { unit: 'ch-s1', dryRunStore: res.store, dryRunChoices: { '*': 0 }, dryPrompts: true }))
  assert.equal(w.res.status, 'done', JSON.stringify(w.res.notes))
  const ins = prompts(w.lines, 'place ch-s1-p1')[0], ins2 = prompts(w.lines, 'place ch-s1-p2')[0]
  assert.match(ins, /insert .*sec\/m\.tex' '--end' --line '\\subsection\{Dry section heading\}' --line '\\label\{sec:dry-section-heading\}' --line '' --line '% plan: ch-s1-p1' --text 'Dry draft of ch-s1-p1\.'\n/, ins)
  // P:S-14: the untitled opener has no run-in heading; a later paragraph of a section of several gets its \paragraph line above its marker
  assert.match(ins2, /insert .*sec\/m\.tex' '--after-node' 'ch-s1-p1' --line '\\paragraph\{Dry heading 2\.\}' --line '% plan: ch-s1-p2' --text 'Dry draft of ch-s1-p2\.'\n/, ins2)
  assert.equal(S(w.res, 'ch-s1').goal.heading_placed, true)
  assert.equal(S(w.res, 'ch-s1').goal.label, 'sec:dry-section-heading')
  const r3 = await run('write-section', Object.assign({}, a, { heading: 'Data Modalities' }))
  const r4 = await run('write-section', Object.assign({}, a, { unit: 'ch-s1', heading: 'Data Modalities', dryRunStore: r3.res.store, dryRunChoices: { 'ch-s1': 0 } }))
  assert.equal(S(r4.res, 'ch-s1').goal.heading, 'Data Modalities')
  assert.ok(r4.lines.some(l => l.startsWith('scaffold ch-s1: paragraph ')))
  assert.equal(S(r4.res, 'ch-s1').goal.heading, 'Data Modalities')
})

// a stand-in agent that runs the real commands the load, save and placement prompts give, on real files
const sh = cmd => { const r = spawnSync('bash', ['-c', cmd.replaceAll('$HOME', process.env.HOME)], { encoding: 'utf8' }); return { code: r.status, out: (r.stdout + r.stderr).trim() } }
const cmdLines = prompt => prompt.split('\n').filter(l => l.startsWith('    ')).map(l => l.slice(4))
function fileAgent(mangle = () => false) {
  const calls = []
  const agent = async (prompt, o) => {
    calls.push(o.label)
    if (o.label === 'load summary') return Object.assign(JSON.parse(sh(cmdLines(prompt)[0]).out), { head: 'abc' })
    if (o.label.startsWith('load summary piece ')) return JSON.parse(sh(cmdLines(prompt)[0]).out)
    if (o.label.startsWith('save pieces')) {
      for (const [, path, text] of prompt.matchAll(/<<<PART (\S+)>>>\n([\s\S]*?)<<<END>>>/g)) { mkdirSync(dirname(path), { recursive: true }); writeFileSync(path, mangle(path) ? text.replace('"', "'") : text) }
      const out = sh(prompt.match(/`(sha256sum [^`]*)`/)[1]).out.split('\n')
      return { parts: out.map(l => l.match(/^([0-9a-f]{64}) {2}(\S+)$/)).filter(Boolean).map(m => ({ file: m[2], sha256: m[1] })) }
    }
    if (o.label.startsWith('apply ')) {
      const out = sh(cmdLines(prompt)[0]).out.split('\n').filter(l => l.startsWith('{')).pop() || '{}'
      const j = JSON.parse(out); return { ok: j.ok === true, error: j.error || '' }
    }
    if (o.label.startsWith('place ') || o.label.startsWith('lock ') || o.label.startsWith('unlock ')) return JSON.parse(sh(cmdLines(prompt)[0]).out)
    if (o.label.startsWith('add ') || o.label.startsWith('label ') || o.label.startsWith('mark ')) {
      const results = []
      for (const c of cmdLines(prompt)) {
        const r = sh(c)
        results.push({ ok: r.code === 0, id: r.code === 0 ? r.out : '', error: r.code === 0 ? '' : r.out })
        if (r.code !== 0) break
      }
      return { results }
    }
    throw new Error('unexpected agent ' + o.label)
  }
  return { agent, calls }
}
const WFSTORE = join(wf, 'wfstore.py')
const STUB_DESK = 'python3 ' + join(here, 'stub-review-desk.py')
const md = (id, parent, extra = '') => '---\nplan: ' + id + '\nproject: demo\n' + (parent ? 'parent: ' + parent + '\n' : '') + 'status: trial\ntitle: ' + id + '\n' + extra + '---\n\n# ' + id + '\n'
// a plan tree (top > ch > ch-p1, ch-p2) and its LaTeX file with the two paragraphs' markers
function project() {
  const tmp = mkdtempSync(join(tmpdir(), 'wf-plan-'))
  const plans = join(tmp, 'plans'), tex = join(tmp, 'tex')
  mkdirSync(plans); mkdirSync(join(tex, 'sec'), { recursive: true })
  writeFileSync(join(plans, 'top.md'), md('top', null))
  writeFileSync(join(plans, 'ch.md'), md('ch', 'top', 'order: 1\n'))
  writeFileSync(join(plans, 'ch-p1.md'), md('ch-p1', 'ch', 'order: 2\nplace: marker\n'))
  writeFileSync(join(plans, 'ch-p2.md'), md('ch-p2', 'ch', 'order: 1\nplace: marker\n'))
  writeFileSync(join(tex, 'sec/x.tex'), '\\section{X}\n\\label{sec:x}\n% plan: ch-p1\nFirst paragraph, é —.\n\n% plan: ch-p2\nSecond paragraph.\n')
  writeFileSync(join(tmp, 'desk.json'), JSON.stringify({ projects: { demo: { latex_root: tex, plan_dir: plans } } }))
  return { tmp, plans, tex, args: { root: tmp, plansDir: plans, texRoot: tex, nonce: 'test-run', desk: { cmd: STUB_DESK, config: join(tmp, 'desk.json'), project: 'demo' } } }
}

// the sha256 wfstore.py gives a summary (its prune and canonical), to check the engine's against
const pySha = obj => execFileSync('python3', ['-I', '-c', 'import sys, json; sys.path.insert(0, sys.argv[1]); import wfstore as w; ' +
  'print(w.sha(w.canonical(w.prune(json.load(sys.stdin))).encode("utf-8")))', wf], { input: JSON.stringify(obj) }).toString().trim()

await check('summary: control data only (ids, statuses, numbers, key names), self-hashed; the engine loads it in self-hashed pieces, one schema-checked agent each', async () => {
  const P = project()
  writeFileSync(join(P.plans, 'ch.goal.json'), JSON.stringify({ version: 1, node: 'ch', context: { motivation: 'é — the why', genre: 'thesis' },
    goal: { unit: 'section', goal: 'The section text goal', status: 'scaffolded', angle: { chosen: 'user', text: 'the user angle text' }, heading: 'X' },
    rounds: [{ round: 1, kind: 'first', base: null, feedback: null, angles: [{ id: 'A1', label: 'angle label', summary: 'angle summary', desk_id: 'd1' }] }],
    sentences: [], ledger: null, revisions: [], migrated_from: 'writing/thesis-ch1/tree.json#s' }))
  writeFileSync(join(P.plans, 'ch-p1.goal.json'), JSON.stringify({ version: 1, node: 'ch-p1', context: null, goal: { unit: 'paragraph', goal: 'paragraph goal text', file: 'old.tex', math: false, role: ['claim', 'method'] },
    rounds: [], sentences: [{ id: 'ch-p1.n1', role: 'claim', topic: 'topic text', goal: 'sentence goal text' }],
    ledger: { entries: [{ id: 'L1', text: 'x …' }, { id: 'L2', text: 'second item text' }], rounds: 3, status: 'cap', open: [], deliveries: [{ hash: 'h' }] },
    revisions: [{ id: 'r24537223', unit: 'paragraph', anchor: 'Old words', status: 'done' }], migrated_from: 'writing/thesis-ch1/tree.json#r24537223' }))
  writeFileSync(join(P.plans, 'ch-p2.goal.json'), JSON.stringify({ version: 1, node: 'ch-p2', goal: { unit: 'paragraph' } }))
  const out = execFileSync('python3', ['-I', WFSTORE, 'summary', P.plans, P.tex, 'ch']).toString()
  const sm = JSON.parse(out)
  assert.equal(out.trim().split('\n').length, 1, 'one line')
  assert.deepEqual(sm.problems, [])
  assert.equal(sm.sha256, pySha({ problems: sm.problems, nodes: sm.nodes }))
  const N = id => sm.nodes.find(n => n.id === id)
  assert.deepEqual(N('ch').children, ['ch-p1', 'ch-p2'], 'paragraphs placed in one file are in text order')
  assert.deepEqual([N('top').partial, N('ch').partial, N('ch-p1').partial], [true, undefined, undefined])
  assert.deepEqual(N('ch-p2').marker, 'sec/x.tex')
  assert.deepEqual(N('ch').goal, { unit: 'section', status: 'scaffolded', angle: { chosen: 'user' }, heading: 'X' })
  assert.deepEqual(N('ch').text_keys, ['goal'])
  assert.deepEqual(N('ch').context, { genre: 'thesis', keys: ['motivation'] })
  assert.deepEqual(N('ch').rounds, [{ round: 1, angles: [{ id: 'A1', desk_id: 'd1' }] }])
  assert.deepEqual(N('ch-p1').goal, { unit: 'paragraph', role: ['claim', 'method'] }, 'false and a paragraph\'s stored file are left out')
  assert.deepEqual([N('ch-p1').sentences, N('ch-p1').ledger, N('ch-p1').revisions], [[{ id: 'ch-p1.n1', role: 'claim' }], { rounds: 3, entries: 2 }, 1])
  for (const t of ['text goal', 'é — the why', 'user angle text', 'angle label', 'angle summary', 'paragraph goal text', 'topic text', 'sentence goal text', 'x …', 'second item', 'Old words'])
    assert.ok(!out.includes(t), 'the summary carries prose: ' + t)
  // the engine: one agent writes the summary in pieces, one agent per piece copies it, each piece checked against its
  // own sha256 and the joined pieces against the summary's; a piece copied wrong twice stops the run
  const fa = fileAgent()
  const { res } = await run('revise-paragraph', Object.assign({}, P.args, { selfTest: { resave: true, units: ['ch'] } }), fa.agent)
  assert.deepEqual(fa.calls, ['load summary', 'load summary piece 1/1'], 'one index agent and one piece, nothing saved: ' + fa.calls.join(', '))
  assert.deepEqual(res.summary.nodes, sm.nodes, 'the engine\'s view of the loaded tree is the summary it loaded')
  // small pieces: one node or a few per piece, joined in order into the same summary
  const fp = fileAgent()
  const many = await run('revise-paragraph', Object.assign({}, P.args, { summaryPieceChars: 150, selfTest: { resave: true, units: ['ch'] } }), fp.agent)
  const nPieces = fp.calls.filter(c => c.startsWith('load summary piece ')).length
  assert.ok(nPieces >= 3, 'small pieces: ' + fp.calls.join(', '))
  assert.deepEqual(many.res.summary.nodes, sm.nodes, 'the joined pieces are the summary')
  const pieceFile = readdirSync(join(P.tmp, 'writing/wf-run')).filter(f => /^summary\.[0-9a-f]{12}\.json$/.test(f))
  assert.deepEqual(pieceFile, ['summary.' + sm.sha256.slice(0, 12) + '.json'], 'the pieces are written beside the run\'s files, named by the summary\'s sha256')
  // a piece copied wrong once is asked for again and the load goes on
  let once = 0
  const flaky = async (prompt, o) => { const r = await fp.agent(prompt, o); if (o.label === 'load summary piece 2/' + nPieces && !once++) r.nodes[0].id += 'x'; return r }
  const again = await run('revise-paragraph', Object.assign({}, P.args, { summaryPieceChars: 150, selfTest: { resave: true, units: ['ch'] } }), flaky)
  assert.deepEqual(again.res.summary.nodes, sm.nodes)
  assert.equal(once, 2, 'piece 2 asked twice')
  const bad = { agent: async (prompt, o) => { const r = await fa.agent(prompt, o); if (o.label.startsWith('load summary piece')) r.nodes[0].children = ['ch-p2', 'ch-p1']; return r } }
  await assert.rejects(run('revise-paragraph', Object.assign({}, P.args, { selfTest: { resave: true, units: ['ch'] } }), bad.agent), /piece\(s\) 1 of 1 came back changed twice/)
  writeFileSync(join(P.plans, 'ch.goal.json'), JSON.stringify({ version: 1, node: 'ch', goal: {}, ledger: { entries: [{ id: 'L1' }], rounds: 1 }, revisions: [{}] }))
  const part = JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'summary', P.plans, P.tex, 'ch-p1']).toString()).nodes.find(n => n.id === 'ch')
  assert.deepEqual([part.partial, part.ledger, part.revisions], [true, undefined, undefined], 'a node loaded in part carries no ledger or records')
  // problems: a doubled marker of a loaded node, a ledger not in format v1, ledger ids that are not L1..Ln
  writeFileSync(join(P.tex, 'sec/y.tex'), '% plan: ch-p2\nCopy.\n')
  const probs = (...a) => JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'summary', P.plans, P.tex, ...a]).toString()).problems.join()
  assert.match(probs('ch'), /ch-p2 is in 2 places/)
  writeFileSync(join(P.plans, 'ch-p1.goal.json'), JSON.stringify({ version: 1, node: 'ch-p1', goal: {}, ledger: [{ id: 'L1' }] }))
  assert.match(probs('ch-p1'), /ch-p1\.goal\.json does not follow format v1: ledger/)
  writeFileSync(join(P.plans, 'ch-p1.goal.json'), JSON.stringify({ version: 1, node: 'ch-p1', goal: {}, ledger: { entries: [{ id: 'L1' }, { id: 'L3' }] } }))
  assert.match(probs('ch-p1'), /ledger entry ids are not L1\.\.Ln in order/)
  rmSync(P.tmp, { recursive: true })
})

await check('a bare marker: summary bare, the draft goes directly below it with no second marker line; a marker that is not bare is refused, the file unchanged', async () => {
  const P = project()
  writeFileSync(join(P.plans, 'ch-p3.md'), md('ch-p3', 'ch', 'order: 3\nplace: marker\n'))
  const tex = join(P.tex, 'sec/x.tex')
  writeFileSync(tex, readFileSync(tex, 'utf8') + '\n% plan: ch-p3\n\nAfter.\n')
  const sm = JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'summary', P.plans, P.tex, 'ch']).toString())
  assert.deepEqual(sm.nodes.filter(n => n.bare).map(n => [n.id, n.marker]), [['ch-p3', 'sec/x.tex']])
  const fa = fileAgent()
  const { res } = await run('write-paragraph', Object.assign({}, P.args, { unit: 'ch-p3', selfTest: { bare: 'Drafted line one\nline two.' } }), fa.agent)
  assert.deepEqual([res.wasBare, res.error, res.place, res.notes], [true, null, { file: 'sec/x.tex' }, []])
  assert.ok(fa.calls.includes('place ch-p3') && fa.calls.includes('mark ch-p3'), fa.calls.join(', '))
  assert.ok(readFileSync(tex, 'utf8').endsWith('Second paragraph.\n\n% plan: ch-p3\nDrafted line one\nline two.\n\nAfter.\n'), readFileSync(tex, 'utf8'))
  assert.equal(readFileSync(tex, 'utf8').split('% plan: ch-p3').length, 2, 'one marker line')
  // the marker is no longer bare: insert --below-marker refuses and leaves the file
  const before = readFileSync(tex, 'utf8')
  const r = JSON.parse(sh('python3 -I ' + WFSTORE + " insert --plans " + P.plans + ' ' + tex + " --below-marker ch-p3 --line 'x'").out)
  assert.deepEqual([r.ok, /not bare/.test(r.error)], [false, true])
  assert.equal(readFileSync(tex, 'utf8'), before)
  rmSync(P.tmp, { recursive: true })
})

await check('store: a save sends only what the run changed (goal keys, appended records, new ledger entries); the rest of each file stays; a failing save leaves the files', async () => {
  const P = project()
  writeFileSync(join(P.plans, 'ch.goal.json'), JSON.stringify({ version: 1, node: 'ch', context: { motivation: 'é —' }, goal: { unit: 'section', goal: 'g', status: 'scaffolded' },
    rounds: [], sentences: [], ledger: null, revisions: [], migrated_from: 'writing/thesis-ch1/tree.json#s' }))
  writeFileSync(join(P.plans, 'ch-p1.goal.json'), JSON.stringify({ version: 1, node: 'ch-p1', context: null, goal: { unit: 'paragraph', goal: 'x', narrative: 'kept', status: 'cap' },
    rounds: [], sentences: [{ id: 'ch-p1.n1', role: 'claim', topic: 'kept topic' }], ledger: { entries: [{ id: 'L1', text: 'x …' }], rounds: 3, status: 'cap', open: [], deliveries: [{ hash: 'old' }] },
    revisions: [{ id: 'r24537223', unit: 'paragraph', anchor: 'Old words', status: 'done' }], migrated_from: 'writing/thesis-ch1/tree.json#r24537223' }))
  const goalJson = id => JSON.parse(readFileSync(join(P.plans, id + '.goal.json'), 'utf8'))
  // one new ledger entry, numbered after the file's; every first copy of a save piece is wrong once: written again
  let first = true
  const fa2 = fileAgent(p => p.endsWith('.part1') && (first ? (first = false, true) : false))
  const { res } = await run('revise-paragraph', Object.assign({}, P.args, { selfTest: { resave: true, units: ['ch-p1'], mutate: st => { st.ledger['ch-p1'].entries = [{ id: 'L2', text: 'é' }] } } }), fa2.agent)
  assert.equal(res.unsaved, null)
  assert.deepEqual(fa2.calls, ['load summary', 'load summary piece 1/1', 'save pieces 1/1 (self-test)', 'save pieces 1/1 (self-test)', 'apply 1 op(s) (self-test)'])
  let after = goalJson('ch-p1')
  assert.deepEqual(after.ledger.entries.map(e => e.text), ['x …', 'é'])
  assert.deepEqual([after.ledger.rounds, after.ledger.status, after.ledger.deliveries], [3, 'cap', [{ hash: 'old' }]])
  assert.deepEqual(after.revisions, [{ id: 'r24537223', unit: 'paragraph', anchor: 'Old words', status: 'done' }], 'a migrated revision record stays as written')
  assert.doesNotMatch(readFileSync(join(P.plans, 'ch-p1.goal.json'), 'utf8'), /\\u[0-9a-f]{4}/, 'no \\u escapes in goal data')
  // nothing changed: nothing written
  const fb = fileAgent()
  await run('revise-paragraph', Object.assign({}, P.args, { selfTest: { resave: true, units: ['ch-p1'] } }), fb.agent)
  assert.deepEqual(fb.calls, ['load summary', 'load summary piece 1/1'], 'a save ran: ' + fb.calls.join(', '))
  // goal keys the run set, a control key it removed, a goal it sharpened (the old one kept by the file), records appended
  const fd = fileAgent()
  await run('revise-paragraph', Object.assign({}, P.args, { selfTest: { resave: true, units: ['ch-p1'], mutate: (st, h) => {
    const n = st.nodes.get('ch-p1')
    n.status = 'done'; n.requests = ['shorter']; h.copyGoalKey(n, 'goal_previous', 'goal'); n.goal = 'sharper'
    st.revisions['ch-p1'] = [{ run: 2, mode: 'revise' }]
    st.ledger['ch-p1'].deliveries = [{ hash: 'new' }]; st.ledger['ch-p1'].rounds = 5
  } } }), fd.agent)
  after = goalJson('ch-p1')
  assert.deepEqual(after.goal, { unit: 'paragraph', goal: 'sharper', narrative: 'kept', status: 'done', requests: ['shorter'], goal_previous: 'x' })
  assert.deepEqual(after.revisions.map(r => r.mode || r.id), ['r24537223', 'revise'])
  assert.deepEqual([after.ledger.deliveries, after.ledger.rounds, after.ledger.entries.length], [[{ hash: 'old' }, { hash: 'new' }], 5, 2])
  assert.deepEqual(after.sentences, [{ id: 'ch-p1.n1', role: 'claim', topic: 'kept topic' }], 'a sentence plan the run did not replace stays')
  // a node loaded in part gives only its context: a changed context is the one op
  const fc = fileAgent()
  await run('revise-paragraph', Object.assign({}, P.args, { selfTest: { resave: true, units: ['ch-p1'], mutate: st => { st.nodes.get('ch').context = { motivation: 'new' }; st.nodes.get('ch').goal = 'not saved' } } }), fc.agent)
  const ch = goalJson('ch')
  assert.deepEqual([ch.context, ch.goal.goal, ch.migrated_from], [{ motivation: 'new' }, 'g', 'writing/thesis-ch1/tree.json#s'])
  assert.deepEqual(fc.calls.filter(l => l.startsWith('apply')), ['apply 1 op(s) (self-test)'])
  // a save that keeps failing is reported, not thrown, and leaves the files as they were
  const before = readFileSync(join(P.plans, 'ch-p1.goal.json'), 'utf8')
  const fa = fileAgent(p => p.endsWith('.part1'))
  const r2 = await run('revise-paragraph', Object.assign({}, P.args, { selfTest: { resave: true, units: ['ch-p1'], mutate: st => { st.nodes.get('ch-p1').goal = 'changed' } } }), fa.agent)
  assert.match(r2.res.unsaved.ops, /"op":"goal","node":"ch-p1","set":\{"goal":"changed"\}/)
  assert.equal(readFileSync(join(P.plans, 'ch-p1.goal.json'), 'utf8'), before)
  // apply refuses an op for a node with no plan file, and a set of a key it does not own
  const apply = text => { const ops = join(P.tmp, 'ops.jsonl'); writeFileSync(ops, text); return JSON.parse(spawnSync('python3', ['-I', WFSTORE, 'apply', P.plans, ops, createHash('sha256').update(readFileSync(ops)).digest('hex')], { encoding: 'utf8' }).stdout) }
  assert.match(apply('{"op":"set","node":"ghost","key":"context","value":{}}\n').error, /no plan node for ghost/)
  assert.match(apply('{"op":"set","node":"ch","key":"goal","value":{}}\n').error, /unknown op/)
  assert.ok(existsSync(join(P.plans, '.ch-p1.goal.json.lock')), 'the desk\'s lock file name')
  rmSync(P.tmp, { recursive: true })
})

await check('placement: a new section and its paragraphs are plan nodes only; a run that stops before a draft leaves the .tex unchanged; a draft enters with its marker (and the heading with the first one)', async () => {
  const P = project()
  const texFile = join(P.tex, 'sec/x.tex')
  const before = readFileSync(texFile, 'utf8')
  const args = extra => Object.assign({}, P.args, { parent: 'ch', goal: 'A new section.', file: 'sec/x.tex', heading: 'New Part', afterNode: 'ch-p1', selfTest: { place: ['First 100% goal.', 'Second goal.'], ...extra } })
  const fa = fileAgent()
  const { res } = await run('write-section', args({}), fa.agent)
  assert.equal(res.done, true, res.reason || res.error)
  assert.deepEqual([res.id, res.children], ['ch-s1', ['ch-s1-p1', 'ch-s1-p2']])
  assert.equal(readFileSync(texFile, 'utf8'), before, 'no goal sentence, heading or label reaches the .tex before a draft')
  assert.deepEqual(res.placed, [])
  assert.match(readFileSync(join(P.plans, 'ch-s1.md'), 'utf8'), /^---\nplan: ch-s1\nproject: demo\nparent: ch\nstatus: trial\norder: 3\ntitle: New Part\n---/)
  assert.doesNotMatch(readFileSync(join(P.plans, 'ch-s1.md'), 'utf8'), /Source/, 'the section names no label until its heading is in the file')
  const md1 = readFileSync(join(P.plans, 'ch-s1-p1.md'), 'utf8')
  assert.match(md1, /^---\nplan: ch-s1-p1\nproject: demo\nparent: ch-s1\nstatus: trial\norder: 1\ntitle: First 100% goal\.\n---/)
  assert.doesNotMatch(md1, /place: marker/, 'no `place: marker` before the marker is in the source (the desk would archive the node)')
  const p1 = JSON.parse(readFileSync(join(P.plans, 'ch-s1-p1.goal.json'), 'utf8'))
  assert.deepEqual([p1.goal.goal, p1.goal.unit, p1.goal.file], ['First 100% goal.', 'paragraph', 'sec/x.tex'], 'the goal is in the plan data only')
  assert.deepEqual(fa.calls.filter(l => !l.startsWith('load')), ['add unit under ch', 'add units ch-s1', 'save pieces 1/1 (self-test)', 'apply 3 op(s) (self-test)'])
  // the drafts: heading, label, marker and paragraph together after the paragraph of afterNode; the second after the first
  const d = await run('write-section', Object.assign(args({ draft: ['First draft, 100\\% sure.', 'Second draft.'] }), { heading: 'New Part Two' }), fileAgent().agent)
  assert.deepEqual(d.res.placed, [null, null], JSON.stringify(d.res))
  assert.equal(readFileSync(texFile, 'utf8'), '\\section{X}\n\\label{sec:x}\n% plan: ch-p1\nFirst paragraph, é —.\n\n\\section{New Part Two}\n\\label{sec:new-part-two}\n\n' +
    '% plan: ch-s2-p1\nFirst draft, 100\\% sure.\n\n% plan: ch-s2-p2\nSecond draft.\n\n% plan: ch-p2\nSecond paragraph.\n')
  assert.match(readFileSync(join(P.plans, 'ch-s2.md'), 'utf8'), /\*\*Source:\*\* `sec\/x\.tex`, label `sec:new-part-two`/)
  assert.match(readFileSync(join(P.plans, 'ch-s2-p1.md'), 'utf8'), /\nplace: marker\n/)
  assert.deepEqual(readdirSync(join(P.plans, '.locks')).filter(f => f.endsWith('.lock')), [], 'the lock is released')
  // a label already in the file is refused, and the file stays as it was
  const bad = await run('write-section', Object.assign(args({ draft: ['x'] }), { heading: 'New Part Two' }), fileAgent().agent)
  assert.match(bad.res.placed[0], /label\{sec:new-part-two\} already exists/)
  assert.equal(readFileSync(texFile, 'utf8').split('New Part Two').length, 2, 'one heading only')
  // the review desk's marker plan add-node is not used for a new paragraph any more
  rmSync(P.tmp, { recursive: true })
})

await check('check: changed sentences, outside changes, removed comment, new missing cite (placeholders and old keys aside), only against the bibliography the main file declares', async () => {
  const tmp = mkdtempSync(join(tmpdir(), 'wf-check-'))
  writeFileSync(join(tmp, 'before.tex'), '\\section{A}\n% CHECK(user) keep\n% plan: ch-p1\nFirst one stays here. Second one is old \\cite{gone}. Third one \\cite{TODO-cite-x} here.\n\nOther text.\n')
  writeFileSync(join(tmp, 'a.tex'), '\\section{A}\n% plan: ch-p1\nFirst one stays here. Second one is new \\cite{known, ghost, gone}. Third one \\cite{TODO-cite-x} here.\n\nOther text, edited.\n')
  writeFileSync(join(tmp, 'r.bib'), '@article{known,\n title={x}}\n')
  const r = JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'check', join(tmp, 'a.tex'), '--node', 'ch-p1', join(tmp, 'before.tex'), join(tmp, 'snap/ch-p1.r1.tex'), '--bib', join(tmp, 'r.bib')]).toString())
  assert.equal(r.found, true)
  assert.deepEqual(r.changed.map(c => c.first), ['Second one is new \\cite{known,'])
  assert.deepEqual(r.missing_cites, ['ghost'])
  assert.deepEqual(r.removed_comments, ['% CHECK(user) keep'])
  assert.ok(r.outside_changes.includes('+Other text, edited.'))
  assert.equal(JSON.parse(readFileSync(r.pairs_file, 'utf8'))[0].before, 'Second one is old \\cite{gone}.')
  assert.equal(readFileSync(join(tmp, 'snap/ch-p1.r1.tex'), 'utf8'), readFileSync(join(tmp, 'a.tex'), 'utf8'))
  assert.deepEqual(r.voice_flags, [], 'no voice measurement without --voice')
  // no --bib: the keys are those of the .bib files the main file declares, never every .bib under the root
  mkdirSync(join(tmp, 'references')); mkdirSync(join(tmp, 'papers/p1'), { recursive: true })
  writeFileSync(join(tmp, 'references/references.bib'), '@article{known,\n title={x}}\n')
  writeFileSync(join(tmp, 'papers/p1/references.bib'), '@article{ghost,\n title={x}}\n')
  writeFileSync(join(tmp, 'main.tex'), '\\documentclass{book}\n% \\bibliography{papers/p1/references}\n\\bibliography{references/references}\n\\begin{document}\n\\end{document}\n')
  const c = extra => JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'check', join(tmp, 'a.tex'), '--node', 'ch-p1', join(tmp, 'before.tex'), join(tmp, 'snap/ch-p1.r2.tex'), ...extra]).toString())
  assert.deepEqual(c(['--tex-root', tmp]).missing_cites, ['ghost'], 'a key only in a nested paper\'s .bib is missing')
  assert.deepEqual(c(['--main', join(tmp, 'main.tex')]).missing_cites, ['ghost'])
  writeFileSync(join(tmp, 'main.tex'), '\\documentclass{book}\n\\addbibresource{references/references.bib}\n\\addbibresource[label=p]{papers/p1/references.bib}\n')
  assert.deepEqual(c(['--tex-root', tmp]).missing_cites, [], 'both declared through \\addbibresource')
  writeFileSync(join(tmp, 'other.tex'), '\\documentclass{article}\n')
  const two = c(['--tex-root', tmp])
  assert.ok(!two.found && /2 \.tex files with \\documentclass/.test(two.error), two.error)
  writeFileSync(join(tmp, 'main.tex'), '\\documentclass{book}\n\\bibliography{nowhere}\n')
  assert.match(c(['--main', join(tmp, 'main.tex')]).error, /declares a bibliography that is not there/)
  // --voice: unit_check.py's FLAG items on the paragraph
  const long = 'We show that the explanations depend on choices that the user rarely reports, such as the baseline, the smoothing, the number of samples, the layer and the seed of the run that made them.'
  writeFileSync(join(tmp, 'v.tex'), '% plan: v1\n' + long + ' ' + Array.from({ length: 8 }, (_, k) => 'Short sentence ' + k + ' says one more thing here.').join(' ') + '\n')
  const v1 = JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'check', join(tmp, 'v.tex'), '--node', 'v1', join(tmp, 'none.tex'), join(tmp, 'snap/v1.r1.tex'), '--bib', join(tmp, 'r.bib'), '--voice']).toString())
  assert.ok(v1.voice_flags.some(f => f.startsWith('commas in a sentence = 4: FLAG')) && v1.voice_flags.some(f => /^paragraph = .*FLAG: 9 sentences/.test(f)), JSON.stringify(v1.voice_flags))
  // --genre thesis without --voice: only the "paper as subject" items, which a paper genre never gets
  writeFileSync(join(tmp, 'ps.tex'), '% plan: ps1\nPaper~\\ref{paper:a} shows that the bound holds. In Paper~\\ref{paper:b}, we test it (Paper~\\ref{paper:c}).\n')
  const ps = g => JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'check', join(tmp, 'ps.tex'), '--node', 'ps1', join(tmp, 'none.tex'), join(tmp, 'snap/ps1.r1.tex'), '--bib', join(tmp, 'r.bib'), '--genre', g]).toString())
  const pt = ps('thesis').voice_flags
  assert.ok(pt.length === 1 && /^paper as subject = shows: FLAG/.test(pt[0]), JSON.stringify(pt))
  assert.deepEqual(ps('paper').voice_flags, [])
  rmSync(tmp, { recursive: true })
})

await check('marker: a paragraph is found only by its marker, a rewritten opening included; a missing or doubled marker fails, never guessed', async () => {
  const tmp = mkdtempSync(join(tmpdir(), 'wf-marker-'))
  const top = '\\chapter{I}\nOpening paragraph stays.\n\n\\subsection{S}\n\\label{s}\n% plan: n1\n'
  writeFileSync(join(tmp, 'before.tex'), top + 'Target words here: old. More.\n\nTail.\n')
  writeFileSync(join(tmp, 'a.tex'), top + 'Completely rewritten opening. More.\n\nTail.\n')
  const chk = (file, before, node = 'n1') => JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'check', join(tmp, file), '--node', node, join(tmp, before), join(tmp, 'snap/x.r1.tex'), '--bib', join(tmp, 'none.bib')]).toString())
  let r = chk('a.tex', 'before.tex')
  assert.equal(r.found, true); assert.deepEqual(r.outside_changes, []); assert.deepEqual(r.changed.map(c => c.first), ['Completely rewritten opening.'])
  r = chk('a.tex', 'a.tex', 'n2')
  assert.equal(r.found, false); assert.match(r.error, /previous snapshot/)
  writeFileSync(join(tmp, 'twice.tex'), top + 'One.\n\n% plan: n1\nTwo.\n')
  r = chk('twice.tex', 'missing.tex')
  assert.equal(r.found, false); assert.match(r.error, /missing or doubled/)
  rmSync(tmp, { recursive: true })
})

await check('refusal: a wave over the cap is refused before any agent of it runs', async () => {
  let err = null
  try { await run('write-section', unitArgs({ dryRunStore: state2, dryRunChoices: { '*': 0 }, dryRunFanout: { sentence: 4 }, maxAgents: 40 })) } catch (e) { err = e }
  assert.ok(err && /refused/.test(err.message), String(err))
})

await check('write-document (angles asked at document level only, sectionLevels default 2): parts in their own files, sections, subsections, all levels to done', async () => {
  const a = Object.assign({}, base, { sectionLevels: undefined, maxAgents: 1000, parent: 'top', goal: 'The paper claims Z', askAngles: ['document'], dryRunFanout: { part: 2, section: 2, paragraph: 2, sentence: 3 } })
  const r1 = await run('write-document', a)
  assert.equal(r1.res.status, 'waiting-for-angle-choice')
  assert.equal(r1.res.unit, 'top-d1')
  const r2 = await run('write-document', Object.assign({}, a, { unit: 'top-d1', dryRunStore: r1.res.store, dryRunChoices: { 'top-d1': 0 } }))
  assert.equal(r2.res.status, 'done', JSON.stringify(r2.res.notes))
  assert.equal(r2.res.progress.paragraphs.length, 16)
  const parts = S(r2.res, 'top-d1').children
  assert.deepEqual(parts.map(p => S(r2.res, p).goal.file), ['dry/part1.tex', 'dry/part2.tex'])
  assert.deepEqual(S(r2.res, parts[0]).children, ['top-d1-c1-s1', 'top-d1-c1-s2'])
  assert.deepEqual(S(r2.res, 'top-d1-c1-s1').children, ['top-d1-c1-s1-s1', 'top-d1-c1-s1-s2'])
  assert.deepEqual(S(r2.res, 'top-d1-c1-s1-s1').children, ['top-d1-c1-s1-s1-p1', 'top-d1-c1-s1-s1-p2'])
  // paper genre: a part is a \\section, a section a \\subsection, a nested section a \\subsubsection with its parent's label in its own
  assert.ok(r2.lines.includes('scaffold top-d1-c1: section Section 1 | section Section 2'), r2.lines.filter(l => l.startsWith('scaffold')).join('\n'))
  assert.ok(r2.lines.includes('scaffold top-d1-c1-s1: section Section 1 | section Section 2'), r2.lines.filter(l => l.startsWith('scaffold top-d1-c1-s1')).join('\n'))
  assert.ok(r2.lines.includes('scaffold top-d1-c1-s1-s1: paragraph dry goal paragraph 1 | paragraph dry goal paragraph 2'))
  // the headings enter the files with their first paragraph: labels extend the parent's (paper genre: \\subsection under a part, \\subsubsection nested)
  assert.deepEqual(['top-d1-c1', 'top-d1-c1-s1', 'top-d1-c1-s1-s1'].map(id => [S(r2.res, id).goal.heading_placed, W(r2.res, id).goal.label]),
    [[true, 'sec:part-1'], [true, 'sec:section-1'], [true, 'sec:section-1:section-1']], 'headings placed')
  assert.ok(r2.res.progress.units.some(u => u.id === 'top-d1-c1-s1-s1' && u.status === 'done'), 'a subsection gets its own unit check')
  console.log('     agents: ' + (r1.res.agents + r2.res.agents))
})

await check('write-paragraph: a new paragraph is a plan node after args.afterNode with no text in the source, placed with its first draft', async () => {
  const a = Object.assign({}, base, { parent: 'ch', goal: 'Define the score', file: 'x.tex', afterNode: 'ch-p1', descriptor: { paragraph_role: 'definition', shape: 'list', position: 'body', part_role: 'method' }, dryRunFanout: { sentence: 3 } })
  const r1 = await run('write-paragraph', a)
  assert.equal(r1.res.unit, 'ch-p1')
  assert.ok(!r1.lines.some(l => / place /.test(l)) && r1.lines.some(l => l.endsWith('add unit under ch')), 'a plan node, nothing written to the source')
  // a node the desk made (Create node: backlog) goes on trial through the desk once written, never before
  const store = JSON.parse(JSON.stringify(r1.res.store))
  store.nodes.find(n => n.id === 'ch-p1').plan_status = 'backlog'
  const r2 = await run('write-paragraph', Object.assign({}, a, { unit: 'ch-p1', dryRunStore: store, dryRunChoices: { 'ch-p1': 0 } }))
  assert.equal(r2.res.status, 'done')
  assert.equal(S(r2.res, 'ch-p1').goal.status, 'done')
  const trial = r2.lines.findIndex(l => l.endsWith('] plan status ch-p1 trial'))
  assert.ok(trial > r2.lines.findIndex(l => l.endsWith(' writer ch-p1 r1')) && r2.lines.findIndex(l => l.endsWith(' writer ch-p1 r1')) >= 0, 'plan status trial after the writer')
  assert.equal(r2.lines.filter(l => l.includes('plan status ')).length, 1)
  assert.equal(S(r2.res, 'ch-p1').plan_status, 'trial')
  assert.equal(r1.lines.filter(l => l.includes('plan status ')).length, 0, 'no plan status before the paragraph is written')
})

const places = { dryRunPlaces: { 'a-p1': 'a.tex', 'a-p2': 'a.tex', 'b-p1': 'b.tex' } }
await check('revise-paragraph: the first round of a run with requests is not frozen; later, an unasked change and a deleted comment go back to the writer, past the filter', async () => {
  const a = Object.assign({}, base, places, { dryRunRounds: 2, dryFrozenSlip: true, paragraphs: [
    { unit: 'a-p1', requests: ['shorten'], descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } }] })
  const { res, lines } = await run('revise-paragraph', a)
  assert.ok(!lines.some(l => /\] frozen .* r1$/.test(l)), 'round 1 of a requested rework was frozen')
  assert.ok(lines.some(l => /\] frozen .* r2$/.test(l)), 'round 2 not checked for unasked changes')
  assert.ok(lines.some(l => l.startsWith('writer told to restore')), lines.join('\n'))
  assert.ok(res.progress.paragraphs[0].rounds >= 3)
})

await check('voice check: every measured flag goes to the writer as a BLOCKING item past the filter, never for-user; off with voice false', async () => {
  const flag = 'sentence length = 45: FLAG (over 40): We show that the measured norm'
  const a = Object.assign({}, base, places, { dryVoiceFlag: flag, dryPrompts: true, paragraphs: [
    { unit: 'a-p1', descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } }] })
  const { res, lines } = await run('revise-paragraph', a)
  assert.ok(prompts(lines, 'checks a-p1').every(p => / --voice\b/.test(p)), 'the check measures the voice')
  const w2 = prompts(lines, 'writer a-p1 r2')
  assert.equal(w2.length, 1, 'the flag sends the paragraph back to the writer')
  const toApply = w2[0].slice(w2[0].indexOf('Items to apply, nothing else'), w2[0].indexOf('Settled in the ledger'))
  assert.ok(toApply.includes('voice norm crossed, bring it within the norm: ' + flag), w2[0])
  assert.ok(!prompts(lines, 'filter a-p1 r1').some(p => p.includes(flag)), 'the flag goes past the filter')
  const E = W(res, 'a-p1').ledger.entries
  assert.ok(E.some(e => e.source === 'voice-check' && e.severity === 'BLOCKING' && e.outcome === 'apply' && e.text.endsWith(flag)), JSON.stringify(E))
  assert.ok(!E.some(e => e.source === 'voice-check' && e.outcome !== 'apply'), 'no voice flag is routed for-user')
  assert.ok(!toApply.includes('keep the user\'s words'), 'no user sentences, no direction about them')
  // with user-written sentences, the flag still goes to the writer, told to keep the user's words
  const u = await run('revise-paragraph', Object.assign({}, a, { dryUserSentences: ['We show that the measured norm holds.'] }))
  const uw = prompts(u.lines, 'writer a-p1 r2')[0]
  assert.ok(uw.includes(flag + '; on a user-written sentence keep the user\'s words and meet the limit by the smallest change (split the sentence, move a clause)'), uw)
  const off = await run('revise-paragraph', Object.assign({}, a, { voice: false }))
  assert.ok(prompts(off.lines, 'checks a-p1').every(p => !/ --voice\b/.test(p)))
  const offT = await run('revise-paragraph', Object.assign({}, a, { voice: false, genre: 'thesis' }))
  assert.ok(prompts(offT.lines, 'checks a-p1').every(p => !/ --voice\b/.test(p) && / --genre thesis\b/.test(p)), 'a thesis keeps the paper-as-subject check with voice off')
  const ps = 'paper as subject = shows: FLAG: make "we" the subject and name the paper as where the work is: Paper REFX shows'
  const pw = prompts((await run('revise-paragraph', Object.assign({}, a, { dryVoiceFlag: ps }))).lines, 'writer a-p1 r2')[0]
  assert.ok(pw.includes(JSON.stringify('an included paper is the grammatical subject of a verb (W:N-B8): ' + ps).slice(1, -1)), pw)
  assert.equal(prompts(off.lines, 'writer a-p1 r2').length, 0)
})

await check('sectionLevels 2 (default): a section is decomposed into subsections, each with its angle step, then into paragraphs; thesis headings', async () => {
  const a = Object.assign({}, base, { sectionLevels: undefined, genre: 'thesis', parent: 'ch', goal: 'Show that X explains Y', file: 'sec/x.tex', dryPrompts: true,
    descriptor: { part_role: 'method', position: 'body' }, dryRunFanout: { section: 2, paragraph: 2, sentence: 3 } })
  const r1 = await run('write-section', a)
  assert.deepEqual(r1.res.waiting.map(w => w.node), ['ch-s1'])
  const u = extra => Object.assign({}, a, { unit: 'ch-s1' }, extra)
  // the section's angle chosen: two subsections, placed under its heading, each waiting for its own angle
  const r2 = await run('write-section', u({ dryRunStore: r1.res.store, dryRunChoices: { 'ch-s1': 0 } }))
  assert.equal(r2.res.status, 'waiting-for-angle-choice')
  assert.deepEqual(S(r2.res, 'ch-s1').children, ['ch-s1-s1', 'ch-s1-s2'])
  assert.deepEqual(r2.res.waiting.map(w => [w.node, w.unit]), [['ch-s1-s1', 'section'], ['ch-s1-s2', 'section']])
  assert.ok(r2.lines.includes('scaffold ch-s1: section Section 1 | section Section 2'),
    r2.lines.filter(l => l.startsWith('scaffold')).join('\n'))
  const d1 = prompts(r2.lines, 'planner decompose ch-s1 r1')[0]
  assert.match(d1, /Children this call returns:\nsubsections of this section, each with a heading/)
  assert.match(d1, /relay\.py resolve academic-writing actor=planner step=decompose unit=section /, 'the descriptor keeps unit=section')
  // the subsections' angles chosen: each is decomposed into paragraphs, which wait for theirs
  const r3 = await run('write-section', u({ dryRunStore: r2.res.store, dryRunChoices: { '*': 0 } }))
  assert.deepEqual(S(r3.res, 'ch-s1-s1').children, ['ch-s1-s1-p1', 'ch-s1-s1-p2'])
  assert.equal(r3.res.waiting.length, 4)
  assert.match(prompts(r3.lines, 'planner decompose ch-s1-s1 r1')[0], /Children this call returns:\nparagraphs of this subsection, each with a role and a shape; no subsections/)
  assert.ok(r3.lines.includes('scaffold ch-s1-s1: paragraph dry goal paragraph 1 | paragraph dry goal paragraph 2'), r3.lines.filter(l => l.startsWith('scaffold')).join('\n'))
  // the paragraphs' angles chosen: all written; each subsection, then the section, gets its unit check
  const r4 = await run('write-section', u({ dryRunStore: r3.res.store, dryRunChoices: { '*': 0 }, dryPrompts: false }))
  assert.equal(r4.res.status, 'done', JSON.stringify(r4.res.notes))
  assert.equal(r4.res.progress.paragraphs.length, 4)
  assert.deepEqual(r4.res.progress.units.map(x => x.id), ['ch-s1-s1', 'ch-s1-s2', 'ch-s1'])
  console.log('     agents: ' + [r1, r2, r3, r4].reduce((n, r) => n + r.res.agents, 0))
})

await check('sectionLevels 1: a section is decomposed straight into paragraphs, as before; a level out of range is refused', async () => {
  const a = Object.assign({}, base, { sectionLevels: 1, parent: 'ch', goal: 'Show that X explains Y', file: 'sec/x.tex', dryPrompts: true, descriptor: { part_role: 'method', position: 'body' } })
  const r1 = await run('write-section', a)
  const r2 = await run('write-section', Object.assign({}, a, { unit: 'ch-s1', dryRunStore: r1.res.store, dryRunChoices: { 'ch-s1': 0 } }))
  assert.deepEqual(S(r2.res, 'ch-s1').children, ['ch-s1-p1', 'ch-s1-p2', 'ch-s1-p3'])
  assert.match(prompts(r2.lines, 'planner decompose ch-s1 r1')[0], /Children this call returns:\nparagraphs of this section, each with a role and a shape; no subsections/)
  await assert.rejects(run('write-section', Object.assign({}, a, { sectionLevels: 4 })), /args\.sectionLevels must be 1, 2 or 3/)
})

await check('point homes: a decomposition homes points in its children, saved by their plan ids to points.json; every planner, critic and writer brief names the file', async () => {
  const a = Object.assign({}, base, { sectionLevels: 1, parent: 'ch', goal: 'Show that X explains Y', file: 'sec/x.tex', dryPrompts: true, descriptor: { part_role: 'method', position: 'body' },
    dryRunPoints: [{ child: 1, point: 'X explains Y.' }, { child: 2, point_id: 'top#3' }, { child: 9, point: 'no such child' }] })
  const r1 = await run('write-section', a)
  const r2 = await run('write-section', Object.assign({}, a, { unit: 'ch-s1', dryRunStore: r1.res.store, dryRunChoices: { 'ch-s1': 0 } }))
  const ops = r2.res.ops.filter(o => o.op === 'points')
  assert.deepEqual(ops, [{ op: 'points', node: 'ch-s1', items: [{ id: 'ch-s1#1', point: 'X explains Y.', home: 'ch-s1-p1' }, { id: 'top#3', home: 'ch-s1-p2' }] }])
  // the paragraphs' angles chosen: their sentence plans and drafts, in a run that reads the point homes from the file
  const r3 = await run('write-section', Object.assign({}, a, { unit: 'ch-s1', dryRunStore: r2.res.store, dryRunChoices: { '*': 0 } }))
  const PH = /Point homes of the document[^\n]*:\n\{\n "points_file": "\/tmp\/plans\/points\.json"/
  for (const l of ['planner decompose ch-s1 r1', 'critic plan ch-s1 r1', 'planner angles ch-s1-p1']) assert.match(prompts(r2.lines, l)[0], PH, l)
  for (const l of ['planner decompose ch-s1-p1 r1', 'writer ch-s1-p1 r1', 'critic rules ch-s1-p1 r1']) assert.match(prompts(r3.lines, l)[0], PH, l)
  assert.doesNotMatch(prompts(r3.lines, 'writer ch-s1-p1 r1')[0], /set_this_run/, 'a later run reads the homes from the file')
  assert.doesNotMatch(prompts(r3.lines, 'planner decompose ch-s1-p1 r1')[0], /under points/, 'a sentence plan homes no points')
  assert.match(prompts(r2.lines, 'planner angles ch-s1-p1')[0], /"id": "ch-s1#1",\n\s*"point": "X explains Y\.",\n\s*"home": "ch-s1-p1"/)
  assert.match(prompts(r2.lines, 'planner decompose ch-s1 r1')[0], /under points, for each point this unit argues in full/)
  // wfstore apply: a new id is appended with its point, a known id gets its new home
  const P = project()
  const apply = text => { const f = join(P.tmp, 'ops.jsonl'); writeFileSync(f, text); return JSON.parse(spawnSync('python3', ['-I', WFSTORE, 'apply', P.plans, f, createHash('sha256').update(readFileSync(f)).digest('hex')], { encoding: 'utf8' }).stdout) }
  assert.equal(apply('{"op":"points","node":"ch","items":[{"id":"ch#1","point":"é one.","home":"ch-p1"},{"id":"ch#2","point":"Two.","home":"ch-p2"}]}\n').ok, true)
  assert.equal(apply('{"op":"points","node":"ch","items":[{"id":"ch#1","home":"ch-p2"}]}\n').ok, true)
  assert.deepEqual(JSON.parse(readFileSync(join(P.plans, 'points.json'), 'utf8')), { version: 1, points: [{ id: 'ch#1', point: 'é one.', home: 'ch-p2' }, { id: 'ch#2', point: 'Two.', home: 'ch-p2' }] })
  assert.match(apply('{"op":"points","node":"ch","items":[{"point":"no id","home":"ch-p1"}]}\n').error, /unknown op/)
  rmSync(P.tmp, { recursive: true })
})

await check('critic failure: a round with a missing critic step is not judged; the paragraph stops as critic-failed, never done', async () => {
  const a = Object.assign({}, base, places, { dryCriticFail: 'claims', paragraphs: [
    { unit: 'a-p1', descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } }] })
  const { res, lines } = await run('revise-paragraph', a)
  assert.equal(res.progress.paragraphs[0].status, 'critic-failed')
  assert.match(res.progress.paragraphs[0].open[0], /critic step claims did not run/)
  assert.ok(!lines.some(l => /blind/.test(l)), 'the blind reader ran on an unjudged round')
})

await check('cap: a paragraph that never converges stops at args.maxRounds (default 10, 15 when given); a cap that is not a positive integer is refused', async () => {
  const a = Object.assign({}, base, places, { dryRunRounds: 50, paragraphs: [
    { unit: 'a-p1', descriptor: { paragraph_role: 'result', shape: 'point-last' } }] })
  const { res } = await run('revise-paragraph', a)
  assert.deepEqual([res.progress.paragraphs[0].rounds, res.progress.paragraphs[0].status], [10, 'cap'])
  const r15 = await run('revise-paragraph', Object.assign({}, a, { maxRounds: 15 }))
  assert.deepEqual([r15.res.progress.paragraphs[0].rounds, r15.res.progress.paragraphs[0].status], [15, 'cap'])
  const r3 = await run('revise-paragraph', Object.assign({}, a, { dryRunRounds: 3, maxRounds: 15 }))
  assert.deepEqual([r3.res.progress.paragraphs[0].rounds, r3.res.progress.paragraphs[0].status], [3, 'done'], 'the cap only bounds convergence')
  for (const bad of [0, -1, 2.5, 'ten']) await assert.rejects(run('revise-paragraph', Object.assign({}, a, { maxRounds: bad })), /maxRounds must be a positive integer/)
})

await check('defaults: maxRounds 2', async () => {
  const d = Object.assign({}, base); delete d.maxRounds; delete d.askAngles
  const r = await run('revise-paragraph', Object.assign({}, d, places, { dryRunRounds: 50, paragraphs: [{ unit: 'a-p1', descriptor: { paragraph_role: 'result', shape: 'point-last' } }] }))
  assert.deepEqual([r.res.progress.paragraphs[0].rounds, r.res.progress.paragraphs[0].status], [2, 'cap'])
})

await check('done: a unit with plan status done is never written; a decomposition keeps a done child', async () => {
  // revise-paragraph: the done paragraph is refused with a note, the other is revised
  const a = Object.assign({}, base, places, { dryRunDone: ['a-p1'], paragraphs: [
    { unit: 'a-p1', requests: ['shorten'], descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } },
    { unit: 'b-p1', descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } }] })
  const { res, lines } = await run('revise-paragraph', a)
  assert.deepEqual(res.refused, ['a-p1'])
  assert.ok(res.notes.some(n => /^a-p1: plan status done, not revised; a done unit is never written/.test(n)), JSON.stringify(res.notes))
  assert.deepEqual(res.progress.paragraphs.map(p => p.id), ['b-p1'])
  assert.ok(!lines.some(l => / (writer|setup|checks|critic \w+) a-p1/.test(l)), 'no agent touched the done paragraph')
  assert.ok(!lines.some(l => / plan status a-p1 /.test(l)), 'its plan status is not changed')
  // a write path with a done root unit
  const w = await run('write-paragraph', Object.assign({}, base, places, { unit: 'a-p1', goal: 'g', file: 'a.tex', dryRunDone: ['a-p1'], descriptor: { paragraph_role: 'result', shape: 'point-last' } }))
  assert.deepEqual(w.res.refused, ['a-p1'])
  assert.equal(w.res.progress.paragraphs.length, 0)
  assert.ok(w.res.notes.some(n => /a-p1: plan status done, not written/.test(n)))
  assert.ok(!w.lines.some(l => / writer /.test(l)))
  // a section whose child is done: the child is not walked, planned or written; the others are
  const sa = Object.assign({}, base, { askAngles: ['document', 'part', 'section'], parent: 'ch', goal: 'Show that X explains Y', file: 'sec/x.tex', descriptor: { part_role: 'method', position: 'body' }, dryRunFanout: { paragraph: 3, sentence: 3 } })
  const r1 = await run('write-section', sa)
  const r2 = await run('write-section', Object.assign({}, sa, { unit: 'ch-s1', dryRunStore: r1.res.store, dryRunChoices: { 'ch-s1': 0 } }))
  assert.equal(r2.res.status, 'done')
  const store = JSON.parse(JSON.stringify(r2.res.store))
  store.nodes.find(n => n.id === 'ch-s1-p2').plan_status = 'done'
  const mid = JSON.parse(JSON.stringify(store)); mid.nodes.find(n => n.id === 'ch-s1').goal.status = 'angle-chosen'
  const r3 = await run('write-section', Object.assign({}, sa, { unit: 'ch-s1', dryRunStore: mid, dryRunChoices: { 'ch-s1': 0 } }))
  assert.deepEqual(S(r3.res, 'ch-s1').children.slice(0, 1), ['ch-s1-p2'], 'the done child stays first and is not re-created')
  assert.equal(new Set(S(r3.res, 'ch-s1').children).size, 4, 'the done child and three new ones, no id twice')
  assert.ok(!r3.lines.some(l => / (writer|planner \w+) ch-s1-p2/.test(l)), 'the done child is not planned or written: ' + r3.lines.filter(l => /ch-s1-p2/.test(l)).join(' | ') + JSON.stringify(S(r3.res, 'ch-s1').children))
})

await check('positions of a root unit read off the plan tree: dropped siblings skipped, parent position and part role from the loaded tree', async () => {
  // top > ch1, ch2 (part, background), ch3; ch2 > s0 (dropped), s1, s2; s1 > s1-p0 (dropped), s1-p1, s1-p2, s1-p3
  const P = project()
  for (const f of readdirSync(P.plans)) rmSync(join(P.plans, f))
  const node = (id, parent, order, status = 'trial', extra = '') => writeFileSync(join(P.plans, id + '.md'), md(id, parent, 'order: ' + order + '\n' + extra).replace('status: trial', 'status: ' + status))
  const goal = (id, g) => writeFileSync(join(P.plans, id + '.goal.json'), JSON.stringify({ version: 1, node: id, context: null, goal: g, rounds: [], sentences: [], ledger: null, revisions: [], migrated_from: null }))
  node('top', null, 1); node('ch1', 'top', 1); node('ch2', 'top', 2); node('ch3', 'top', 3)
  goal('ch2', { unit: 'part', role: 'background', goal: 'g' })
  node('s0', 'ch2', 1, 'dropped'); node('s1', 'ch2', 2); node('s2', 'ch2', 3)
  for (const [k, st] of [[0, 'dropped'], [1, 'trial'], [2, 'trial'], [3, 'trial']]) node('s1-p' + k, 's1', k + 1, st, 'place: marker\n')
  goal('s1-p1', { unit: 'paragraph', goal: 'The section sets out the taxonomy.', status: 'goal-set', role: 'roadmap', shape: 'point-first' })
  writeFileSync(join(P.tex, 'sec/x.tex'), ['% plan: s1-p0', 'Dropped.', '', '% plan: s1-p1', 'One.', '', '% plan: s1-p2', 'Two.', '', '% plan: s1-p3', 'Three.', ''].join('\n'))
  const get = (...a) => JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'summary', P.plans, P.tex, ...a]).toString())
  const st = get('s1-p1')
  assert.deepEqual(st.nodes.map(n => n.id).sort(), ['ch2', 's0', 's1', 's1-p0', 's1-p1', 's1-p2', 's1-p3', 's2', 'top'], 'siblings of the unit and of its parent are loaded')
  // a classifier that guesses position must not be used for it
  const a = Object.assign({}, base, { genre: 'thesis', unit: 's1-p1', dryRunStore: st, askAngles: [], dryRunDescriptor: { position: 'body', parent_position: 'closing', part_role: 'results' } })
  const { res } = await run('write-paragraph', a)
  assert.equal(res.status, 'done', JSON.stringify(res.notes))
  const req = label => W(res, 's1-p1').ledger.deliveries.find(x => x.label === label).request
  assert.equal(req('writer draft s1-p1'), 'academic-writing actor=writer step=draft unit=paragraph position=opening parent_position=opening part_role=background paragraph_role=roadmap shape=point-first genre=thesis voice=author + academic-critique actor=writer step=draft unit=paragraph position=opening parent_position=opening part_role=background paragraph_role=roadmap shape=point-first genre=thesis voice=author')
  assert.match(req('critic rules s1-p1'), /^academic-critique actor=critic step=rules unit=paragraph position=opening parent_position=opening part_role=background /)
  console.log('     writer request: ' + req('writer draft s1-p1'))
  // revise-paragraph on the last one: closing; the recorded role and shape kept, the classifier asked for neither
  // with a sentence plan and two ledger entries in its file: the briefs name the file and keys, never carry the text
  writeFileSync(join(P.plans, 's1-p3.goal.json'), JSON.stringify({ version: 1, node: 's1-p3', context: null, goal: { unit: 'paragraph', goal: 'Three.', role: 'transition', shape: 'point-last' },
    rounds: [], sentences: [{ id: 's1-p3.n1', role: 'claim', topic: 'Secret topic', stress: 's', goal: 'Secret sentence goal' }],
    ledger: { entries: [{ id: 'L1', outcome: 'apply', round: 1, text: 'Secret item one' }, { id: 'L2', outcome: 'dropped', round: 1, text: 'Secret item two' }], rounds: 1, deliveries: [] },
    revisions: [], migrated_from: null }))
  const r2 = await run('revise-paragraph', Object.assign({}, base, { plansDir: P.plans, genre: 'thesis', unit: 's1-p3', dryRunStore: get('s1-p3'), dryRunRounds: 2, dryPrompts: true }))
  const file = P.plans + '/s1-p3.goal.json'
  const [w2, w3] = prompts(r2.lines, 'writer s1-p3 r2').concat(prompts(r2.lines, 'writer s1-p3 r3'))
  assert.ok(w2 && w3, r2.lines.filter(l => l.startsWith('[dry')).join('\n'))
  assert.ok(w2.includes('A field given as {goal_data, read} is in that goal file'), 'the brief says how to read a goal file')
  assert.ok(w2.includes('Goal of the paragraph:\n{\n "goal_data": "' + file + '",\n "read": [\n  "goal.goal"\n ]\n}'), w2)
  assert.ok(w2.includes('"read": [\n  "sentences[] (role, topic, stress, goal)"'), 'the sentence plan is named by file and key')
  assert.ok(w3.includes('"ledger.entries L1-L2, those whose outcome is not taste (id, outcome, text)"'), 'the settled ledger entries of the file are named')
  const c3 = prompts(r2.lines, 'critic rules s1-p3 r3')[0]
  assert.ok(c3.includes('"ledger.entries L1-L2 (id, outcome, text)"') && c3.includes('"this_run": [\n  "L3 [apply] dry item r2"'), c3)
  for (const pr of r2.lines.filter(l => l.startsWith('[prompt '))) assert.doesNotMatch(pr, /Secret|Three\./, 'store text pasted into a brief')
  assert.equal(W(r2.res, 's1-p3').ledger.entries[0].id, 'L3', 'new entries numbered after the file\'s')
  assert.ok(!r2.lines.some(l => l.endsWith('] classify')), 'classifier asked although role and shape are recorded')
  assert.match(W(r2.res, 's1-p3').ledger.deliveries.find(x => x.label === 'writer revise s1-p3').request, /unit=paragraph position=closing parent_position=opening part_role=background paragraph_role=transition shape=point-last /)
  rmSync(P.tmp, { recursive: true })
})

// a plan tree a > a-p1, a-p2 (both in a.tex) and b > b-p1 (in b.tex), for the unit locks
function lockTree() {
  const tmp = mkdtempSync(join(tmpdir(), 'wf-lock-'))
  const plans = join(tmp, 'plans'), tex = join(tmp, 'tex')
  mkdirSync(plans); mkdirSync(tex)
  for (const [id, parent] of [['top', null], ['a', 'top'], ['a-p1', 'a'], ['a-p2', 'a'], ['b', 'top'], ['b-p1', 'b']]) writeFileSync(join(plans, id + '.md'), md(id, parent))
  writeFileSync(join(tex, 'a.tex'), '% plan: a-p1\nOne.\n\n% plan: a-p2\nTwo.\n')
  writeFileSync(join(tex, 'b.tex'), '% plan: b-p1\nThree.\n')
  const lock = (nonce, ...units) => sh('python3 -I ' + WFSTORE + ' lock ' + plans + ' ' + tex + ' --nonce ' + nonce + ' ' + units.join(' '))
  const unlock = (nonce, ...units) => sh('python3 -I ' + WFSTORE + ' unlock ' + plans + ' ' + tex + (nonce ? ' --nonce ' + nonce : '') + ' ' + units.join(' '))
  const locks = () => existsSync(join(plans, '.locks')) ? readdirSync(join(plans, '.locks')).filter(f => f.endsWith('.lock')) : []
  return { tmp, plans, tex, lock, unlock, locks }
}

await check('unit locks: a second run on another paragraph of the file being written goes; on the same paragraph it halts at load; a stale lock is cleared by the unlock command it names', async () => {
  const T = lockTree()
  const rev = (nonce, unit) => Object.assign({}, base, places, { plansDir: T.plans, texRoot: T.tex, dryRealLocks: true, nonce,
    paragraphs: [{ unit, descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } }] })
  // in a dry run only the lock and unlock calls reach the agent; it runs their command
  const lockAgent = async (prompt, o) => { assert.match(o.label, /^(lock|unlock) /); return JSON.parse(sh(cmdLines(prompt)[0]).out) }
  const fails = p => p.then(() => { throw new Error('the run was not stopped') }, e => e)
  // while the first run (a-p1 in a.tex) still holds its lock, at its release: three more runs
  let during = null
  const holding = async (prompt, o) => {
    if (o.label.startsWith('unlock ') && !during) {
      during = { held: T.locks() }
      during.sibling = (await run('revise-paragraph', rev('n2', 'a-p2'), lockAgent)).res.status
      during.same = await fails(run('revise-paragraph', rev('n3', 'a-p1'), lockAgent))
      during.other = (await run('revise-paragraph', rev('n4', 'b-p1'), lockAgent)).res.status
    }
    return lockAgent(prompt, o)
  }
  const first = await run('revise-paragraph', rev('n1', 'a-p1'), holding)
  assert.equal(first.res.status, 'done')
  assert.ok(first.lines.some(l => l.endsWith('] lock a-p1')))
  assert.deepEqual(during.held, ['unit.a-p1.lock'])
  assert.equal(during.sibling, 'done', 'a run on another paragraph of the same file is blocked')
  assert.equal(during.other, 'done', 'a run on another file is blocked')
  const e = during.same
  assert.match(e.message, /a-p1 is being written by another run: it is locked by nonce n1, revise-paragraph, at \d{4}-/)
  assert.match(e.message, /wfstore\.py unlock '?[^' ]*plans'? '?[^' ]*tex'? '?a-p1'?$/)
  assert.ok(!e.lines.some(l => /\] (setup|writer|checks|classify) /.test(l)), 'an agent worked after the refused lock: ' + e.lines.join('\n'))
  assert.deepEqual(T.locks(), [], 'locks left after the runs ended')
  // a crashed run's lock stays: the refusal names the command that clears it; the same nonce re-takes its own
  assert.equal(T.lock('crashed', 'a-p1').code, 0)
  assert.equal((await run('revise-paragraph', rev('crashed', 'a-p1'), lockAgent)).res.status, 'done', 'a run re-entering with its nonce')
  assert.equal(T.lock('crashed', 'a-p1').code, 0)
  const stale = await fails(run('revise-paragraph', rev('n5', 'a-p1'), lockAgent))
  assert.match(stale.message, /locked by nonce crashed/)
  const r = sh(stale.message.match(/clear the stale lock with: (.+)$/)[1])
  assert.equal(r.code, 0, r.out)
  assert.deepEqual(JSON.parse(r.out).removed, ['a-p1'])
  assert.equal((await run('revise-paragraph', rev('n5', 'a-p1'), lockAgent)).res.status, 'done', 'after unlock')
  // unlock --nonce leaves another run's lock; lock is all or nothing
  T.lock('x', 'b-p1')
  assert.deepEqual(JSON.parse(T.unlock('y', 'b-p1').out).removed, [])
  assert.equal(T.lock('y', 'a-p1', 'b-p1').code, 1)
  assert.deepEqual(T.locks(), ['unit.b-p1.lock'], 'a refused lock call keeps none it took')
  rmSync(T.tmp, { recursive: true })
})

await check('unit locks: two nonces on sibling paragraphs of one file both go; a paragraph and its parent section under different nonces: the second is refused, either way round; an older per-file lock still guards its file', async () => {
  const T = lockTree()
  // (a) siblings of one file
  assert.equal(T.lock('n1', 'a-p1').code, 0)
  assert.equal(T.lock('n2', 'a-p2').code, 0, 'a sibling paragraph of the same file')
  assert.deepEqual(T.locks().sort(), ['unit.a-p1.lock', 'unit.a-p2.lock'])
  // (b) the parent section of a locked paragraph, and a paragraph under a locked section
  const up = T.lock('n3', 'a')
  assert.equal(up.code, 1)
  assert.match(JSON.parse(up.out).error, /^a is being written by another run: its descendant a-p\d is locked by nonce n\d/)
  T.unlock(null, 'a-p1', 'a-p2')
  assert.equal(T.lock('n3', 'a').code, 0, 'the section once its paragraphs are free')
  const down = T.lock('n4', 'a-p2')
  assert.equal(down.code, 1)
  assert.match(JSON.parse(down.out).error, /^a-p2 is being written by another run: its ancestor a is locked by nonce n3/)
  assert.equal(T.lock('n4', 'b-p1').code, 0, 'another section')
  assert.equal(T.lock('n3', 'a-p1').code, 0, 'the holder of a section re-enters below it')
  T.unlock(null, 'a', 'a-p1', 'b-p1')
  // the release log names the units released, for the check
  assert.deepEqual(readFileSync(join(T.plans, '.locks/released.jsonl'), 'utf8').trim().split('\n').map(l => JSON.parse(l).unit).slice(-3), ['a', 'a-p1', 'b-p1'])
  // a per-file lock an older engine took (<hash of the real path>.lock) keeps the paragraphs of its file
  const real = execFileSync('python3', ['-I', '-c', 'import os,sys; print(os.path.realpath(sys.argv[1]))', join(T.tex, 'a.tex')]).toString().trim()
  const legacy = join(T.plans, '.locks', createHash('sha256').update(real, 'utf8').digest('hex').slice(0, 16) + '.lock')
  writeFileSync(legacy, JSON.stringify({ file: 'a.tex', nonce: 'old', unit: 'a-p1', time: 't' }))
  const l = T.lock('n5', 'a-p2')
  assert.equal(l.code, 1)
  assert.match(JSON.parse(l.out).error, /its file a\.tex \(a per-file lock of an older engine\).*clear the stale lock with: rm /)
  assert.equal(T.lock('n5', 'b-p1').code, 0, 'another file')
  // an older engine's lock call (--unit LABEL FILE) while a unit lock holds a paragraph of the file: refused; its unlock
  rmSync(legacy)
  const oldLock = (nonce, file) => sh('python3 -I ' + WFSTORE + ' lock ' + T.plans + ' ' + T.tex + ' --nonce ' + nonce + ' --unit x ' + file)
  const ol = oldLock('old', 'b.tex')
  assert.equal(ol.code, 1)
  assert.match(JSON.parse(ol.out).error, /b\.tex is locked by another run: nonce n5, unit b-p1/)
  assert.equal(oldLock('old', 'a.tex').code, 0)
  assert.equal(T.lock('n6', 'a-p1').code, 1, 'a unit of the file an older engine holds')
  assert.deepEqual(JSON.parse(T.unlock('old', 'a.tex').out).removed, ['a.tex'])
  assert.equal(T.lock('n6', 'a-p1').code, 0)
  rmSync(T.tmp, { recursive: true })
})

await check('one write at a time: concurrent wfstore inserts into one file at different markers, as parallel processes, all land and the file is intact', async () => {
  const T = lockTree()
  const f = join(T.tex, 'many.tex'), N = 24
  writeFileSync(f, Array.from({ length: N }, (_, k) => '% plan: m' + k + '\nParagraph ' + k + '.\n').join('\n'))
  const cmds = Array.from({ length: N }, (_, k) => 'python3 -I ' + WFSTORE + ' insert --plans ' + T.plans + ' ' + f + ' --after-node m' + k +
    " --line '% plan: n" + k + "' --text 'New " + k + ".' > " + join(T.tmp, 'out' + k) + ' &')
  const r = sh(cmds.join('\n') + '\nwait')
  assert.equal(r.code, 0, r.out)
  for (let k = 0; k < N; k++) assert.equal(JSON.parse(readFileSync(join(T.tmp, 'out' + k), 'utf8')).ok, true, 'insert ' + k)
  const want = Array.from({ length: N }, (_, k) => '% plan: m' + k + '\nParagraph ' + k + '.\n\n% plan: n' + k + '\nNew ' + k + '.\n').join('\n')
  assert.equal(readFileSync(f, 'utf8'), want)
  assert.ok(existsSync(join(T.plans, '.locks')) && readdirSync(join(T.plans, '.locks')).some(x => /^tex\.[0-9a-f]{16}\.flock$/.test(x)), 'the file\'s short lock')
  // without --plans it is an older engine's call (its run holds the file's per-file lock): written as before
  const old = JSON.parse(sh('python3 -I ' + WFSTORE + ' insert ' + f + " --end --line '% plan: z' --text 'Z.'").out)
  assert.equal(old.ok, true, old.error)
  assert.equal(readFileSync(f, 'utf8'), want + '\n% plan: z\nZ.\n')
  rmSync(T.tmp, { recursive: true })
})

await check('check with --plans --nonce: another run\'s paragraph and its new paragraphs are not outside changes of this run; this writer\'s change elsewhere still is', async () => {
  const T = lockTree()
  writeFileSync(join(T.tmp, 'r.bib'), '')
  const f = join(T.tex, 'a.tex'), snap = join(T.tmp, 'snap')
  mkdirSync(snap)
  writeFileSync(join(snap, 'a-p1.r0.tex'), readFileSync(f, 'utf8'))
  writeFileSync(join(T.plans, 'a-p3.md'), md('a-p3', 'a'))
  T.lock('me', 'a-p1'); T.lock('other', 'a-p2'); T.lock('other', 'a-p3')
  // this run's writer edits a-p1; the other run meanwhile revises a-p2 and drafts a-p3 after it, with a run-in heading
  writeFileSync(f, '% plan: a-p1\nOne, edited.\n\n% plan: a-p2\nTwo, revised by the other run.\n\n\\paragraph{Third.}\n% plan: a-p3\nThree, new.\n')
  const c = (tag, extra, from = 'r0') => JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'check', f, '--node', 'a-p1', ...extra, join(snap, 'a-p1.' + from + '.tex'), join(snap, 'a-p1.' + tag + '.tex'), '--bib', join(T.tmp, 'r.bib')]).toString())
  const mine = ['--plans', T.plans, '--nonce', 'me']
  assert.ok(c('x', []).outside_changes.length > 0, 'without the locks the other run\'s lines are outside changes')
  assert.deepEqual(c('r1', mine).outside_changes, [])
  // released since the snapshot: still that run's
  T.unlock('other', 'a-p2', 'a-p3')
  assert.deepEqual(c('r1', mine).outside_changes, [])
  // a change of this writer outside its paragraph, in a paragraph no other run holds, is still reported
  // (the next round's snapshot, taken after that run ended)
  writeFileSync(join(snap, 'a-p1.r1.tex'), readFileSync(f, 'utf8'))
  utimesSync(join(snap, 'a-p1.r1.tex'), new Date(Date.now() + 60000), new Date(Date.now() + 60000))
  T.lock('other', 'a-p3')
  writeFileSync(f, readFileSync(f, 'utf8').replace('Two, revised by the other run.', 'Two, touched by this writer.').replace('One, edited.', 'One, edited again.').replace('Three, new.', 'Three, the other run again.'))
  const o = c('r2', mine, 'r1').outside_changes
  assert.ok(o.some(l => l.includes('touched by this writer')), JSON.stringify(o))
  assert.ok(!o.some(l => /Three/.test(l)), 'the paragraph another run holds: ' + JSON.stringify(o))
  rmSync(T.tmp, { recursive: true })
})

await check('revise-paragraph: setup, files in parallel, same file in order, ledger, a revision record per paragraph', async () => {
  const a = Object.assign({}, base, places, { dryRunRounds: 3, paragraphs: [
    { unit: 'a-p1', requests: ['shorten'], descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } },
    { unit: 'a-p2', descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'closing' } },
    { unit: 'b-p1', descriptor: { paragraph_role: 'gap', shape: 'point-last', position: 'opening' } }] })
  const { res } = await run('revise-paragraph', a)
  assert.equal(res.status, 'done')
  assert.equal(res.progress.paragraphs.length, 3)
  assert.ok(res.progress.paragraphs.every(p => p.rounds === 3))
  const rev = W(res, 'a-p1').revisions
  assert.deepEqual(rev.map(r => [r.run, r.mode, r.from, r.to, r.status, r.requests]), [[1, 'revise', 1, 3, 'done', ['shorten']]])
  // the next run on the same paragraph starts after the rounds already made, numbers its records and entries after the file's
  const again = await run('revise-paragraph', Object.assign({}, a, { dryRunStore: res.store, paragraphs: [a.paragraphs[0]] }))
  assert.equal(again.res.progress.paragraphs[0].from, 4)
  assert.equal(W(again.res, 'a-p1').revisions[0].run, 2)
  const had = S(res, 'a-p1').ledger.entries
  assert.equal(W(again.res, 'a-p1').ledger.entries[0].id, 'L' + (had + 1))
  console.log('     agents: ' + res.agents)
})

const revGoal = res => W(res, 'a-p1').goal
const oneRev = extra => Object.assign({}, base, places, { paragraphs: [Object.assign({ unit: 'a-p1', descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } }, extra)] })

await check('revise-paragraph: a request-only run gets a declarative takeaway as goal; the requests are stored apart', async () => {
  const { res } = await run('revise-paragraph', oneRev({ requests: ['reduce the colons'] }))
  const n = revGoal(res)
  assert.equal(n.goal, 'Dry: X explains Y.')
  assert.equal(n.goal_source, 'setup')
  assert.deepEqual(n.requests, ['reduce the colons'])
})

await check('revise-paragraph: a purpose given becomes the goal, the user\'s; a recorded goal is kept otherwise', async () => {
  const r1 = await run('revise-paragraph', oneRev({ purpose: 'Colons slow the reader down.', requests: ['keep the citation'] }))
  assert.deepEqual([revGoal(r1.res).goal, revGoal(r1.res).goal_source, revGoal(r1.res).requests], ['Colons slow the reader down.', 'user', ['keep the citation']])
  // a recorded goal stays in the file: the run does not write it again, and the set-up agent is told where it is
  const r2 = await run('revise-paragraph', Object.assign(oneRev({ requests: ['x'] }), { dryRunStore: r1.res.store, dryPrompts: true }))
  assert.equal(revGoal(r2.res).goal, undefined)
  assert.equal(revGoal(r2.res).goal_source, undefined)
  const setup = prompts(r2.lines, 'setup a-p1')[0]
  assert.match(setup, /Takeaway given \(return it unchanged\):\n\{[^}]*"goal_data": "\/tmp\/plans\/a-p1\.goal\.json"[^}]*"goal\.goal"/)
})

await check('semi-real: every manifest and every role brief resolved by the real relay and hash-checked; working agents stubbed', async () => {
  const seen = []
  const briefs = []
  let refreshed = 0
  // the parent's summary: its goal text and context are in its goal file, named only
  const parentNodes = [{ id: 'ch', plan_status: 'trial', partial: true, goal: { unit: 'part', role: 'method' }, text_keys: ['goal', 'narrative'], context: { genre: 'paper', keys: ['motivation', 'reader'] } }]
  const digest = pySha({ problems: [], nodes: parentNodes })
  const loads = []
  // a role agent runs the resolve command of its brief, as written, and returns the hash of the manifest line
  const agent = async (prompt, o) => {
    const c = prompt.match(RESOLVE)
    if (!c) return work(prompt, o)
    assert.ok(seen.includes(c[1]), o.label + ' runs a descriptor the script did not resolve: ' + c[1])
    const out = sh(c[0].trim())
    assert.equal(out.code, 0, out.out)
    briefs.push(o.label + ': ' + c[1])
    return Object.assign({ relay_hash: out.out.match(/relay manifest: files=\d+ lines=\d+ hash=([0-9a-f]{16}) /)[1] }, await work(prompt, o))
  }
  const work = async (prompt, o) => {
    const m = prompt.match(/\n {4}(python3 \S+ resolve (.+) --files-only --format json)\n/)
    if (m) {
      const out = sh(m[1])
      assert.equal(out.code, 0, out.out)
      seen.push(m[2])
      const j = JSON.parse(out.out)
      assert.equal(j.files.some(f => 'text' in f), false, 'the manifest agent sees no rule text')
      return { ok: true, file_count: j.file_count, total_lines: j.total_lines, hash: j.hash }
    }
    if (o.label === 'read angle choices') throw new Error('nothing to read in a first run')
    // the digest agent: runs the command of the prompt, as a real agent would
    if (o.label === 'skills unchanged since the build') return { sha256: execFileSync('bash', ['-c', prompt.match(/\n {4}(\( python3 .*sha256sum)/)[1]]).toString().slice(0, 64) }
    if (o.label.startsWith('load')) {
      loads.push(o.label)
      assert.equal(o.model, 'haiku')
      if (o.label === 'load summary') {
        assert.match(prompt, /wfstore\.py summary '\/tmp\/plans' '\/tmp\/project' --partial 'ch' --pieces-to '\/tmp\/project\/writing\/wf-run' --piece-chars \d+\n/)
        return { sha256: digest, pieces: 1, head: 'abc' }
      }
      assert.equal(o.label, 'load summary piece 1/1', 'the load agents are the summary and its pieces')
      assert.match(prompt, new RegExp('wfstore\\.py summary-piece \'/tmp/project/writing/wf-run/summary\\.' + digest.slice(0, 12) + '\\.json\' 1\n'))
      assert.ok(o.schema && o.schema.properties.nodes && o.schema.properties.sha256, 'the piece comes back through its schema')
      return { piece: 1, pieces: 1, sha256: digest, problems: [], nodes: JSON.parse(JSON.stringify(parentNodes)) }
    }
    if (o.label.startsWith('add unit')) {
      assert.match(prompt, /wfstore\.py add-unit '\/tmp\/plans' --parent 'ch' --unit section --title 'Show that X explains Y'\n/)
      return { results: [{ ok: true, id: 'ch-s1', error: '' }] }
    }
    if (o.label.startsWith('lock ') || o.label.startsWith('unlock ')) {
      assert.match(prompt, /wfstore\.py (un)?lock '\/tmp\/plans' '\/tmp\/project' --nonce 'semi' .*'ch-s1'\n/)
      return { ok: true, error: '' }
    }
    if (o.label.startsWith('save pieces')) return { parts: [] }
    if (o.label.startsWith('apply ')) return { ok: true, error: '' }
    if (o.label.startsWith('post angles')) {
      // the review desk contract: plan:<id> units, with round, rank and the angle id
      assert.match(prompt, /review-desk --config '\/cfg\.json' angles add 'paper' 'plan:ch-s1' 'a: s' --outline '[^']*' --round 1 --rank 1 --ref 'A1'/)
      assert.match(prompt, /--round 1 --rank 2 --ref 'A2'/)
      assert.doesNotMatch(prompt, /goal:|\.md/)
      return { added: [] }
    }
    if (o.label === 'refresh review page') {
      assert.match(prompt, /review-desk --config '\/cfg\.json' publish 'paper' --plan-only/)
      refreshed++
      return { ok: true }
    }
    if (o.label === 'classify') throw new Error('a section has no judgement dimension to classify')
    assert.ok(!/read (the|a) skill|invoke the .* skill/i.test(prompt), 'a prompt tells the agent to read a skill: ' + o.label)
    if (o.label.startsWith('planner angles')) {
      assert.match(prompt, /\n {4}python3 \$HOME\/\.claude\/skills\/relay\/scripts\/relay\.py resolve academic-writing actor=planner step=angles unit=section position=sole part_role=method genre=paper\n/)
      assert.doesNotMatch(prompt, /relay manifest: files=\d/, 'rule text pasted')
      // the goal data of the enclosing unit and the document context are named by file and key, never pasted
      assert.ok(prompt.includes('Motivation:\n{\n "goal_data": "/tmp/plans/ch.goal.json",\n "read": [\n  "context.motivation"\n ]\n}'), prompt)
      assert.ok(prompt.includes('"id": "ch",\n  "unit": "part",\n  "goal_data": "/tmp/plans/ch.goal.json",\n  "read": [\n   "goal.goal"\n  ]'), prompt)
      assert.ok(prompt.includes('Goal as given (the user\'s words):\nShow that X explains Y'), 'a goal the run holds is given by value')
      return { goal: 'g', goal_changed: false, angles: [{ label: 'a', axis: 'x', summary: 's', foregrounds: 'f', gives_up: 'g' }, { label: 'b', axis: 'y', summary: 's', foregrounds: 'f', gives_up: 'g' }] }
    }
    if (o.label.startsWith('critic')) return { items: [] }
    throw new Error('unexpected agent ' + o.label)
  }
  const sr = { root: '/tmp/project', plansDir: '/tmp/plans', desk: { project: 'paper', config: '/cfg.json' }, genre: 'paper', parent: 'ch', goal: 'Show that X explains Y', file: 'sec/x.tex', nonce: 'semi' }
  const { res } = await run('write-section', Object.assign({}, sr, { descriptor: { part_role: 'method', position: 'body' } }), agent)
  const r2 = await run('write-section', sr, agent)
  assert.equal(r2.res.status, 'waiting-for-angle-choice')
  assert.deepEqual(loads, ['load summary', 'load summary piece 1/1', 'load summary', 'load summary piece 1/1'], 'per run one summary agent and one per piece')
  assert.ok(seen.includes('academic-writing actor=planner step=angles unit=section position=sole part_role=method genre=paper'), 'position not read off the tree: ' + seen.join('\n'))
  // a copy of the summary that does not match its sha256 stops the run before any work
  const changed = async (prompt, o) => o.label.startsWith('load summary piece') ? Object.assign(await agent(prompt, o), { nodes: [Object.assign({}, parentNodes[0], { plan_status: 'dropped' })] }) : agent(prompt, o)
  await assert.rejects(run('write-section', sr, changed), /came back changed twice/)
  assert.equal(res.status, 'waiting-for-angle-choice')
  assert.equal(res.waiting[0].desk_unit, 'plan:ch-s1')
  assert.ok(refreshed > 0, 'the review page was not refreshed after posting angles')
  assert.ok(seen.includes('academic-writing actor=planner step=angles unit=section position=sole part_role=method genre=paper'), seen.join('\n'))
  assert.ok(seen.includes('academic-critique actor=critic step=plan unit=section position=sole part_role=method genre=paper + orchestrator step=angles'), seen.join('\n'))
  assert.ok(briefs.some(b => b.startsWith('planner angles')) && briefs.some(b => b.startsWith('critic angles')), briefs.join('\n'))
  // a role agent that returns another hash than its command printed halts the run
  const liar = async (prompt, o) => { const r = await agent(prompt, o); return o.label.startsWith('critic angles') ? Object.assign(r, { relay_hash: 'ffffffffffffffff' }) : r }
  await assert.rejects(run('write-section', Object.assign({}, sr, { descriptor: { part_role: 'method', position: 'body' } }), liar), /the rules of "critic angles ch-s1" are not the resolved ones/)
  console.log('     relay requests: ' + seen.join(' | '))
})


// a section of three paragraphs (sectionLevels 1) carried to the point where its paragraphs are written: the args of the run that writes them
async function sectionReady(extra) {
  const a = Object.assign({}, base, { parent: 'ch', goal: 'Name the modalities', file: 'sec/m.tex', descriptor: { part_role: 'introduction', position: 'body' } }, extra)
  const r1 = await run('write-section', a)
  const r2 = await run('write-section', Object.assign({}, a, { unit: 'ch-s1', dryRunStore: r1.res.store, dryRunChoices: { 'ch-s1': 0 } }))
  return Object.assign({}, a, { unit: 'ch-s1', dryRunStore: r2.res.store, dryRunChoices: { '*': 0 } })
}

await check('voice genre: the check measures with --genre kappa or thesis, a paper with none; wfstore.py passes it to unit_check.py', async () => {
  for (const [genre, want] of [['kappa', / --voice --genre kappa\n/], ['thesis', / --voice --genre thesis\n/], ['paper', / --voice\n/]]) {
    const { res, lines } = await run('revise-paragraph', Object.assign({}, base, places, { genre, dryPrompts: true, paragraphs: [{ unit: 'a-p1', descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } }] }))
    const ps = prompts(lines, 'checks a-p1')
    assert.ok(ps.length && ps.every(p => want.test(p)), genre + ': ' + ps[0])
    assert.equal(res.status, 'done')
  }
  // the same paragraph: two consecutive sentences over 30 words are flagged by the paper norms, not by the kappa's
  const tmp = mkdtempSync(join(tmpdir(), 'wf-genre-'))
  writeFileSync(join(tmp, 'r.bib'), '')
  writeFileSync(join(tmp, 'v.tex'), '% plan: v1\nWe study one method in this section and we describe how it behaves on the data that we use for all of the experiments in the thesis and in the papers that it includes here.\n' +
    'We then compare it with the earlier approach, which needs far more memory and time on the larger sets that we consider here in the later chapters of this thesis and its papers.\n')
  const v = extra => JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'check', join(tmp, 'v.tex'), '--node', 'v1', join(tmp, 'none.tex'), join(tmp, 'snap/v1.r1.tex'), '--bib', join(tmp, 'r.bib'), '--voice', ...extra]).toString())
  assert.ok(v([]).voice_flags.some(f => /two consecutive sentences over 30 words/.test(f)), JSON.stringify(v([]).voice_flags))
  assert.deepEqual(v(['--genre', 'paper']).voice_flags, v([]).voice_flags, 'a paper passes no genre')
  assert.deepEqual(v(['--genre', 'kappa']).voice_flags, [], 'the kappa norms')
  assert.deepEqual(v(['--genre', 'thesis']).voice_flags, [])
  assert.equal(spawnSync('python3', ['-I', WFSTORE, 'check', join(tmp, 'v.tex'), '--node', 'v1', join(tmp, 'none.tex'), join(tmp, 'snap/v1.r2.tex'), '--bib', join(tmp, 'r.bib'), '--voice', '--genre', 'poem']).status, 2)
  rmSync(tmp, { recursive: true })
})

await check('brief fields: the decomposition returns carries, budget, facts, exclude (and a paragraph\'s heading), kept in goal data; the writer and critics get them with the parent\'s goal', async () => {
  const a = await sectionReady({ dryPrompts: true, budget: 300 })
  const { res, lines } = await run('write-section', a)
  assert.equal(res.status, 'done', JSON.stringify(res.notes))
  const g = W(res, 'ch-s1-p2').goal
  // the decomposition's fields are in the goal data of the child (set by run 2, so read from the store of that run)
  const p2 = a.dryRunStore.nodes.find(n => n.id === 'ch-s1-p2')
  assert.equal(p2.goal.heading, 'Dry heading 2.')
  assert.ok(['budget', 'carries', 'exclude', 'facts'].every(k => p2.text_keys.includes(k) || k === 'exclude'), JSON.stringify(p2.text_keys))
  assert.equal(g.status, 'done')
  const w = prompts(lines, 'writer ch-s1-p2 r1')[0]
  assert.match(w, /Goal of the parent section ch-s1:\n/, w)
  assert.match(w, /Brief from the parent \(carries[^\n]*\):\n\{[\s\S]*"goal_data": "\/tmp\/plans\/ch-s1-p2\.goal\.json"[\s\S]*"goal\.carries"[\s\S]*"goal\.budget"[\s\S]*"goal\.facts"/, w)
  assert.match(w, /Run-in heading \(the engine writes it above the marker line; never write it yourself\):\n\\paragraph\{Dry heading 2\.\}/)
  assert.match(prompts(lines, 'writer ch-s1-p1 r1')[0], /Run-in heading [^\n]*:\nnone\n/, 'the opener has none')
  assert.match(prompts(lines, 'critic rules ch-s1-p2 r1')[0], /Brief from the parent/)
  // the decomposition schema asks for them; the planner is told the unit's budget
  const r1 = await run('write-section', Object.assign({}, base, { parent: 'ch', goal: 'Name the modalities', file: 'sec/m.tex', budget: 300, descriptor: { part_role: 'introduction', position: 'body' } }))
  const r2 = await run('write-section', Object.assign({}, base, { unit: 'ch-s1', dryRunStore: r1.res.store, dryRunChoices: { 'ch-s1': 0 }, dryPrompts: true }))
  const dp = prompts(r2.lines, 'planner decompose ch-s1 r1')[0]
  assert.equal(W(r1.res, 'ch-s1').goal.budget, 300, 'args.budget is the root unit\'s')
  assert.match(dp, /Word budget of this section \(the children's budgets add up to it\):\n\{[^}]*"goal\.budget"/, dp)
  assert.match(dp, /the part of this unit's goal it carries, its word budget, the facts it may use with their sources and the points it must not make with their homes, and its run-in heading/)
  const set = W(r2.res, 'ch-s1-p1').goal
  assert.deepEqual([set.carries, set.budget, set.facts, set.exclude], ['dry part 1', 80, [{ fact: 'dry fact', source: 'dry2020' }], []])
  assert.equal(W(r2.res, 'ch-s1-p3').goal.heading, 'Dry heading 3.')
  assert.equal(W(r2.res, 'ch-s1-p1').goal.heading, undefined)
})

await check('P:S-14 headings on real files: one paragraph alone has no \\paragraph line; with several each headed one gets it above its marker, the opener none; above a bare marker once', async () => {
  const P = project()
  const texFile = join(P.tex, 'sec/x.tex')
  const args = (place, draft, heading) => Object.assign({}, P.args, { parent: 'ch', goal: 'A section.', file: 'sec/x.tex', heading, afterNode: 'ch-p1', selfTest: { place, draft } })
  const one = await run('write-section', args([{ goal: 'Alone.', heading: 'Lone heading.' }], ['Only paragraph.'], 'One'), fileAgent().agent)
  assert.deepEqual(one.res.placed, [null])
  assert.match(readFileSync(texFile, 'utf8'), /\\label\{sec:one\}\n\n% plan: ch-s1-p1\nOnly paragraph\.\n/)
  assert.doesNotMatch(readFileSync(texFile, 'utf8'), /\\paragraph/)
  const two = await run('write-section', args([{ goal: 'Opener.' }, { goal: 'Second.', heading: 'Second item.' }], ['Opening text.', 'Second text.'], 'Two'), fileAgent().agent)
  assert.deepEqual(two.res.placed, [null, null])
  assert.match(readFileSync(texFile, 'utf8'), /\\label\{sec:two\}\n\n% plan: ch-s2-p1\nOpening text\.\n\n\\paragraph\{Second item\.\}\n% plan: ch-s2-p2\nSecond text\.\n/, readFileSync(texFile, 'utf8'))
  rmSync(P.tmp, { recursive: true })
  // a bare marker: the heading goes directly above it, and only once
  const Q = project()
  writeFileSync(join(Q.plans, 'ch-p3.md'), md('ch-p3', 'ch', 'order: 3\nplace: marker\n'))
  writeFileSync(join(Q.plans, 'ch-p3.goal.json'), JSON.stringify({ version: 1, node: 'ch-p3', goal: { unit: 'paragraph', heading: 'Third item.' } }))
  const tex = join(Q.tex, 'sec/x.tex')
  writeFileSync(tex, readFileSync(tex, 'utf8') + '\n% plan: ch-p3\n\nAfter.\n')
  const b = await run('write-paragraph', Object.assign({}, Q.args, { unit: 'ch-p3', selfTest: { bare: 'Third text.' } }), fileAgent().agent)
  assert.equal(b.res.error, null)
  assert.ok(readFileSync(tex, 'utf8').endsWith('Second paragraph.\n\n\\paragraph{Third item.}\n% plan: ch-p3\nThird text.\n\nAfter.\n'), readFileSync(tex, 'utf8'))
  writeFileSync(tex, readFileSync(tex, 'utf8').replace('Third text.\n', ''))
  const again = JSON.parse(sh('python3 -I ' + WFSTORE + ' insert --plans ' + Q.plans + ' ' + tex + " --below-marker ch-p3 --above '\\paragraph{Third item.}' --text 'New.'").out)
  assert.equal(again.ok, true, again.error)
  assert.equal(readFileSync(tex, 'utf8').split('\\paragraph{Third item.}').length, 2, 'one heading line')
  rmSync(Q.tmp, { recursive: true })
})

await check('parent review: once a section\'s paragraphs are written one unit critic reads it, its items go to the named paragraphs, one revision round; a done paragraph is not revised', async () => {
  const item = { severity: 'BLOCKING', text: 'dry unit item: p2 repeats p1', target: 'ch-s1-p2' }
  const a = await sectionReady({ dryUnitItems: { 'ch-s1': [item] }, maxRounds: 2, dryPrompts: true })
  const { res, lines } = await run('write-section', a)
  assert.equal(res.status, 'done', JSON.stringify(res.notes))
  assert.equal(lines.filter(l => / critic unit ch-s1 r\d$/.test(l)).length, 1, 'one unit critic')
  const cu = prompts(lines, 'critic unit ch-s1 r1')[0]
  assert.match(cu, /relay\.py resolve academic-critique actor=critic step=rules unit=section /)
  assert.match(cu, /Children in order, with the brief each got/)
  // the item goes back to ch-s1-p2 through the revise path, one round, and to no other paragraph
  assert.deepEqual(lines.filter(l => /^\[dry \d+\] writer ch-s1-p2 r\d$/.test(l)).map(l => l.split(' ').pop()), ['r1', 'r2'])
  assert.match(prompts(lines, 'writer ch-s1-p2 r2')[0], /relay\.py resolve academic-writing actor=writer step=revise /)
  assert.match(prompts(lines, 'writer ch-s1-p2 r2')[0], /Items to apply, nothing else:\n\[[\s\S]*dry unit item: p2 repeats p1/)
  assert.ok(!lines.some(l => / writer ch-s1-p[13] r2$/.test(l)))
  assert.deepEqual(res.progress.units.map(u => [u.id, u.status, u.revised]), [['ch-s1', 'done', ['ch-s1-p2']]])
  // a done paragraph named by the review is never revised
  const store = JSON.parse(JSON.stringify(a.dryRunStore))
  store.nodes.find(n => n.id === 'ch-s1-p2').plan_status = 'done'
  const d = await run('write-section', Object.assign({}, a, { dryRunStore: store, dryPrompts: false }))
  assert.ok(d.lines.some(l => / critic unit ch-s1 r1$/.test(l)), 'the section is reviewed')
  assert.ok(!d.lines.some(l => / writer ch-s1-p2 /.test(l)))
  assert.ok(d.res.notes.some(n => /ch-s1-p2: plan status done/.test(n)), JSON.stringify(d.res.notes))
})

await check('writer output: prose and report apart; a draft with a % line, marker, heading, \\label or Word count line is refused, the file untouched', async () => {
  const a = await sectionReady({ dryPrompts: true })
  const { res, lines } = await run('write-section', Object.assign({}, a, { dryDrafts: { 'ch-s1-p1': 'Good sentence.\nWord count: 80 (budget 80).', 'ch-s1-p2': '% plan: ch-s1-p2\nText.', 'ch-s1-p3': 'Text.\n\\label{x}' } }))
  for (const k of [1, 2, 3]) assert.ok(!lines.some(l => l.endsWith(' place ch-s1-p' + k)), 'no insert for p' + k)
  assert.deepEqual(res.progress.paragraphs.map(p => p.status), ['check-failed', 'check-failed', 'check-failed'])
  assert.ok(res.notes.some(n => /ch-s1-p1: the first draft was not placed .*a "Word count" line/.test(n)), JSON.stringify(res.notes))
  assert.ok(res.notes.some(n => /ch-s1-p2: .*a `% plan:` marker line/.test(n)))
  assert.ok(res.notes.some(n => /ch-s1-p3: .*a \\label line/.test(n)))
  const w = prompts(lines, 'writer ch-s1-p1 r1')[0]
  assert.match(w, /no heading, \\label, marker or other % line, and no word count: those go in report/)
  // the lowest layer: wfstore.py insert refuses a --text line that is not prose, and writes the engine's own lines
  const tmp = mkdtempSync(join(tmpdir(), 'wf-draft-'))
  const f = join(tmp, 'x.tex')
  writeFileSync(f, 'Before.\n')
  for (const bad of ['% note', '% plan: q', '\\section{S}', '\\subsection{S}', '\\paragraph{P.}', '\\label{l}', 'Word count: 12']) {
    const r = JSON.parse(sh('python3 -I ' + WFSTORE + ' insert --plans ' + tmp + ' ' + f + ' --end --line \'% plan: q\' --text \'Fine.\' --text ' + "'" + bad + "'").out)
    assert.deepEqual([r.ok, /not prose only/.test(r.error)], [false, true], bad)
  }
  assert.equal(readFileSync(f, 'utf8'), 'Before.\n')
  const ok = JSON.parse(sh('python3 -I ' + WFSTORE + ' insert --plans ' + tmp + ' ' + f + ' --end --line \'% plan: q\' --text \'Fine, 100\\% so.\'').out)
  assert.equal(ok.ok, true)
  assert.equal(readFileSync(f, 'utf8'), 'Before.\n\n% plan: q\nFine, 100\\% so.\n')
  rmSync(tmp, { recursive: true })
})

await check('verbatim check: the check runs args.verbatimGate with args.papers, each shared run goes to the writer as a BLOCKING item; no gate, skipped and reported; papers alone refused', async () => {
  const hit = '13 words shared with A.pdf: "the method attributes the prediction to the input features that change it the most"'
  const a = Object.assign({}, base, places, { verbatimGate: 'scripts/gate.sh', papers: '/data/papers', dryVerbatim: hit, dryPrompts: true, paragraphs: [
    { unit: 'a-p1', descriptor: { paragraph_role: 'result', shape: 'point-last', position: 'body' } }] })
  const { res, lines } = await run('revise-paragraph', a)
  const ps = prompts(lines, 'checks a-p1')
  assert.ok(ps.length && ps.every(p => p.includes(" --verbatim-gate '/tmp/project/scripts/gate.sh' --papers '/data/papers'\n")), ps[0])
  const w2 = prompts(lines, 'writer a-p1 r2')
  assert.equal(w2.length, 1, 'the run goes back to the writer')
  assert.ok(w2[0].includes(JSON.stringify('verbatim text from an included paper, reword it in your own words: ' + hit).slice(1, -1)), w2[0].slice(w2[0].indexOf('Items to apply'), w2[0].indexOf('Items to apply') + 600))
  assert.ok(!prompts(lines, 'filter a-p1 r1').some(p => p.includes('the method attributes')), 'past the filter')
  assert.ok(!res.notes.some(n => /verbatim check skipped/.test(n)))
  const off = await run('revise-paragraph', Object.assign({}, a, { verbatimGate: undefined, papers: undefined }))
  assert.ok(prompts(off.lines, 'checks a-p1').every(p => !p.includes('--verbatim-gate')))
  assert.equal(off.res.notes.filter(n => /verbatim check skipped/.test(n)).length, 1, JSON.stringify(off.res.notes))
  await assert.rejects(run('revise-paragraph', Object.assign({}, a, { verbatimGate: undefined })), /args\.papers .* args\.verbatimGate/)
  // wfstore.py check calls the gate with a main file that inputs only the paragraph, and reads its hit lines
  const tmp = mkdtempSync(join(tmpdir(), 'wf-verbatim-'))
  writeFileSync(join(tmp, 'r.bib'), '')
  writeFileSync(join(tmp, 'gate.sh'), '#!/usr/bin/env bash\n# stand-in gate: MAIN [PAPERS]; a hit when the paragraph says "copied"\n' +
    'f="$(dirname "$1")/chapters/paragraph.tex"; [ -d "${2:-/nonexistent}" ] || { echo "gate: no paper PDFs in ${2:-}" >&2; exit 2; }\n' +
    'grep -q copied "$f" && { echo "gate: 1 verbatim run(s)"; echo "chapters/paragraph.tex:1: 12 words shared with p.pdf: \\"copied words\\""; exit 2; }\necho clean\n')
  sh('chmod +x ' + join(tmp, 'gate.sh'))
  mkdirSync(join(tmp, 'papers'))
  writeFileSync(join(tmp, 'v.tex'), '% plan: v1\nThis was copied from a paper.\n')
  writeFileSync(join(tmp, 'w.tex'), '% plan: v1\nThis is our own text.\n')
  const c = (file, extra) => JSON.parse(execFileSync('python3', ['-I', WFSTORE, 'check', join(tmp, file), '--node', 'v1', join(tmp, 'none.tex'), join(tmp, 'snap/v1.r1.tex'), '--bib', join(tmp, 'r.bib'), ...extra]).toString())
  const g = ['--verbatim-gate', join(tmp, 'gate.sh'), '--papers', join(tmp, 'papers')]
  assert.deepEqual(c('v.tex', g).verbatim, ['12 words shared with p.pdf: "copied words"'])
  assert.deepEqual([c('w.tex', g).verbatim, c('w.tex', g).verbatim_skipped], [[], ''])
  assert.match(c('v.tex', []).verbatim_skipped, /no --verbatim-gate/)
  const bad = c('v.tex', ['--verbatim-gate', join(tmp, 'gate.sh'), '--papers', join(tmp, 'none')])
  assert.deepEqual([bad.found, /no paper PDFs/.test(bad.error)], [false, true], bad.error)
  rmSync(tmp, { recursive: true })
})

await check('P:S-14 at decomposition: a unit of several paragraphs whose later child has no heading goes back to the planner with the missing heading as an item', async () => {
  const a = Object.assign({}, base, { parent: 'ch', goal: 'Name the modalities', file: 'sec/m.tex', descriptor: { part_role: 'introduction', position: 'body' }, dryNoHeading: [3], dryPrompts: true })
  const r1 = await run('write-section', a)
  const r2 = await run('write-section', Object.assign({}, a, { unit: 'ch-s1', dryRunStore: r1.res.store, dryRunChoices: { 'ch-s1': 0 } }))
  const d2 = prompts(r2.lines, 'planner decompose ch-s1 r2')
  assert.equal(d2.length, 1, 'a second decomposition round')
  assert.match(d2[0], /paragraph 3 of 3 \(\\"dry goal paragraph 3\\"\) has no heading/, d2[0].slice(d2[0].indexOf('Problems with'), d2[0].indexOf('Problems with') + 600))
  assert.doesNotMatch(d2[0], /paragraph 1 of 3/, 'the opener needs none')
  assert.deepEqual(['ch-s1-p1', 'ch-s1-p2', 'ch-s1-p3'].map(id => W(r2.res, id).goal.heading), [undefined, 'Dry heading 2.', 'Dry heading 3.'])
  // a single paragraph needs none: no second round
  const one = await run('write-section', Object.assign({}, a, { dryRunFanout: { paragraph: 1 }, dryNoHeading: [1] }))
  const o2 = await run('write-section', Object.assign({}, a, { dryRunFanout: { paragraph: 1 }, unit: 'ch-s1', dryRunStore: one.res.store, dryRunChoices: { 'ch-s1': 0 } }))
  assert.equal(prompts(o2.lines, 'planner decompose ch-s1 r2').length, 0)
})

console.log(failures ? failures + ' failed' : 'all passed')
process.exit(failures ? 1 : 0)
