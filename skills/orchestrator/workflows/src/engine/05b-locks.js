// ---------------------------------------------------------------- per-file write locks: one run per .tex file

// Within a run, units of one file share a lane (lanes, in order); across runs, a lock file per .tex file the run
// writes keeps a second run off it (orchestrator/scale/batch.md rule 1). `wfstore.py lock` takes them atomically at
// load, before any agent writes, and refuses when another nonce holds one; a scaffold takes the lock of a file the
// decomposition named first. finish() and every exit the engine controls release them (13-run.js). A crashed run
// leaves its locks; the refusal names the holder and the exact `wfstore.py unlock` command (docs/store.md).
const NONCE = A.nonce != null && A.nonce !== '' ? String(A.nonce) : DRY ? 'dry' : null
const HELD = new Set()           // files (relative to TEX) this run holds the lock of
const LOCKED = { type: 'object', required: ['ok', 'error'], properties: { ok: BOOL, error: STR } }
const lockCmd = (verb, files, unit) => WFSTORE + ' ' + verb + ' ' + shq(PLANS) + ' ' + shq(TEX) + ' --nonce ' + shq(NONCE) +
  (unit ? ' --unit ' + shq(unit) : '') + files.map(f => ' ' + shq(f)).join('')

// takes the locks of the files not held yet; another run's lock halts this run before it writes
async function lockFiles(files, unit) {
  const todo = [...new Set(files.filter(Boolean))].filter(f => !HELD.has(f))
  if (!todo.length) return
  if (!NONCE) throw new Error('args.nonce is required: it names this run\'s write locks on its files')
  const r = await call('Run this one command and do nothing else:\n\n    ' + lockCmd('lock', todo, unit) +
    '\n\nIt prints one JSON object; return its fields ok and error exactly as printed.',
    { label: 'lock ' + todo.join(' '), phase: 'Load', model: 'haiku', effort: 'low', schema: LOCKED, live: A.dryRealLocks, dry: () => ({ ok: true, error: '' }) })
  if (r.ok !== true) halt('this run writes ' + todo.join(', ') + ', and a file of it is being written by another run; nothing was written. ' +
    (r.error || 'the lock command failed'))
  for (const f of todo) HELD.add(f)
}

// releases every lock this run holds; runs after a halt too, and never throws
async function releaseLocks() {
  if (!HELD.size) return
  const files = [...HELD]
  HELD.clear()
  const cmd = lockCmd('unlock', files)
  try {
    await call('Run this one command and do nothing else:\n\n    ' + cmd + '\n\nIt prints one JSON object; return its fields ok and error exactly as printed.',
      { label: 'unlock ' + files.join(' '), phase: 'Report', model: 'haiku', effort: 'low', schema: LOCKED, live: A.dryRealLocks, always: true, dry: () => ({ ok: true, error: '' }) })
  } catch (e) { notes.push('the write locks of this run were not released: run `' + cmd + '`') }
}
