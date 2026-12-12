# The store: goal data on the plan tree

One tree: the plan tree (`args.plansDir`). A unit is a plan node `<id>.md`; its goal data is `<id>.goal.json` beside
it, in the format of goal format v1 (`version`, `node`, `context`, `goal`, `rounds`, `sentences`, `ledger`,
`revisions`, `migrated_from`). The plan node's `status:` is the plan status; `goal.status` is the loop's (goal-set,
angles-proposed, variants-requested, angle-chosen, plan-checked, scaffolded, written, done, or cap, replan,
scaffold-failed, setup-failed, critic-failed, check-failed). Neither writes the other. One exception, through the
desk: once a paragraph's writer loop has run (a draft), its plan status becomes `trial` with
`review-desk --config <cfg> plan status <project> <id> trial` (the desk's one writer of plan status, the plans
tool); a node the desk's Create node made stays `backlog` until then. A refusal is a run note.

- `context` sits on the node the loop treats as the document root; a node reads the nearest one above it.
- `rounds`: angle rounds, each `{round, kind, base (the id of the angle a variant round varies), feedback, angles}`. `sentences`: a paragraph's sentence plan,
  ids `<paragraph>.n<k>`. `ledger`: the unit's ledger record or null: `entries` (outcome applied, dropped, parked,
  for-user or taste), `rounds` (writer rounds so far; the next loop starts after it), `status`, `open`,
  `deliveries` (relay request and manifest hash of every role brief). `revisions`: migrated records stay as written; each
  loop appends `{run, mode (draft, revise or unit-check), from, to, status, open, requests}`.
- `wfstore.py` owns the files. The script holds only the control data it steers by; `wfstore.py summary` (same scope
  arguments the run's units and `--partial` parent give) prints it as one JSON line. The load copies it in pieces, as
  a save writes its ops: one haiku agent runs `summary ... --pieces-to <work dir> --piece-chars 2500` (args.summaryPieceChars), which
  writes `<work dir>/summary.<sha12>.json` cut into pieces of whole nodes of at most that many canonical characters
  (problems with piece 1) and prints only `{sha256, pieces}`; then one haiku agent per piece, in parallel, runs
  `wfstore.py summary-piece FILE I` and returns `{piece, pieces, sha256, problems, nodes}` through the `SUMMARY_PIECE`
  schema. A piece whose copy differs from its own sha256 is asked for once more, then the run halts naming the piece;
  the joined pieces must have the whole summary's sha256. Copies older than an hour are removed by the next load. The summary carries its own sha256 over a canonical form (no
  null, false, 0, empty string, list or object; keys sorted: `prune` and `canonical` in both `wfstore.py` and
  `05-store.js`); a copy whose hash differs stops the run before any work. Scope: the run's units and their
  descendants in full, their ancestors, their siblings and their parents' siblings in part (enough to read every
  position off the tree). Per node, and nothing else:

  | field | why the control flow needs it |
  |---|---|
  | `id`, `children` (ordered ids) | the tree's shape: walk order, positions, leaves of a unit, lanes |
  | `plan_status` | `dropped` children are neither walked nor counted; a paragraph already on `trial` is not set again |
  | `partial` | a node loaded in part is context only; only its context is ever saved |
  | `marker` (file of `% plan: <id>`) | a paragraph is placed by its marker: the run refuses an unplaced unit; the file is the paragraph's lane and location |
  | `goal`: `unit`, `status` | the walk (`frontier`) and the level check |
  | `goal`: `role`, `shape`, `part_role`, `genre`, `math` | the relay descriptor of every brief; `part_role` of the enclosing part |
  | `goal`: `heading`, `heading_placed`, `label`, `file`, `after` | a decomposition asks for a heading only when there is none; the scaffold writes a heading and places children after a label, a node or at the end of a file; a paragraph's `heading` is its run-in `\paragraph{}` heading, written above its marker when its unit has more than one paragraph |
  | `goal`: `goal_source` | which goal heading the planner's brief uses |
  | `goal`: `angle.chosen`, `handled_comments`, `variant_request` (`base_id`, `rejected`) | the angle choice: which angle was chosen, which review comments are handled, what a variant round varies |
  | `text_keys` | the other goal keys in the file: a brief names those it needs by file and key; a revision keeps a recorded goal |
  | `context` (`genre`, `keys`) | the node that holds the document context, its genre (descriptor), and which context keys a brief can name |
  | `rounds` (`round`, `angles` as `id`, `desk_id`) | the next round and angle ids; matching a choice on the review page to its angle |
  | `sentences` (`id`, `role`), in full only | per-sentence critic targets and their descriptor |
  | `ledger` (`rounds`, `entries` count), in full only | where the next writer loop starts; new entries are numbered after `L1..L<entries>` |
  | `revisions` (count), in full only | the number of the next revision record |

  Ledger entry ids are `L1..Ln` in order by construction; `summary` names a file whose ids are not as a problem, and a
  run with a problem refuses to start. No prose is loaded: goals, angles' labels and summaries, the user's angle text,
  sentence plans, ledger entry texts, context motivation and reader stay in the files.
