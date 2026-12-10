// ---------------------------------------------------------------- agent wrapper, budget, dry stubs

// opts.always: runs after a halt and past the cap (the release of the run's locks); opts.live: a dry run calls the
// agent hook for it all the same (args.dryRealLocks, the lock tests)
async function call(prompt, opts) {
  if (halted && !opts.always) throw halted
  spent++
  if (spent > CAP && !opts.always) throw new Error('agent cap ' + CAP + ' reached; raise args.maxAgents to continue')
  if (DRY) {
    log('[dry ' + spent + '] ' + opts.label)
    if (A.dryPrompts) log('[prompt ' + opts.label + ']\n' + prompt)
    // args.dryNull (a regexp source): the calls whose label matches go to the agent hook, as live ones do (null-return tests)
    if (!opts.live && !(A.dryNull && new RegExp(A.dryNull).test(opts.label))) return opts.dry ? opts.dry(prompt) : stub(opts.schema)
  }
  const o = { label: opts.label, phase: opts.phase }
  if (opts.schema) o.schema = opts.schema
  if (opts.model) o.model = opts.model
  if (opts.effort) o.effort = opts.effort
  // an agent that fails or returns nothing is asked once more; a second failure stops the step with its reason
  for (let n = 1; ; n++) {
    try {
      const r = await agent(n > 1 ? prompt + '\n\n(Second request: the first one returned no usable result.)' : prompt, n > 1 ? Object.assign({}, o, { label: o.label + ' (again)' }) : o)
      if (r == null) {
        nullRun++; waveNulls++
        // an account at its usage limit returns null for every call; stop instead of spending the budget on a dead run
        if (nullRun >= NULL_RUN_MAX) halt(NOTHING_MSG)
        throw new Error('agent returned nothing: ' + opts.label)
      }
      nullRun = 0
      waveResults++
      return r
    } catch (e) {
      if (e === halted || n > 1 || /invalid JSON Schema/.test(String(e && e.message))) throw e
      log(opts.label + ': ' + (e && e.message) + '; asking once more')
      spent++
    }
  }
}

// consecutive agent calls that returned null before the run halts; a wave with calls and no result halts it too (11-walk.js)
const NULL_RUN_MAX = 8
const NOTHING_MSG = 'agents return nothing, probably a usage limit; the run stopped to save the budget. Resume with the same nonce later.'

// a defect that stops the whole run: no agent is called after it, and the run ends with it (13-run.js)
function halt(message) {
  halted = halted || new Error(message)
  throw halted
}

function stub(schema) {
  if (!schema) return 'dry'
  if (schema.enum) return schema.enum[0]
  if (schema.anyOf) return stub(schema.anyOf[0])
  if (schema.oneOf) return stub(schema.oneOf[0])
  const t = Array.isArray(schema.type) ? schema.type[0] : schema.type
  if (t === 'object') {
    const o = {}
    for (const k of Object.keys(schema.properties || {})) o[k] = stub(schema.properties[k])
    return o
  }
  if (t === 'array') return Array.from({ length: schema.minItems || 0 }, () => stub(schema.items || {}))
  if (t === 'boolean') return false
  if (t === 'integer' || t === 'number') return 0
  if (t === 'null') return null
  return 'dry'
}

function budget_check(estimate, what) {
  if (halted) throw halted        // no work starts after a halt
  log('expected agents for ' + what + ': ' + estimate[0] + ' (worst ' + estimate[1] + '); spent ' + spent + ', cap ' + CAP)
  if (spent + estimate[0] > CAP) {
    throw new Error('refused: ' + what + ' needs about ' + estimate[0] + ' agents, ' + (CAP - spent) +
      ' left under the cap of ' + CAP + '. Pass a larger args.maxAgents or a smaller unit.')
  }
}
