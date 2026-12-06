# Review desk

A small self-hosted web page for reviewing a LaTeX project, in the spirit of
Overleaf: the source and the PDF side by side, with comments, plan status,
human-in-the-loop items and citation checks drawn on both. It runs on
127.0.0.1, uses only the Python standard library and keeps its own data in
`var/`.

![The example paper: plan statuses, source with status marks, PDF with grounding icons, items to decide](docs/screenshots/paper-chromium-13-grounding.png)

## Features

- **PDF and source side by side**, linked by SyncTeX: a click on a source line
  highlights its output in the PDF, a double-click in the PDF opens the source
  line.
- **Comments anchored to the source** (a selection in the editor or in the PDF,
  a plan node or an item); they follow the text through later edits. Words
  selected in the PDF (or Alt+clicked) map to their source words through
  marks the build puts at each word, and each comment's icon shows in the PDF
  just after its text. The marks go only in prose (paragraphs, the items of
  lists, headings; never in a table, math, a float or any other environment)
  and change nothing typeset; when a build with them fails, the desk builds
  again at once without them, publishes that PDF and says so in the build
  status. Each row of the comments list has **Resolve** (**Reopen**) and
  **Delete** (asked first, in the row) of its own, so the thread need not be
  opened; Delete is offered on a thread all of whose messages are one's own or
  Claude's.
- **Draft comments**: what is typed in a new comment's box is kept on the
  server as one's draft (saved a moment after the last key, and at once when
  the box is left, e.g. by selecting text elsewhere); an empty box makes none.
  A draft shows as the comment icon in outline, "Draft comment", at its text in
  the editor and the PDF, and as a Draft row in the comments list (kept by
  "open only"); a click reopens the box with its text, to post or delete.
  Drafts are their author's only (on every device), follow the text through
  edits like comments, are in no count, build mark or CLI listing, and an
  `@claude` in one queues nothing until it is posted. A reply being typed is
  no draft: it survives redraws of the open thread only.
- **Ask Claude**: the sparkles button on a selection opens a chat with Claude,
  and `@claude` in any comment queues a request for it. The mention picks the
  model: `@claude` the default model, `@opus` or `@fable` that model (more in
  the project's `agent.models` config); Claude's answer says which model
  answered, and a session that fails quotes Claude's own error. Each request
  gets its own Claude session at once (up to `agent.max_sessions`, default 4);
  two on the same or touching lines of a file run one after the other
  ([agent.py](reviewdesk/agent.py)). **Stop** on the request's chip (asked
  first, in the chip) cancels a queued request or ends a running session
  (its claude process and everything it started); the thread says "Stopped
  by NAME.", and changes the session already made stay for Discard in the
  changes view. **Details** on the chip of a working request opens the
  session's last steps (up to 50), each with its time: its tool calls, its
  text, the subagents it starts, and the progress of a workflow or background
  agent it runs, which also keeps the step line moving while the session waits
  on one. A session is stopped when it shows no progress for
  `agent.idle_minutes` (default 20: no event of its own, of its workflows or of
  its background agents) or has run for `agent.timeout_minutes` (default 480,
  a hard cap); its answer says which limit fired. A request to commit runs
  `review-desk queue commit`, which commits the changes on the paragraphs the
  comment is on (each with its heading, plan marker and the blank lines after
  it) and nothing else, each with the HEAD lines it replaces; the default
  message names the committed lines.
- **Change bars against git** in the editor gutter and the PDF margin, with
  the old text on click, and **Commit** and **Discard** from the page. A
  change is one paragraph's: git's hunks are split so that none holds two
  paragraphs (a paragraph with its heading, `% plan:` marker and the blank
  lines after it), even where git makes one hunk of a section rewritten
  wholesale. The old side of each piece is the old paragraph it pairs with:
  same heading, marker or label first, never two with different headings or
  markers, then by order and shared words; a new paragraph with no
  counterpart is an insertion of its own, an old one a deletion of its own
  ([diff.py](reviewdesk/diff.py)). Each piece commits or discards alone and
  leaves the others as they were. The settings' **Show** section has two
  independent toggles for them, remembered per viewer: **Diff bars** (on by
  default) shows or hides the gutter marks and the PDF change bars; **Diff
  underline** (off by default) shows the changed words in both panes, like a
  word processor's track changes: added words get a thin green underline,
  removed words appear in red, struck through, where they were removed (in
  the editor as a widget beside the text, which stays as it is; in the PDF
  above the line at that place). The PDF places come from the build's word
  marks ([diffmarks.py](reviewdesk/diffmarks.py)): an added word is
  underlined from its typeset start to its end, a removed text sits at the
  end of the word just before it or the start of the word just after it.
  Where no word mark gives the exact place (math, a command's argument, a
  caption, footnote or table, a word broken across lines, a line edited since
  the build) nothing is drawn in the PDF. A click on a removed word, or on a
  PDF mark, opens the change view.
