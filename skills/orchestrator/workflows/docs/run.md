# How one run proceeds

Each run loads the control data of its units from the plan tree (one summary, `store.md`) and moves every node as far
as it can, in waves; after each wave it posts new angles and saves what the wave changed. The working agents read the
rest of the goal data (goals, angles, sentence plans, earlier ledger entries) from the goal files their briefs name. Per unit: the planner states the goal and proposes angles; a plan critic checks the
set; the angles go to the review page and the unit waits. After the choice the planner decomposes the unit
into children (goal, role, shape, heading, narrative role among siblings; positions are read off the plan tree), and gives
the unit itself a heading when it has none, and names the child that is the home of each point the unit argues in full
(the point homes, `store.md`); the plan critic checks them, at most `maxRounds` rounds (default 2). In the same wave the
children become plan nodes (`wfstore.py add-unit`, a paragraph's goal only in its goal data); nothing is written to a
.tex file. A paragraph enters its file with its first draft: the writer drafts into the run (round 1 of a new paragraph
edits no file), and the marker line `% plan: <id>` and the draft are inserted together, sha256 checked, after the
previous sibling's paragraph (after the section's `\label` when first). A new part's or section's heading and
`\label{sec:<slug>}` (`ch:` under `\chapter`; `sec:<parent label>:<slug>` for a subsection) are written in the same insert as
its first drafted paragraph. A paragraph whose marker is already in its file, bare (followed by a blank line or the file's
end, as the review desk's Create node leaves it), gets only its draft, directly below that marker. A run that stops
before a draft leaves the .tex unchanged.
A node with plan status done (`status: done` in `plans/<id>.md`) is never written: `revise-paragraph` and every write
path refuse it with a note and `refused` in the result, a walk skips it, and a decomposition keeps a done child as it is,
never re-planning or re-placing it. A section is planned top-down: one under a part or
document is decomposed into subsections (sections nested in it, unit `section`, each with its own angle step), and
a subsection into paragraphs; `sectionLevels` sets the depth (default 2; 1 decomposes a section straight into
paragraphs), and the planner's brief says which of the two each call returns. A node that already has children is
never decomposed again. A paragraph's children are its sentence plan. The writer writes the whole paragraph in one call from that plan; then the
mechanical checks (diff scope, cite keys, new comments, words, and the voice norms measured by `unit_check.py`
unless `voice` is false), the critic steps in parallel (rules, claims,
voice, math when the unit has math), a code filter (an item that repeats one of this run's ledger entries, or names
the ledger entry it repeats, goes no further), a filter agent against the whole ledger, and the next round,
at most `maxRounds` (default 2). The mechanical failures go to the writer as BLOCKING items without the filter;
each measured voice flag is one (source `voice-check`), a flag on a user-written sentence included: the writer keeps
the user's words and meets the limit by the smallest change (splits the sentence, moves a clause). A sentence that still fails after round one gets its own critic call. When the critics converge, a
blind reader gets only the location; a compare call routes its findings to the writer, planner, ledger or
user. When all children of a section, part or document are done, the unit gets a critic and blind reader of
its own, and items go back to the paragraphs they name. Work on one file runs in order; files run in parallel. Across runs, a run takes a write lock on every .tex file it will write at load, before any agent writes (`wfstore.py lock`, `store.md`), and a file locked by another run halts it there; a file a decomposition names later is locked before its scaffold writes it. `finish()` and every halt or error the engine catches release the locks.
