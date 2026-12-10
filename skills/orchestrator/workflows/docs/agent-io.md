# What an agent may carry

Rules for the engine's own steps (`src/engine/*.js`): how a result may pass through an agent. Read before changing
any step that has an agent run a command or copy text.

A script cannot run a command, so agents run them. An agent's copy is trusted only in these forms:

- **Fixed relay data is not copied at run time.** The descriptor dimensions, the classifier's output schema, the
  skill descriptions and `classify.md` are embedded in each level script by `build.mjs` (`src/relay-static.mjs`,
  constant `RELAY_STATIC`). At run time one agent returns only the sha256 of the same commands' output; when it
  differs from the embedded hash the run stops before any work and says to rebuild.
- **Every result has a schema.** No step parses JSON out of an agent's free text; a command's JSON comes back as
  fields.
- **Store data is never copied, only named.** The script loads only the control data of the plan tree (`wfstore.py
  summary`: ids, order, statuses, numbers, short fields, key names; `store.md`), copied in pieces of at most 2,500
  characters, one haiku agent per piece in parallel through its schema; each piece is checked against its own sha256
  (a mismatch is asked once more, a second stops the run) and the joined pieces against the summary's. Working agents read
  goals, angles, sentence plans and ledger texts from the goal files their briefs name by path and key.
- **Rule text is never copied.** A role agent runs the resolve command its brief gives and returns only the
  manifest hash it got; a different hash halts the run (`injection.md`).
- **Long text is copied only with its sha256** (saved ops, inserted lines), and a copy that does
  not match is asked for again.
- **A failed agent call is asked once more**; a second failure stops that step with its reason. A critic step that
  fails twice leaves its round unjudged: the paragraph stops as `critic-failed`, is never marked done, and the
  next run takes it up again. A paragraph whose
  set-up fails twice is marked `setup-failed`, left out of the run and named in the report.
- **A paragraph is placed exactly or not at all.** Its only place is its marker line `% plan: <id>`; a run refuses
  to start when a unit's marker is missing or doubled, and the check never diffs against a guessed paragraph: a
  paragraph it cannot place stops as `check-failed`. Lines the engine writes (a draft with its marker, headings) come back
  checked by their sha256; new node ids come from the command that made them.
- **No agent writes more than it can output.** A save is cut into pieces of at most 6,000 characters, and one agent
  writes at most two of them; agents write in parallel, every piece is checked by its sha256, and only then does one
  agent join and apply them. A revision run saves after each paragraph, so a run that stops early keeps its
  finished ledgers.
