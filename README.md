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
  status.
- **Ask Claude**: the sparkles button on a selection opens a chat with Claude,
  and `@claude` in any comment queues a request for it. The mention picks the
  model: `@claude` the default model, `@opus` or `@fable` that model (more in
  the project's `agent.models` config); Claude's answer says which model
  answered, and a session that fails quotes Claude's own error. Each request
  gets its own Claude session at once (up to `agent.max_sessions`, default 4);
  two on the same or touching lines of a file run one after the other
  ([agent.py](reviewdesk/agent.py)).
- **Change bars against git** in the editor gutter and the PDF margin, with
  the old text on click, and **Commit** from the page.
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
- **Compile**, at the level chosen in the settings, each labelled with its
  last build's seconds on this project: **Full**, or **Edited part only**
  (LuaLaTeX): one pass of the main file up to the end of the top-level
  `\input` or `\include` part that holds the files changed since the last full
  compile, the parts after it left out, with the full compile's `.aux`
  (`reviewdesk/onlypart.py`); a full compile, with the reason in the build
  status, whenever the part's pages could differ from a full compile's. With
  LuaLaTeX every pass forks from a warm engine that has already loaded the
  preamble (`reviewdesk/texfork.py`); the desk starts those engines in the
  background when it starts and after each build (`review-desk warm`), so no
  compile waits for one. Builds run without the calling shell's `SHLVL`, `_`,
  `OLDPWD` and `PWD` and the service manager's ids of the desk's start, so one
  started from the page or from any shell keeps that engine. An unchanged tree
  reuses the last PDF.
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

Then `./review-desk publish mybook` and restart `serve`. The desk writes into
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
and hitl parsers (the JSON format: validation and anchor resolution), the store, the `@claude` queue and hitl verdicts, accounts and sessions,
the file lock across threads and processes, bundle staging and pruning,
saves into the working tree (no commit or branch, mode kept, a change on disk
since loading refused, path and symlink escapes), the branchless snapshot
repository and an old repository's `review` branch kept, publishing a saved
edit and the Compile endpoint with a
stand-in build command (the saved edit is built, the stale state clears, the
build runs in the background and only once, a failed build reports the LaTeX
errors and keeps the old bundle, the last status survives a restart), the HTTP API (login required, forged authors ignored,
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
in with Dim on) and Ctrl+C copies it while a single click does not jump, comments on a source range (with `@claude`, its queued and working chips, claimed and answered by the CLI),
words selected or Alt+clicked in the PDF, a plan node and a hitl item, angles, a plan node's goal data (one
tree, no Goals tab; its loop status chip, takeaway, requests and sentences, ranked current round, choice,
edit, own angle and comment read back by `angles status`, the loop status changed in its goal data only), an edit saved with Ctrl+S into the
clone's working tree (no Save button, no commit, no branch) and a save over a change
made on disk refused with 409, the
stale-PDF notice, comments and forward search following the edit, the dark
theme (toggle, contrast, survives a reload, follows the system), the
highlight fading and flashing again, `\ref` and `\cite` links jumping to
page 2 (pointer and outline on hover), Compile (running status with the user, new PDF in
place, stale notice cleared, log, forward search on the compiled edit), the
layout (toggles hide and show each pane and the others take its space, the
file explorer opens files and marks the open one, keyboard toggles with a
focus ring, close buttons, a divider drag and arrow keys,
the layout surviving a reload, a reload returning to the PDF page and the open file and line, a plan node reopening a hidden PDF pane, a PDF
double-click reopening a hidden editor, stacked panes at 600 px, the toolbar
in the dark theme, and the page with `localStorage` blocked, which starts at the top of the PDF), plan nodes with
no Source line (one placed by its heading, one by its parent, with the
notice), the PDF keeping its place while its pane is hidden, pins following a
zoom, a reply being typed surviving another post, comment highlights (light blue, hover popover, click opens the thread; resolved: the grey comment glyph), grounding icons above-right of the hyperref label and following a rewritten grounding.json live, logging in again after the session ended keeping unsaved
edits, a JSON hitl item selecting exactly its resolved lines with the whole range highlighted in the PDF and its detail panel, Approve and Revise (Esc cancels, feedback sent) landing in the queue, settled items leaving the list and coming back with show settled, a withdrawn verdict, the diff gutter in the editor and the PDF change bars with their old text, Commit from the editor's change view (prefilled message, Esc cancels, the commit lands in a throwaway clone of the example made by `run.sh` and the mark goes), the changed word of a modified line marked with the word class, the PDF change bar exactly at its changed line's typeset text, plan markers (unplanned paragraphs under their section's node, Add node writing the marker and the plan file, Remove node after a confirmation, two nodes on one paragraph shown on both), and no console errors: 186 checks. Screenshots of the example go to
`docs/screenshots/`; screenshots of your own project go to
`docs/screenshots/private/`, which git ignores. `run.sh paper` builds the
example with the TeX on `PATH`. `run.sh <project>` takes the project from
`review-desk.local.json`, reuses its last build (`var/build/<project>`, from
an earlier `publish`) and reads the places it checks (the `PLAN` object in
`run.sh`, with that project's node names, files, lines and pages) from
`tests/e2e/local/<project>.json`, which git ignores.