- Working agents read goal data from the files themselves. A brief gives every goal field the run holds (control data,
  and whatever this run set or made: a sharpened goal, new angles, a new sentence plan, this run's ledger entries) by
  value, and every other field by its file and keys, `{goal_data: <plansDir>/<id>.goal.json, read: [keys]}`, with one
  line saying how to read them (`05a-goal-refs.js`). Since what the run made is given by value, a brief never depends
  on a save having reached the files.
- A save sends only what the run changed since the load or the last save: `goal` sets the changed goal keys and unsets
  removed control keys (`copy` keeps a key's old value under another, as `goal_previous`, in the file); `set` replaces
  `context` or a new sentence plan; `append` adds new angle rounds, revision records and ledger deliveries; `ledger`
  sets the ledger record's `rounds`, `status`, `open`; `entry` upserts one ledger entry. `apply` writes each file
  atomically under the desk's lock `.<id>.goal.json.lock`. A save that fails does not stop the run: its ops stay
  pending and the result lists any left under `unsaved.ops`.
- The point homes: `<plansDir>/points.json`, one file per plan tree, so that every point of the document is made in
  full in one node only. Format: `{"version": 1, "points": [{"id", "point", "home"}]}`; `point` is the point in one
  sentence, `home` the plan id of the node that makes it in full (it and its descendants may argue it; any other node
  refers to it by a cross-reference of at most one clause). The file is optional: absent means no point has a home
  yet, and no goal.json key changes. A decomposition above the sentence plan returns, besides its children, `points`:
  `{child (1-based), point}` for a new point, `{child, point_id}` to move a point already homed in this unit down to
  a child. A new point's id is `<decomposed node id>#<k>`, so ids never collide and need no counter. The run holds
  what its decompositions returned (`STATE.points`; a retried decomposition replaces its own) and saves each once
  its home child has its plan id: op `{"op":"points","node":<decomposed node>,"items":[{"id","point","home"}]}`,
  which `wfstore.py apply` upserts by id under `<plansDir>/.points.json.lock` (a known id gets the new home). Every
  planner, plan critic, writer, text critic and unit critic brief carries the slot `Point homes of the document`:
  the file's path, how to read it, and this run's homes by value (`set_this_run`); the blind reader gets none.
  The rules that use it: `P:D-14`, `P:X-13`, `W:OS-19` (academic-writing), `C:D-14`, `C:X-13`, `C:OS-19`
  (academic-critique).
- A paragraph is found only by its marker line `% plan: <id>`: the lines below it up to the next blank line. A
  placed paragraph's goal data stores no file; a paragraph not drafted yet has no marker and stores its file. Every new
  unit, a paragraph included, is a plan node from `wfstore.py add-unit` and nothing in any .tex file; its goal stays in
  the plan data. The paragraph enters the file with its first draft (`wfstore.py insert`: marker line and draft
  together, after the previous sibling's paragraph or the section's `\label`; for a node whose marker is in the file
  already, bare, the draft alone directly below it: `insert --below-marker`, its run-in heading by `--above`), the draft's
  lines as `--text` (refused unless prose only), and a heading and `\label` with the first
  paragraph below it; only then `wfstore.py source` (a heading's label) and `wfstore.py marked` (`place: marker`) update the
  plan nodes. A node has no `place: marker` before its marker is in the file: the review desk archives a
  `place: marker` node whose marker is gone, and leaves one without it (checked with `plan sync --dry-run`).
- Write locks, one run per plan unit: `wfstore.py lock PLANS TEXROOT --nonce N [--what TEXT] UNIT...` creates
  `<plansDir>/.locks/unit.<id>.lock` holding `{kind, unit, nonce, what, time}`. Another nonce's lock on the same
  unit, an ancestor or a descendant (the `parent:` chain of the plan nodes) refuses it, and so does an older
  engine's per-file lock (`<hash of the file's real path>.lock`) on a file of the unit's markers; two runs on sibling
  paragraphs of one file both go. The check and the take are one step under `.locks/.units.flock`, and a refused call
  takes none; a lock `N` already holds is kept (the same run re-entering). The run halts at load with the unit, the
  holder's unit, nonce, what and lock time, and the command that clears it: `wfstore.py unlock PLANS TEXROOT UNIT`
  (`--nonce N` removes only N's). A crashed run leaves its locks; nothing guesses whether a lock is stale or times it
  out: when the named run is not running, run that command. `unlock` logs each release in `.locks/released.jsonl`
  (two days). A still-running engine built before unit locks calls `lock ... --unit LABEL FILE.tex`: it gets the old
  per-file lock, refused while another run holds a unit with a marker in the file.
- One write to a .tex file at a time: every write is safe against another run writing another paragraph of the
  same file at once. `wfstore.py insert --plans PLANS` (the only store command that writes a .tex file) reads the file,
  finds its anchor (marker, label) and writes it atomically under an exclusive flock on
  `.locks/tex.<hash of the file's real path>.flock`; a writer changes its paragraph only with the Edit tool (exact
  replacements, refused when the file changed since it read it; never the whole file). `wfstore.py check --plans
  --nonce` counts the paragraphs of units another run holds or released since the snapshot as one line each (their
  run-in heading with them), and a hunk that only adds lines around a new one (its first draft and headings) as that
  run's, so another run's write is never an outside change to revert. `add-unit` runs under `.locks/.add-unit.flock`.
- `<root>/writing/wf-run/snap/<node>.r<n>.tex`: the file after each writer round. `wfstore.py check --node ID` diffs
  the paragraph against the previous one (changed sentences, lines outside it, comment lines added or removed, new
  cite keys missing from the document's bibliography (`bib`, else the .bib files the main file declares), words, and with `--voice` the FLAG items of `unit_check.py --unit paragraph` (`--genre kappa|thesis` passed through from the node's genre; a paper passes none) as
  `voice_flags` (with `--genre kappa|thesis` its "paper as subject" items are there even without `--voice`), and with `--verbatim-gate` the runs the paragraph shares with the papers as `verbatim`, else a
  `verbatim_skipped` reason) and writes the changed sentence pairs beside the snapshot; when the text
  is frozen, one agent reads that file and names the changes no request or item asked for.
