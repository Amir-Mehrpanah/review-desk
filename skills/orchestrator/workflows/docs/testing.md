# Testing

`node test/dry-run.mjs` checks syntax, meta literals and banned calls, that the level scripts match
`src/engine/*.js`, the sha256 against node, the dry runs of every level (pauses,
variants, order within a file, the cap at `maxRounds` (default 2, a larger one, a refused one), a done unit refused by every write path and kept by a decomposition, a heading supplied by the decomposition,
a section planned as subsections then paragraphs with `sectionLevels` 2 and straight as paragraphs with 1, the brief fields of a
decomposition (carries, budget, facts, exclude, a paragraph's heading) in goal data and in the writer's and critics' briefs,
the voice genre (`--genre kappa|thesis` in the check, none for a paper, and on a real file the kappa norms), run-in headings
on real files (none for a paragraph alone, the opener none, above a bare marker once), the parent review of a section (one
unit critic, its item revised in the named paragraph only, one round, a done paragraph not revised), a draft that is not
prose only refused by the engine and by `wfstore.py insert`, voice flags of the check
forced to the writer past the filter (with the keep-the-user's-words direction when there are user sentences), the verbatim
check (the gate and papers passed to the check, a shared run forced to the writer, skipped and noted once without a gate,
papers without a gate refused, `wfstore.py check` against a stand-in gate), P:S-14 at decomposition (a missing heading
on a later paragraph sent back to the planner, none needed by the opener or a lone paragraph),
positions of a root unit read off a real plan tree with dropped siblings), the summary on a temporary plan tree (control data only and no prose, its sha256 against the engine's, problems, the load in self-hashed pieces joined into the summary, a piece copied wrong once asked again, twice refused), saves on it (changed goal keys, appended records, new ledger entries numbered after the file's, a goal kept as `goal_previous` by the file, a failing save), the placement of
new units through `wfstore.py` (plan nodes only, the .tex unchanged until a draft, then marker and draft inserted together, a heading with its first paragraph), the
marker-based check (cite keys only against the bibliography the main file declares, a key in a nested paper's .bib
reported missing; with `--voice`, `unit_check.py` flags), briefs that name goal files and keys instead of carrying their text (a revision with a recorded goal, sentence plan and ledger), rule text (every role brief carries one resolve command with a descriptor the script resolved and no rule text; the relay
agents return only the manifest; a role agent's wrong manifest hash halts the run and no agent runs after it), and a run in
which every manifest and every role brief's command run on the real relay, with exactly one `load summary` agent and one per summary piece per run
and a role agent that returns a different hash halting it; and the per-unit write locks with the real `wfstore.py` (`args.dryRealLocks` sends a dry run's lock and unlock calls to the agent hook): a second run on another paragraph of the file being written goes, one on the same paragraph halts at load, the same nonce re-takes its own lock, and the unlock command the refusal names clears a stale lock; two nonces on sibling paragraphs both lock, a paragraph and its parent section under two nonces refused either way, an older engine's per-file lock honoured both ways; parallel `wfstore.py insert` processes at different markers of one file all land; and `check --plans --nonce` leaves another run's paragraphs (held or released since the snapshot) and its new paragraphs out of the outside changes, while this writer's change in a free paragraph is still one.
`args.dryRun` replaces every agent with a logged stub; a dry result's `store` is the summary the next run would load and
its `ops` what its saves sent. `dryRunStore` (a result's `store`), `dryPrompts` (log every prompt), `dryRunPlaces`,
`dryRunWrongHash` (the label of a role agent that returns a wrong manifest hash), `dryRunChoices` (`{node: index}`,
`{'*': 0}` or a comment string), `dryRunFanout`, `dryRunRounds`, `dryVoiceFlag` (a voice flag the round-1 check
returns), `dryVerbatim` (a shared run the round-1 check returns when `verbatimGate` is set), `dryNoHeading` (1-based
paragraph children the dry planner leaves without a heading until an item asks for one) and `dryUserSentences` (the set-up's user-written sentences) drive it.