- **Plan status marks**: each plan node's status (done, trial, draft, redo,
  stale, ...) beside its heading in the editor and the PDF; a right-click
  changes it.
- **Paragraph nodes by marker**: the line `% plan: <node id>` directly above a
  paragraph places that plan node there (a label first, then the marker, then
  a heading). In a file with markers the plan pane lists each paragraph
  without one under its section's node, with **Add node** (writes the marker
  and a new plan file), a node whose marker is gone with **Remove node**, and
  two nodes on one paragraph; nothing is written without a click. A writing
  loop adds a node the same way with `review-desk plan add-node` (below).
- **Human-in-the-loop items** to decide, review or approve, each opening its
  lines and page; verdicts are queued for Claude
  ([format](docs/hitl-format.md)).
- **Goal data on plan nodes**: one tree, the plan tree. A node's writing-loop
  goal data (`<id>.goal.json` beside its plan file,
  [format](docs/goal-format.md)) shows in its detail panel: goal, takeaway,
  sentence goals, the angle rounds to choose from (or to ask for
  variants by a comment), and the writing-loop status, which a click changes
  apart from the plan status.
- **Goal tab: from a marker to a written paragraph.** Type `% plan: <new id>`
  above a paragraph, or above a blank line for one not written yet, and save:
  **Create node** makes the node (backlog; over a blank line it also writes
  the placeholder line `paragraph` below the marker, which the writing loop
  replaces). Under the node's comments, its **Goal** tab takes the goal (the
  takeaway, one sentence) into the node's goal data, **Ask Claude for
  angles** queues a Claude chat that proposes angles on the node, an angle of
  one's own is written in the node's comment box and posted with **Add as
  angle**, and the one chosen goes into the goal data.
  **Write paragraph** (once there is a goal and the marker is above a
  paragraph) queues a Claude chat that runs the `write-paragraph` loop for the
  node with the args from the project's `writing` config; the thread shows its
  progress, and the loop sets the node to `trial` once it has written it.
- **Citation grounding**: a green shield, yellow warning or red danger icon on
  each citation, from `cited_papers/grounding.json`
  ([format](docs/grounding-format.md)); hovering shows the claim, the quote
  from the cited paper with its page, and a **Redo check** button.
- **Compile**, at the level chosen in the settings (the build status says
  how long each compile took): **Full**, **Edited part only**
  (LuaLaTeX): one pass of the main file up to the end of the top-level
  `\input` or `\include` part that holds the files changed since the last full
  compile, the parts after it left out, with the full compile's `.aux`
  (`reviewdesk/onlypart.py`); a full compile, with the reason in the build
  status, whenever the part's pages could differ from a full compile's; or
  **Edited part alone (preview)** (LuaLaTeX): one pass of that part alone, the
  other parts left out, the document ended after it and no page before it
  shipped out, with the full compile's `.aux` and its counters where the part
  starts (page, chapter, equation, ...), so its numbers, pages and references
  are the full compile's while what the parts left out set for it (an
  acronym's first use, a macro) may differ; Edited part only instead, with the
  reason, when the part does not start at the top of a page in the full
  compile, starts elsewhere alone, or the pass has a TeX error. With
  LuaLaTeX every pass forks from a warm engine that has already loaded the
  preamble (`reviewdesk/texfork.py`); the desk starts those engines in the
  background when it starts and after each build (`review-desk warm`), so no
  compile waits for one. Builds run without the calling shell's `SHLVL`, `_`,
  `OLDPWD` and `PWD` and the service manager's ids of the desk's start, so one
  started from the page or from any shell keeps that engine. An unchanged tree
  reuses the last PDF. The Edited part levels show in the dropdown only when
  the project's engine is LuaLaTeX.
- **LaTeX engine** in the settings (gear): pdfLaTeX, XeLaTeX or LuaLaTeX, the
  project's `build.engine`, shared by every viewer. The server writes that one
  value into the config file the desk was started with (the rest of the file
  stays as it is) and the next compile uses it; it refuses while a build runs.
  Leaving LuaLaTeX stops the project's warm engines; choosing it starts them.
  The settings' build facts say which engine compiled the PDF.
- **Live reload**: a file or a grounding record changed on disk shows in the
  page within seconds, without a reload.

## Quick start

Needs Python 3.10 or newer, git, and TeX for the build (`latexmk` when
present).

```sh
./review-desk publish paper           # build the example with SyncTeX and bundle it
./review-desk serve --port 8765       # then open http://127.0.0.1:8765/
```

