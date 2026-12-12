# Invoking a workflow

```
Workflow({ scriptPath: '/home/amir/.claude/skills/orchestrator/workflows/write-section.js',
           args: { root: '/abs/project', plansDir: '/abs/plans', texRoot: '/abs/project/tex', parent: '<plan id>',
                   goal: '<the user\'s words>', file: 'sections/method.tex', heading: 'Method', genre: 'paper',
                   desk: { project: 'paper', config: '/abs/review-desk.json' }, nonce: '<anything new>' } })
```

Common args: `root` (absolute project root, git; snapshots go to `root/writing/wf-run`), `plansDir` (the plan
tree, required), `texRoot` (the LaTeX root every `file` is relative to, as in the plan tree; default `root`),
`desk` (`{project, config, cmd, unitPrefix}`; `unitPrefix` defaults to `plan:`; `project` is required for the
`write-*` scripts, since new paragraphs become plan nodes through the desk), `genre`, `motivation`, `reader`,
`termsFile`, `bib` (list of .bib paths; default: the .bib files the main file declares with `\bibliography{...}` or
`\addbibresource{...}`, never every .bib under `texRoot`), `main` (the main .tex file relative to `texRoot`, read
for its bibliography when `bib` is not given; default: the one .tex directly in `texRoot` with `\documentclass`, and
the check fails when there is not exactly one), `wfstore` (a command), `verbatimGate` (the project's
verbatim gate script, called `SCRIPT MAIN.tex [PAPERS_DIR]` with exit 0 clean and 2 with `chapters/F:L: N words shared
with P: "..."` lines; relative to `root`; each paragraph check runs it on the paragraph, and each shared run goes to
the writer as a BLOCKING item; without it the check is skipped and the run notes say so), `papers` (the gate's
papers folder; default the gate's own; refused without `verbatimGate`), `voice`
(default true: the mechanical check also measures each paragraph against the voice norms), `sectionLevels` (how deep
sections nest: 2, the default, plans a section as subsections and each subsection as paragraphs; 1 plans a section
as paragraphs; 3 adds subsubsections), `headingCommands` (overrides by level, keys `part`, `section`, `subsection`,
`subsubsection`; default for thesis `\chapter`, `\section`, `\subsection`, `\subsubsection`, for paper `\section`,
`\subsection`, `\subsubsection`, `\paragraph`), `askAngles` (units that pause for an angle choice; default document, part, section, paragraph),
`maxAgents` (default 300), `maxRounds` (the round cap of every loop: writer rounds per paragraph per run, angle and
decomposition attempts, unit-check rounds; any positive integer, default 2; it only bounds the convergence test, a
loop that converges stops earlier), `nonce` (required: new for each run; it owns the run's write locks, one per plan unit it writes, `store.md`; a resumed run with the same nonce keeps its own), `dryRun`.

A unit is a plan node id. Existing unit: `unit`; one without goal data also needs `goal` and, for a part or
section, `file` and `label` (the `\label` of its heading). New unit: `parent` (the plan node it goes under), `goal`
(verbatim), and below document level `file`; optional `heading`, `afterNode` (the plan id of the paragraph to
insert after; else the end of the file), `math`, `budget` (the new or goal-less unit's word budget, which its
decomposition divides among its children), `descriptor` (`paragraph_role`, `shape`, `genre`, and `part_role`
as a record; a classify step fills only a missing role or shape). The result names the new `unit`;
resume with it. `revise-paragraph`: `paragraphs: [{unit, purpose?, requests?, previous?, descriptor?}]`, or `unit`;
`requests` verbatim.

`position`, `parent_position` and `part_role` are facts of the plan tree, read off it for every unit, the run's root
included: the position among the parent's children that are not `dropped`, the parent's among its own siblings, and
the `role` of the enclosing node whose goal data has `unit: part` (else the nearest `part_role` recorded on the node
or above). They are never classified; a run note names a unit for which no part role is recorded.

`goal` and `purpose` are a takeaway: one declarative sentence of what the reader comes away with, never an edit.
The edit goes in `requests` (verbatim). A `purpose` replaces the recorded goal; without either, the set-up agent
derives the takeaway from the paragraph. No code judges whether it is a takeaway; the critics do.

The review desk starts `write-paragraph` itself from a plan node's Goal tab (**Write paragraph**): a Claude chat whose
request names this script and the args `root`, `plansDir`, `texRoot`, `unit`, `goal`, `desk {project, config}`,
`genre` (and `bib`), `nonce`, taken from the desk's project config (`writing_root`, `plan_dir`, `latex_root`,
`writing.genre`, `writing.bib`).
