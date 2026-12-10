// What the engine needs from the relay that does not depend on the run: the descriptor dimensions, the
// classifier's output schema, the skill descriptions and the classifier instructions. build.mjs embeds them in
// every level script, so no agent copies them at run time; test/dry-run.mjs fails when the embedded copy is
// older than the skills. At run time one agent returns only the sha256 of the same commands' output, and the
// engine stops before any work when it differs from the embedded hash.
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const relayDir = join(homedir(), '.claude/skills/relay')
const relay = (...a) => execFileSync('python3', [join(relayDir, 'scripts/relay.py'), ...a], { encoding: 'utf8' })

// the same outputs, in the same order, as STATIC_COMMANDS in src/engine.js
export function relayStatic() {
  const raw = [relay('schema', 'academic-writing'), relay('schema', '--output', 'academic-writing', 'orchestrator'),
    relay('describe', 'academic-writing'), relay('describe', 'orchestrator'), readFileSync(join(relayDir, 'classify.md'), 'utf8')]
  const dims = {}
  const s = JSON.parse(raw[0])
  for (const k of Object.keys(s.properties || {})) { const a = s.properties[k].anyOf; if (a && a[0].enum) dims[k] = a[0].enum }
  const classifySchema = JSON.parse(raw[1]); delete classifySchema.$schema
  return { hash: createHash('sha256').update(raw.join(''), 'utf8').digest('hex'), dims, classifySchema, skills: raw[2] + raw[3], instructions: raw[4] }
}