The example, `examples/paper`, is a two-page paper with plan nodes in several
statuses (`examples/paper-plans/`), items to decide
(`examples/paper-hitl.json`), goal data on one paragraph's node
(`examples/paper-plans/03-related-attribution.goal.json`) and grounding records. One of them is a real check: the sentence on attribution
methods in `sections/related.tex` cites Zhou et al. (2022), and the record
quotes the paper, which ships with the example (below). The other records are
fixtures for the tests.

### The cited paper

`examples/paper/cited_papers/zhou22.pdf` (and its text in
`cited_papers/text/zhou22.txt`) is Yilun Zhou, Serena Booth, Marco Tulio
Ribeiro and Julie Shah, "Do Feature Attribution Methods Correctly Attribute
Features?", AAAI 2022, arXiv:2104.14403v2
(<https://arxiv.org/abs/2104.14403>), distributed under the Creative Commons
Attribution 4.0 licence (<https://creativecommons.org/licenses/by/4.0/>),
unmodified.

## Adding your own project

Put your projects in `review-desk.local.json` beside `review-desk.json` (git
ignores it; when it exists it is read instead, so copy the `paper` entry if
you still want the example). See [config.py](reviewdesk/config.py) for every
key.

```json
{
  "data_dir": "var/data",
  "projects": {
    "mybook": {
      "title": "My book",
      "latex_root": "/path/to/mybook",
      "main": "main.tex",
      "plan_dir": "/path/to/plans",
      "hitl": "/path/to/hitl.json",
      "build": {"engine": "lualatex", "commands": "auto"}
    }
  }
}
```

Then `./review-desk publish mybook` and restart `serve`. The engine can be
changed later from the settings panel without a restart. The desk writes into
your repository only when you save (into the working tree, uncommitted) or
press **Commit**; builds run in a copy under `var/build/`.

A writing loop places a new paragraph's plan node and finds its goal data with:

```sh
review-desk --config CFG plan add-node PROJECT --file FILE --line N --parent ID   # prints the new id
review-desk --config CFG plan goal PROJECT ID                                     # prints <plan dir>/ID.goal.json
review-desk --config CFG plan status PROJECT ID trial                             # a written paragraph's plan status
```

`add-node` does what **Add node** does: it writes `% plan: <new id>` above the
paragraph whose first line is line N of FILE (relative to the LaTeX root) and
a plan file `<ID>-p<N>.md` under the parent. It refuses (exit 1, with the
reason) a line that is not the first line of a prose paragraph and a
paragraph that has a marker already. `plan status` sets a node's plan status
through the plans tool, as the page's status menu does, and rereads the plan.

**Write paragraph** needs the project's `writing_root` and a `writing` entry
in its config, `{"scripts": "/path/to/wf", "genre": "thesis"}` (optional
`"bib": [...]`): the request names `<scripts>/write-paragraph.js` and its args
`root` (writing_root), `plansDir` (plan_dir), `texRoot` (latex_root), `unit`,
`goal`, `desk` (this project and config), `genre`, `bib` and a new `nonce`.
The desk's Claude runs it with the Workflow tool.

## Tests

```sh
python3 -m unittest discover -s tests -t .      # about 40 s
tests/e2e/run.sh paper chromium [BROWSER]       # real browser, see below
tests/e2e/run.sh <project> firefox              # your own project, see below
python3 tests/thesis_check.py --config review-desk.local.json --project thesis \
    --chapter chapters/introduction.tex --scratch /tmp/thesis-check   # marks change nothing
```

`tests/thesis_check.py` checks that the desk's marks change nothing in a real
project's PDF. In a scratch directory (it writes nowhere else, and waits while
the live desk builds) it builds the project with marks (a comment at every word
of the chapter too) and without any (`"marks": false`), each as a full build
and at the edited-part level (the chapter edited), and compares every word box of every page (pdftotext
`-bbox`, 0.01 pt), the `.toc` and `.out` files and the PDF outline. It prints
the marks placed, the build seconds and the PDF sizes, and PASS (exit 0) only
when all four builds succeeded with their marks and everything is identical.

The tests that run TeX use the bin directory in `$REVIEW_DESK_TEX` when it is
set, else the `pdflatex` on `PATH`, and skip when there is neither
(`REVIEW_DESK_TEX=/path/to/texlive/bin/x86_64-linux python3 -m unittest ...`).

The unit tests cover the SyncTeX parser and both lookup directions (and that
the browser's `sync.js` answers exactly as the Python does), comment
anchoring after insertions, deletions, re-wrapping and edits, the plan-tree
and hitl parsers (the JSON format: validation and anchor resolution), the store, the `@claude` queue and hitl verdicts, drafts (their author's only, never queued until posted, their anchors following edits, posting one a comment) and deleting a whole thread, accounts and sessions,
the file lock across threads and processes, bundle staging and pruning,
saves into the working tree (no commit or branch, mode kept, a change on disk
since loading refused, path and symlink escapes), the branchless snapshot
repository and an old repository's `review` branch kept, publishing a saved
edit and the Compile endpoint with a
stand-in build command (the saved edit is built, the stale state clears, the
build runs in the background and only once, a failed build reports the LaTeX
errors and keeps the old bundle, the last status survives a restart, what ran
at each compile level), the compile levels with real LuaLaTeX builds (the
edited part only, the part alone and its fallbacks), the HTTP API (login required, forged authors ignored,
range requests, host and origin checks), the goal data (on its plan node at
publish, a file of another node refused, the writing-loop status written to
the goal data only, the angle round trip through `angles add` and `angles
status` as the writing loop runs them), `plan add-node` (the desk's Add node,
its refusals) and `plan goal`, and a real `pdflatex` build of the
example through `texbuild.py` when TeX is present.

`tests/e2e/run.sh` publishes into a throwaway data directory, creates an
account, starts a server on a free port and drives the page with Playwright
(`playwright-core`, installed under `var/tools`, using the browsers already in
`~/.cache/ms-playwright`): login, plan node → source and PDF, hitl item →
file, line and page, click → PDF highlight, double-click and Ctrl+click →
source line, a drag over PDF text selects it (one line, across lines, zoomed
in with Dim on) and Ctrl+C copies it while a single click does not jump, comments on a source range (with `@claude`, its queued and working chips, claimed and answered by the CLI, stopped from the chip after its confirmation),
words selected or Alt+clicked in the PDF, a plan node and a hitl item, angles, a plan node's goal data (one
tree, no Goals tab; its loop status chip, takeaway, requests and sentences, ranked current round, choice,
edit, own angle and comment read back by `angles status`, the loop status changed in its goal data only), an edit saved with Ctrl+S into the
clone's working tree (no Save button, no commit, no branch) and a save over a change
made on disk refused with 409, the
stale-PDF notice, comments and forward search following the edit, the dark
theme (toggle, contrast, survives a reload, follows the system), the
highlight fading and flashing again, `\ref` and `\cite` links jumping to
page 2 (pointer and outline on hover), Compile (running status with the user, new PDF in
place, stale notice cleared, log, forward search on the compiled edit; each
compile level of the dropdown, with LuaLaTeX: the edited part only, the
edited part alone with the full compile's numbers and page numbers, and the
full compile instead with its reason), the
layout (toggles hide and show each pane and the others take its space, the
file explorer opens files and marks the open one, keyboard toggles with a
focus ring, close buttons, a divider drag and arrow keys,
the layout surviving a reload, a reload returning to the PDF page and the open file and line, a plan node reopening a hidden PDF pane, a PDF
double-click reopening a hidden editor, stacked panes at 600 px, the toolbar
in the dark theme, and the page with `localStorage` blocked, which starts at the top of the PDF), plan nodes with
no Source line (one placed by its heading, one by its parent, with the
notice), the PDF keeping its place while its pane is hidden, pins following a
zoom, a reply being typed surviving another post, comment highlights (light blue, hover popover, click opens the thread; resolved: the grey comment glyph), grounding icons above-right of the hyperref label and following a rewritten grounding.json live, logging in again after the session ended keeping unsaved
edits, a JSON hitl item selecting exactly its resolved lines with the whole range highlighted in the PDF and its detail panel, Approve and Revise (Esc cancels, feedback sent) landing in the queue, settled items leaving the list and coming back with show settled, a withdrawn verdict, the diff gutter in the editor and the PDF change bars with their old text, Commit from the editor's change view (prefilled message, Esc cancels, the commit lands in a throwaway clone of the example made by `run.sh` and the mark goes), the changed word of a modified line marked with the word class, the PDF change bar exactly at its changed line's typeset text, plan markers (unplanned paragraphs under their section's node, Add node writing the marker and the plan file, Remove node after a confirmation, two nodes on one paragraph shown on both), drafts (a composer left with text becomes an outline draft glyph and a Draft row, reopened with its text from either, posted as a comment and gone; an empty one makes none), the comments list's Resolve, Reopen and Delete on a row without opening the thread, the Show toggles Diff bars and Diff underline (independent, remembered across a reload, bars hidden in the gutter and the PDF, an added word underlined and a removed word struck through in the editor and exactly at the typeset words in the PDF), and no console errors: 266 checks. Screenshots of the example go to
`docs/screenshots/`; screenshots of your own project go to
`docs/screenshots/private/`, which git ignores. `run.sh paper` builds the
example with the TeX on `PATH`. `run.sh <project>` takes the project from
`review-desk.local.json`, reuses its last build (`var/build/<project>`, from
an earlier `publish`) and reads the places it checks (the `PLAN` object in
`run.sh`, with that project's node names, files, lines and pages) from
`tests/e2e/local/<project>.json`, which git ignores.

