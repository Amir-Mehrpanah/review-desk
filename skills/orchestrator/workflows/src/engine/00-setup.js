// ===== engine: shared by every level script =====
// build.mjs joins src/engine/*.js in name order into each level script; edit these files, then run `node build.mjs`.
// Control flow only. The script fixes each role agent's relay descriptor and gives it the exact resolve command; the
// agent runs it and applies its output as its rules, and returns the manifest hash it got (03-relay.js). No prompt
// tells an agent to choose a descriptor or to open a skill file.

const A = args || {}
const DRY = !!A.dryRun
const RELAY = A.relayScript || '$HOME/.claude/skills/relay/scripts/relay.py'
const DESK = Object.assign({ cmd: '$HOME/review-desk/review-desk', config: null, project: null, unitPrefix: 'plan:' }, A.desk || {})
const ROOT = A.root                        // project root (git); snapshots and save files go under ROOT/writing/wf-run
const PLANS = A.plansDir                   // the plan tree: <id>.md and its goal data <id>.goal.json
const TEX = A.texRoot || ROOT              // LaTeX root: every unit's file is relative to it, as in the plan tree
const WORK = A.workDir || (ROOT + '/writing/wf-run')
const SNAP = WORK + '/snap'
const CAP = A.maxAgents == null ? 300 : A.maxAgents
// the round cap of every loop: writer rounds per paragraph, angle and decomposition attempts, unit-check rounds; it
// only bounds the convergence test. args.maxRounds, any positive integer; default 2
const MAX_ROUNDS = A.maxRounds == null ? 2 : Number(A.maxRounds)
if (!Number.isInteger(MAX_ROUNDS) || MAX_ROUNDS < 1) throw new Error('args.maxRounds must be a positive integer (default 2), not ' + JSON.stringify(A.maxRounds))
// the units that pause for an angle choice; default document, part, section and paragraph
const ASK = A.askAngles || ['document', 'part', 'section', 'paragraph']
const VOICE = A.voice !== false
if (A.papers && !A.verbatimGate) throw new Error('args.papers is the papers folder of the verbatim gate: give args.verbatimGate (the gate script) with it')
const CHILD_UNIT = { document: 'part', part: 'section', section: 'paragraph', paragraph: 'sentence' }
// a section may nest: one at nesting depth d (1 under a part or document, 2 under a section) decomposes into sections
// while d < args.sectionLevels (default 2: section, then subsection), else into paragraphs; 1 = sections of paragraphs
const SECTION_LEVELS = A.sectionLevels == null ? 2 : Number(A.sectionLevels)
if (![1, 2, 3].includes(SECTION_LEVELS)) throw new Error('args.sectionLevels must be 1, 2 or 3 (default 2), not ' + JSON.stringify(A.sectionLevels))
// heading commands by level: part, then section, subsection, subsubsection by nesting depth; args.headingCommands overrides
const HEADING = Object.assign(
  (A.genre === 'paper' ? { part: '\\section', section: '\\subsection', subsection: '\\subsubsection', subsubsection: '\\paragraph' }
    : { part: '\\chapter', section: '\\section', subsection: '\\subsection', subsubsection: '\\subsubsection' }),
  A.headingCommands || {})
// expected agents per action (first number) and worst case (second); relay calls included before caching; a
// decomposition includes placing its children
const COST = { angles: [5, 11], decompose: [7, 15], paragraph: [24, 36], unit: [10, 30], io: [1, 1] }

let spent = 0
let nullRun = 0                // consecutive agent calls that returned null (01-agent.js)
let waveNulls = 0              // agent calls in the current wave that returned null
let waveResults = 0            // agent calls in the current wave that returned a result
let halted = null              // the defect that stopped the run (halt); every later agent call throws it
const deliveries = []          // {node, label, request, hash} for every relay delivery used this run
const notes = []               // run notes for the report
