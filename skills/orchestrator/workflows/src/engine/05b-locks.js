// ---------------------------------------------------------------- write locks: per plan unit for a run, per file for one write

// Within a run, units of one file share a lane (lanes, in order). Across runs, a run locks each plan unit it writes
// (`wfstore.py lock`, <plansDir>/.locks/unit.<id>.lock): another run is refused the same unit, an ancestor or a
// descendant of it, and goes on any other unit, a sibling paragraph of the same file included. The locks are taken at
// load, before any agent writes; a new unit's lock right after its plan node is made, before any text of it is written.
// Every write to a .tex file is safe against another run writing another paragraph of it at once: `wfstore.py insert`
// reads, checks its anchor and writes under the file's short flock; a writer edits with the Edit tool only (an exact
// replacement, refused when the file changed since it read it); `wfstore.py check --plans --nonce` leaves the
// paragraphs of other runs' units out of the outside changes. finish() and every exit the engine controls release
// the locks (13-run.js). A crashed run leaves its locks; the refusal names the holder and the exact `wfstore.py unlock`
// command (docs/store.md).
const NONCE = A.nonce != null && A.nonce !== '' ? String(A.nonce) : DRY ? 'dry' : null
const HELD = new Set()           // plan ids this run holds the lock of
const LOCKED = { type: 'object', required: ['ok', 'error'], properties: { ok: BOOL, error: STR } }
const lockCmd = (verb, units, what) => WFSTORE + ' ' + verb + ' ' + shq(PLANS) + ' ' + shq(TEX) + ' --nonce ' + shq(NONCE) +
  (what ? ' --what ' + shq(what) : '') + units.map(u => ' ' + shq(u)).join('')
// a unit under one this run holds is covered by that lock
function covered(id) {
  for (let n = STATE && STATE.nodes.get(id); n; n = parentOf.get(n.id)) if (HELD.has(n.id)) return true
  return HELD.has(id)
}

// takes the locks of the units not covered yet; another run's lock on one, above or below, halts this run before it
// writes (`done` says what was written before, when something was)
async function lockUnits(units, what, done) {
  const todo = [...new Set(units.filter(Boolean))].filter(u => !covered(u))
  if (!todo.length) return
  if (!NONCE) throw new Error('args.nonce is required: it names this run\'s write locks on its units')
  const r = await call('Run this one command and do nothing else:\n\n    ' + lockCmd('lock', todo, what) +
    '\n\nIt prints one JSON object; return its fields ok and error exactly as printed.',
    { label: 'lock ' + todo.join(' '), phase: 'Load', model: 'haiku', effort: 'low', schema: LOCKED, live: A.dryRealLocks, dry: () => ({ ok: true, error: '' }) })
  if (r.ok !== true) halt('this run writes ' + todo.join(', ') + ', and another run is writing one of them, a unit above or a unit below; ' +
    (done || 'nothing was written') + '. ' + (r.error || 'the lock command failed'))
  for (const u of todo) HELD.add(u)
}

// releases every lock this run holds; runs after a halt too, and never throws
async function releaseLocks() {
  if (!HELD.size) return
  const units = [...HELD]
  HELD.clear()
  const cmd = lockCmd('unlock', units)
  try {
    await call('Run this one command and do nothing else:\n\n    ' + cmd + '\n\nIt prints one JSON object; return its fields ok and error exactly as printed.',
      { label: 'unlock ' + units.join(' '), phase: 'Report', model: 'haiku', effort: 'low', schema: LOCKED, live: A.dryRealLocks, always: true, dry: () => ({ ok: true, error: '' }) })
  } catch (e) { notes.push('the write locks of this run were not released: run `' + cmd + '`') }
}
