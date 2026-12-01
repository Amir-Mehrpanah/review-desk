# Review desk

A small self-hosted page for reviewing a LaTeX project the way Overleaf does:
the plan tree, the human-in-the-loop items and the comments on the left, the
editable source in the middle, the PDF on the right, and every selection
linked to the other panes through SyncTeX.

Version 1. It runs on 127.0.0.1 only and has not been deployed anywhere.

![The example paper in the review desk](docs/screenshots/paper-chromium-4-source-comment-claude.png)

## Contents

1. [Running it](#running-it)
2. [What the page does](#what-the-page-does)
3. [The command line](#the-command-line)
4. [Architecture](#architecture)
5. [Data formats](#data-formats)
6. [Accounts and authentication](#accounts-and-authentication)
7. [Edits and git](#edits-and-git)
8. [Deploying to the home machine (not done)](#deploying-to-the-home-machine-not-done)
9. [Measurements](#measurements)
10. [Tests](#tests)
11. [Known gaps](#known-gaps)

## Running it

Needs Python 3.10 or newer and git. Nothing to install: the code runs from the
checkout and uses only the standard library. Building a PDF needs TeX
(`latexmk` is used when present; without it `reviewdesk/texbuild.py` runs the
engine, biber or bibtex, makeglossaries and makeindex itself).

```sh
cd review-desk
./review-desk publish paper           # SyncTeX build in var/build/paper, then a bundle in var/data
./review-desk serve --port 8765       # http://127.0.0.1:8765/
```

`review-desk.json` holds one project, `examples/paper`: a two-page paper with
a plan tree, a hitl file and a goal tree
(`examples/paper/writing/paper/tree.json`), used by the tests. Your own
projects go in `review-desk.local.json` beside it, which git ignores; when it
exists it is read instead of `review-desk.json` (so copy the `paper` entry
into it if you still want the example). The order is `--config`, then
`$REVIEW_DESK_CONFIG`, then `review-desk.local.json` and `review-desk.json` in
the current directory, then the same two beside the code.

To add a project, add an entry under `projects` in `review-desk.local.json`
(see [config.py](reviewdesk/config.py) for every key): LaTeX root, main file,
optional plan directory, hitl file and writing root (where the writing
workflows keep `writing/<doc>/tree.json`), and either a build or a prebuilt
PDF (plus its `.synctex.gz`). A build uses the TeX on `PATH` unless its
`path` names a TeX bin directory. Then `./review-desk publish <project>` and
restart `serve`, which reads the config when it starts.

```json
{
  "data_dir": "var/data",
  "projects": {
    "mybook": {
      "title": "My book",
      "latex_root": "/path/to/mybook",
      "main": "main.tex",
      "build": {"engine": "lualatex", "commands": "auto"}
    }
  }
}
```

The desk writes into the project's repository only by a save (into its working
tree, never committed) and by **Commit** (below); the build runs in a copy
(`var/build/<project>/src`). Each
full publish mirrors the project into the copy with rsync: a file removed
from the project goes from the copy too, while the TeX outputs (`.aux`,
`.pdf`, `.synctex.gz`, `.bbl`, ...) stay, so the next build starts warm.

## What the page does

- **Panes** (Overleaf-like, [layout.js](reviewdesk/static/js/layout.js)).
  Five panes, left to right: the file explorer, the plan pane, the source
  editor, the PDF and the comments panel. The toolbar under the header has a
  toggle per pane (`aria-pressed`). Every pane header
  has a close button (×); the shown panes share the row, so a hidden pane's
  space goes to the others. The dividers between panes drag (or take the
  arrow keys when focused). The shown panes and their widths are remembered
  per browser in `localStorage` (`rd-layout`; without storage the page starts
  from the default each time). A linked selection reopens a pane it needs: a
  plan, goal or hitl selection reopens the editor and the PDF, a double-click
  in the PDF reopens the editor, and commenting reopens the comments panel (a
  plain click on a source line highlights the PDF without reopening it).
  A reload comes back where the reader was: the PDF place, the open file with
  its cursor and scroll, the selection and the tabs are kept per project in
  `localStorage` (`rd-place-PROJECT`), the same place a Compile reload keeps.
  Below 760 px the shown panes stack and the page scrolls.
  ![Layout with the file explorer](docs/screenshots/paper-chromium-10-layout.png)
- **File explorer**: the project's source files from the published bundle as
  a folder tree; a click opens the file in the editor, and the open file is
  marked. Files with nothing in the PDF are greyed.
- **Diff gutter** (like VS Code, [diff.js](reviewdesk/static/js/diff.js), `GET /api/p/P/diff?path=&base=`): lines changed against the selected hitl item's `base` (else HEAD: the source repository's HEAD now, read from the project's git repository, so a line committed after the last build stops showing without a publish) get a blue (modified), green (added) or red-triangle (deleted) mark left of the line numbers and a bar in the PDF margin; a click (Alt+D on the line) shows the old and new lines, Esc closes. Hunks are git's own (`git diff --no-index -U0` of the two texts, [diff.py](reviewdesk/diff.py); difflib only if git cannot run); in a modified hunk the lines get the light colour and the changed words (a token diff on the server, `old_spans`/`new_spans`) a stronger one, like VS Code. Against HEAD the change view (editor widget or PDF popover) has **Commit** and **Commit file**; see [Commit](#commit-into-the-source-repository).
  ![Diff gutter and PDF change bar](docs/screenshots/paper-chromium-11-diff.png)
- **Plan pane**, two tabs: the plan tree (status mark, title, note;
  collapsible; a chip for angles and open comments) and the goal trees of the
  writing workflows ("Goals", one per document: per node its heading or
  takeaway, unit, id, role, position and status).
- **Status marks** ([statusmarks.js](reviewdesk/static/js/statusmarks.js)): the plan pane's status icon (✓ done, ◐ trial, ...) beside the text: in an editor gutter left of the diff gutter, at each plan node placed by its `\label` or heading (inherited and file-only places get none) and at each goal-tree node's `% wf:` marker; and as a small button in the PDF's left margin, level with the heading or the first text line, left of the diff change bars. The title gives node, status and note; a click selects the node without changing the layout. *Status marks* in the toolbar hides them (remembered per browser, `rd-status-marks`). Right-click a mark to change the status (below).
  ![Status marks in the gutter and the PDF margin](docs/screenshots/paper-chromium-12-status-marks.png)
- **Changing a status** (status edit, [statusedit.py](reviewdesk/statusedit.py), `POST /api/p/P/status {kind: "plan"|"goal", node, doc?, status}`, logged-in users): a right-click on a status mark (on a focused PDF mark also Shift+F10 or the context-menu key), a click on a status icon in the plan pane or on the status chip of the detail panel opens a menu of the statuses (arrows, Enter, Esc). A plan node's goes through the plans tool (`plans status S ID --plans-dir DIR`, which writes the roll-up of the ancestors; its refusal comes back as a 409 with its message), a goal-tree node's through the workflows' `wfstore.py apply`; the desk writes no plan or store file itself. The server then rereads the plan and goal trees (as `publish --plan-only`; skipped while a build runs, which rereads them anyway), answers with every changed node (rolled-up ancestors included), logs who changed what in its log, and the page redraws marks and panes without a reload.
- **HITL panel** (human in the loop), two tabs: the hitl items to decide,
  review or approve ("To decide", grouped by section, with kind and place;
  only the first 10 unsettled items of the file are listed, so the file's
  order is the priority) and all comment threads (open only, or all). An
  item's detail panel shows its kind, text, notes, options (the recommended
  one marked) and each place as `file:lines (p N)`, and has **Approve** and
  **Revise** (a feedback box, Send; Esc cancels). A verdict is a message on
  the item's thread, queued for Claude like `@claude`; the item gets a badge
  (Approved, Revise requested), leaves the list (the next one moves up) and
  comes back with *show settled*; **Withdraw** takes the verdict back. The
  file format is in [docs/hitl-format.md](docs/hitl-format.md).
  A filter box in each pane narrows its list. Below the list, the detail
  panel shows the selected item, its comments, a reply box and, for a plan or
  goal-tree node, its angles; when the comments panel is hidden, the detail
  panel moves under the plan tree.
- **Linked selection.** A plan node opens its `**Source:**` file at its
  `\label` and scrolls the PDF to that place; a node without one opens the
  heading that carries its title, or else its parent's place, and then the
  detail panel says "No exact place; showing the parent section" (see
  [Plan-node places](#plan-node-places)). A goal-tree node opens its file
  below its marker line `% wf:<doc>:<node>` and, when text follows the
  marker, scrolls the PDF there. A hitl item opens its file with its first
  place's lines selected (a hidden editor stays hidden) and highlights the
  SyncTeX rects of the whole range in the PDF, scrolled to the first; when SyncTeX lands
  more than two pages away from the item's own `pNN`, or there is no SyncTeX
  data, the stated page wins. A click on a source line highlights its output
  in the PDF (forward search). A double-click or Ctrl+click in the PDF opens
  the source line (inverse search); as in Overleaf, a single click or a drag
  selects text, which Ctrl+C copies. A comment goes to its anchor. The yellow
  highlight flashes and fades out after about a second; the next jump
  flashes it again.
- **Links in the PDF.** hyperref links (`\ref`, `\cref`, `\cite`, the table
  of contents) jump to their target in the PDF; web links open in a new tab.
  The links come from the PDF's link annotations (PDF.js's annotation
  layer), so links made with `hidelinks` work too and show a pointer and an
  outline on hover.
- **A goal-tree node with no text yet** opens where its text will go (its
  marker; else after its `after` anchor, under the parent's heading, or at
  the end of its file, the node's or its nearest ancestor's) and the detail
  panel says "Not written yet (status: ...); it will go in <file>".
- **Comments** on a source range or PDF text (select it: a comment icon shows
  just above the selection's end; click it or press Ctrl+Alt+M; Esc hides it;
  [selcomment.js](reviewdesk/static/js/selcomment.js)), on a PDF spot (Alt+click), on a plan node, a
  goal-tree node or a hitl item. Threads have replies, open/resolved, and the author from the
  login. In the editor, the text of an open source comment has a light blue
  highlight (a dark-theme variant too; [commentmarks.js](reviewdesk/static/js/commentmarks.js)); hovering
  it shows the thread's messages, a click opens the thread in the sidebar. A
  resolved comment loses the highlight and shows the selection-comment glyph,
  grey, at the end of its text (same hover and click). PDF spot comments show
  the same glyph as a pin, blue, grey once resolved. The marks follow their
  text after edits; resolved ones show whatever the list's "open only" filter. A message that contains `@claude` is queued for Claude.
  Until the answer arrives, the thread shows a status chip: "queued — waiting for
  Claude", then "Claude is working…" with Claude's note once a session runs
  `queue claim`; the page polls every 4 s while any request is open (20 s otherwise).
- **Grounding** ([grounding.py](reviewdesk/grounding.py), [grounding.js](reviewdesk/static/js/grounding.js)):
  - publish reads `<project root>/cited_papers/grounding.json` ([format](docs/grounding-format.md); root: writing root, else the LaTeX root's git top level, else the LaTeX root), relocates each anchor, marks records whose claim changed as stale, and bundles them (`grounding.json`).
  - live: `GET /api/p/P/grounding` places the file as it is on disk now in the current bundle's sources (reread when its mtime or size changes; a half-written file keeps the last records), and the page polls `GET /api/p/P/live` (`{bundle, grounding}` stamps) every 4 s, so a grounding run shows within seconds, no republish.
  - an icon at the top right of each citation label in the PDF, like a superscript (SyncTeX line, then the key's hyperref link `cite.KEY` / `cite.N@KEY`, else the label in the text layer, else the line's end) and after each `\cite` in the editor: green shield grounded, yellow warning partial, red danger ungrounded/unavailable, greyed when stale.
  - hover or focus: verdict, claim, quote with page, explanation, date. *Grounding* in the toolbar hides them (`rd-grounding`).
- **Requests**: a goal-tree node (or revision) with `requests` shows them as a list under its Takeaway.
- **Editing.** CodeMirror with LaTeX highlighting and search (Ctrl+F); Ctrl+S
  (Cmd+S) in the editor saves (there is no Save button) by writing the file into
  the project's working tree, uncommitted, with no branch (see
  [Saves](#saves-go-into-the-working-tree)); the status line says what happened. The
  diff gutter shows the save against HEAD at once, the header says the PDF is older than the source, and forward/inverse
  search keep working on the edited file through a line map to the published
  version.
- **Angles.** A plan node or a goal-tree node holds proposed angles: a
  one-line statement plus an optional outline. The reviewer picks one (radio
  button), edits one, or adds their own; the choice is stored with author and
  time. Claude proposes angles from the command line. On a goal-tree node the
  current round comes first, ranked (`#1` serves the takeaway most directly),
  with its kind (explore, or variants of an angle with the request), then the
  reviewers' own angles, then the earlier rounds folded; a comment on the
  node ("like r1a but ...") asks the workflow for variants.
- **Theme.** Light or dark follows the system; the header button cycles
  *system*, *light* and *dark* and remembers the choice in the browser
  (`static/js/theme.js`, loaded in `<head>` so a dark choice does not flash
  light). The PDF page stays white in both; *Dim* in the PDF bar (off by
  default) softens it. All colours are custom properties at the top of
  `static/app.css`; the dark values meet WCAG AA for body and muted text.
  ![Dark theme](docs/screenshots/paper-chromium-8-dark.png)

### Goal trees

`publish` (also `--plan-only`) reads every `writing/*/tree.json` under the
project's `writing_root` (default: the LaTeX root) into the bundle as
`goals.json` ([goals.py](reviewdesk/goals.py)), and finds each node's marker
line in the bundle's sources. So the page shows the trees as of the last
publish; the workflows run `publish PROJECT --plan-only` after saving a tree,
and nodes that have angles on the desk but are not in the published tree yet
are listed under their document. Markers written after the last full build
are found only after the next full `publish`. The desk only reads the
project; choices and comments stay in its own data directory.

A writing workflow (`~/.claude/skills/orchestrator/workflows`) uses three
commands, with the unit `goal:<doc>:<node>`:

```sh
review-desk angles add PROJECT goal:DOC:NODE "label: summary" --outline TEXT --round N --rank K --ref A3
review-desk publish PROJECT --plan-only
review-desk angles status PROJECT goal:DOC:NODE... --json
```

`angles status` prints `{"units": [{unit, chosen, proposal, statement,
outline, proposed_by, chosen_by, time, edited, ref, round, comments}]}`; the
comments are the open threads on the node, with the messages of everyone but
Claude.

## The command line

One entry point, `./review-desk` (or `python3 -m reviewdesk`). `--config FILE`
and `--data DIR` pick the config and the data directory; on the server
`--data` alone is enough for everything except `publish`.

| command | what it does |
| --- | --- |
| `publish PROJECT` | build with SyncTeX in a copy, write a bundle, serve it |
| `publish PROJECT --no-build` | use the config's `pdf` and `synctex` instead |
| `publish PROJECT --plan-only` | reread only the plan tree and the hitl file (seconds) |
| `publish PROJECT --to HOST:DATA_DIR` | build here, rsync the bundle there, activate it over ssh |
| `activate PROJECT BUNDLE` | serve a bundle already in the data directory |
| `serve [--port N]` | run the web app on 127.0.0.1 |
| `projects` | the projects being served |
| `user add NAME`, `user list`, `user remove NAME` | reviewer names |
| `comments list PROJECT [--open] [--json]`, `comments show PROJECT THREAD` | read threads |
| `comments pull --from HOST:DATA_DIR [--into DIR]` | mirror another machine's comments and angles (rsync over ssh) |
| `queue list [PROJECT] [--done] [--json]` | the pending `@claude` requests and hitl verdicts (`[approve]`, `[revise]`); claimed ones are marked `[working: note]` |
| `queue show PROJECT THREAD [--json]` | one request with its context: thread, source excerpt, plan nodes or hitl item (verdict and feedback, kind, places with lines, page and anchor, base, options) |
| `queue claim PROJECT THREAD ["note"]` | mark the thread's pending request as being worked on (state `working`, time, a short note); the desk shows "Claude is working…" until the answer |
| `queue answer PROJECT THREAD "text"` (or `-f FILE`, or stdin) | post the answer as author "Claude" |
| `angles add PROJECT UNIT "statement" [--outline TEXT] [--author NAME] [--round N --rank K --ref ID]` | propose an angle (author Claude by default); UNIT is a plan node id or `goal:DOC:NODE` |
| `angles list PROJECT [UNIT]`, `angles choices PROJECT [--json]` | proposals; what was chosen, by whom, when |
| `angles status PROJECT UNIT... [--json]` | per unit: the choice and the open comments (what a writing workflow reads) |

A Claude session answers the queue like this:

```sh
./review-desk queue list --json                     # what is waiting
./review-desk queue show paper c-20261127T... --json  # the context to answer from
./review-desk queue claim paper c-20261127T... "running citation grounding"   # the desk shows it
./review-desk queue answer paper c-20261127T... -f answer.txt
```

The app never calls a model API.

## Architecture

Two halves, joined by a directory of plain files.

```
  publish (where TeX is)                         serve (the host)
  ─────────────────────                          ────────────────
  copy project → var/build/P/src                 Python stdlib http.server on 127.0.0.1
  latexmk / texbuild.py with -synctex=1          ├─ static page: index.html, js/, vendored
  parse .synctex.gz → span index                 │   CodeMirror 5 + PDF.js (no CDN)
  parse plan dir, hitl file                      ├─ serves the current bundle: PDF in
  copy text sources                              │   ranges, gzip index, JSON, sources
  ─────────► <data>/bundles/P/<id>/ ───────────► ├─ stores reviewer writes as JSON files
             <data>/review/P/repo  (snapshots)   └─ saves edits into the project's working tree
```

- **No compile on the server.** The server only reads bundles. A bundle comes
  from `publish` on the same machine (the home machine has TeX), or from
  another machine with `publish --to`.
- **SyncTeX lookup runs in the browser.** The index is one gzip JSON file
  (about 260 kB for a 315-page book) that the page fetches once; both
  directions of the lookup are then local and instant, and the server holds
  nothing in memory. The same lookup exists in Python (`synctex.Index`) for
  the tests and the CLI, and a test checks that the two give identical
  answers.
- **PDF.js** fetches the PDF in 256 kB ranges. The pane is PDF.js's own
  viewer (`PDFViewer` from `pdf_viewer.js`, with its link service): it renders
  only the pages near the viewport (a cache of ten), with their text layer
  (select, copy) and annotation layer (links), so a 75 MB, 315-page PDF opens
  quickly and stays light in the browser. `pdfview.js` adds only the SyncTeX
  highlight, inverse search, comment pins and spots.
- **Why Python standard library only:** the target host has Python 3.10 and
  Node 12, no root and no package installs. `http.server` with threads,
  `gzip`, `json` and the `git` binary cover everything; a
  framework would add a dependency to vendor and update for no gain at three
  to five users. CodeMirror 5 and the PDF.js 3.11 build are plain
  script files, so the front end needs no Node and no build step either.
  Node is used only by the optional browser test on the development machine.
- **Vendored libraries** are pinned and recorded with source URL and sha512
  in [reviewdesk/static/vendor/VENDORED.md](reviewdesk/static/vendor/VENDORED.md).

### How the SyncTeX index is made

The parser ([synctex.py](reviewdesk/synctex.py)) reads the `.synctex.gz`
records page by page. Inside each horizontal box, consecutive leaf records
(glyph runs, glue, kerns, math, rules) with the same file and line form one
span: that source line made that rectangle on that page. Records that TeX
tags "late" — with the line where the paragraph ended (indent and left
skip at the start of every output line) or where the page was shipped out
(LuaTeX tags inline math and citations so) — are folded into their
neighbours. Forward search takes all spans of a line (or of the next line
that has output, within 40 lines); inverse search takes the smallest span
under the point, else the nearest one.

Accuracy on a 315-page book (lualatex), measured against `pdftotext` word positions for
369 words that occur once in chapters 1–3: inverse search returns the exact
source line for 92.7% and a line at most one off for 99.7%; forward search
lands on the word's output line for 99.2%.

## Data formats

Everything lives under the data directory (here `var/data`, ignored by git):

```
<data>/
  users.json                         accounts (mode 600)
  sessions.json                      sha256(cookie) → user, expiry (mode 600)
  bundles/<project>/current          id of the bundle being served
  bundles/<project>/<id>/            a bundle (three newest kept)
    manifest.json                    pages, sha256, source commit, file list, build time and memory
    document.pdf
    synctex.json.gz                  {"unit":10,"files":[...],"pages":[[f,line,x1,x2,y1,y2,...],...]}
    plan.json                        {"roots":[...],"nodes":{id:{title,status,note,parent,children,source,body}}}
    hitl.json                        {"sections":[...],"items":[{id,kind,text,notes,where,base,options,recommended,pages,refs}]}
    goals.json                       {"docs":[{doc,context,roots,nodes:{id:{unit,role,position,takeaway,status,rounds,source,...}}}]}
    source/...                       the text sources that were built
  review/<project>/
    comments/<thread>.json           one thread per file
    angles/plan__<node>.json         proposals, choice, history (goal__<doc>__<node>.json for goal-tree nodes)
    queue/claude/pending/*.json      @claude requests (`state: working`, `claimed`, `note` once claimed); moved to done/ when Claude answers
    repo/                            bare snapshot repository (ref refs/desk/published, no branches)
    repo-state.json
```

SyncTeX coordinates are tenths of a PDF point from the page's top-left
corner. A thread:

```json
{"id": "c-20261127T141518-9f2c1a", "project": "paper", "status": "open",
 "author": "Ann", "created": "2026-11-27T14:15:18Z",
 "anchor": {"type": "source", "file": "chapters/background/optimization.tex",
            "line": 30, "end_line": 30, "quote": "for $x$ inside a linear region, ...",
            "before": "...48 characters...", "after": "...48 characters..."},
 "messages": [{"id": "m-...", "author": "Ann", "time": "...", "text": "@claude is this needed?"}]}
```

Other anchors: `{"type":"pdf","page":47,"x":120.5,"y":310.0,"bundle":"..."}`,
`{"type":"plan","node":"02-kappa-c2-background-attribution"}`,
`{"type":"hitl","item":"3.1","text":"..."}`. A message may carry
`"verdict": "approve" | "revise" | "withdraw"` (a hitl item's verdict). A source anchor also stores the version of
the file it was made against (`base`, its git blob id; the text is kept under
`blobs/<base>`) and the quote's character range in it (`start`, `end`). On
every read ([anchor.py](reviewdesk/anchor.py)) the base text is diffed against
the current text and the range mapped through the edits, never searched for.
Only a range wholly in unchanged text keeps its comment: on the line it was
made on (`exact`) or with lines added or removed above (`moved`; that line is
kept as `orig_line`), and the anchor is rebased on the current text so the next
diff starts there. A comment whose text was edited or deleted goes with it, as
in Overleaf: the thread keeps its file with status `removed`, `removed_at` and
`removed_reason`, its @claude requests leave the queue, and it is shown nowhere.
An anchor from before bases is kept only where `before + quote + after` occurs
exactly once, else it is removed the same way. A new source comment is refused (409) unless the editor's copy
of the file is the saved file (the page sends its `sha` and unsaved state).

One file per thread and per angle unit means two machines never edit the
same file for different reasons, so `rsync` or git can carry the directory
without merges. The server and the CLI take a file lock around each
read-modify-write.

Plan files are the markdown files with front matter that the `plans` tool
reads; the hierarchy comes from `parent:` and falls back to the id prefix.

### Plan-node places

`publish` (and `--plan-only`) gives every plan node a place in the bundle's
sources, `source = {file, line, how, ...}` in `plan.json`
([plantree.py](reviewdesk/plantree.py), [headings.py](reviewdesk/headings.py)).
`how` says how it was found:

| how | place | approximate |
| --- | --- | --- |
| `label` | the line of the `\label` named on the node's `**Source:**` line | no |
| `heading` | the `\chapter` … `\paragraph` heading (starred too) whose title is the node's title without its number: "1.1 Motivation" finds `\section{Motivation}`; the part before ` -- ` (or `: `) is tried too, on both sides; case, spacing, punctuation and LaTeX markup are ignored. `match` is `exact`, `partial` or `fuzzy` (shared content words, only inside the nearest scope) | no |
| `file` | line 1 of the Source file, when neither label nor heading is found there | yes |
| `inherited` | the place of the nearest ancestor that has one; `from` names it | yes |

A heading is looked for first in the node's own Source file (when its label
is gone), then inside the section of each placed ancestor, nearest first (a
chapter-level ancestor covers the files its file `\input`s); the whole
document is searched only when no ancestor has a place. Ties go to
document order; `candidates` counts the tied headings. A node with none of
these keeps no place.
A hitl file ending in `.json` follows [docs/hitl-format.md](docs/hitl-format.md):
`publish` fails with a message naming the item when a required field is
missing or an id is repeated, and locates each `where` anchor in the sources
(verbatim, must be unique; otherwise it warns and keeps the
stated `lines`). Any other hitl file is text: the parser expects sections separated by blank lines, items under them
(numbered, or with no numbers: a plain heading line and `- ` items, whose ids
are then a hash of the item text, so reordering changes no id), indented notes, `p43` / `pp42-44` page references and
`path.tex:10-11, 20` file references.

## Accounts and authentication

- There are no passwords. The app is reachable only through an SSH tunnel to
  127.0.0.1, so SSH login is the gate; on the page a reviewer just picks a
  name, and the first login with a new name records it in `users.json`
  (mode 600). `review-desk user list|add|remove NAME` manages names on the
  host; removing one ends its sessions.
- Logging in sets an `HttpOnly; SameSite=Strict` cookie holding a random
  token; only its sha256 is stored. Sessions last 30 days. `--secure-cookies`
  adds `Secure` for use behind HTTPS.
- Every write takes its author from the session. The server never reads an
  author name from a request; the tests send forged `author` fields and check
  they are ignored.
- "Claude" is a reserved name: it cannot log in, and only
  the CLI writes as Claude.
- The server binds to 127.0.0.1, answers only to a loopback `Host:` header
  (so a DNS-rebinding page cannot reach it), refuses cross-site POSTs (Origin
  and Sec-Fetch-Site), requires `Content-Type: application/json` on writes,
  and sends a strict Content-Security-Policy (no inline script, no external
  origin).
- The layer is one class, [`Auth`](reviewdesk/auth.py), with `identify`,
  `login`, `logout` and `cookie_header`.

## Edits and git

### Saves go into the working tree

Ctrl+S (Cmd+S) in the editor sends `POST /api/p/P/file {path, text, base_sha}`;
the server writes the file into the project's own working tree (the git
repository holding `latex_root` in the config, [source.py](reviewdesk/source.py)):
no commit, no index change, no branch. Commit later with **Commit** below or
with your own git. Rules:

- Only files among the bundle's source files, and only paths that stay inside
  the repository (symbolic links included).
- The editor's text is the working-tree file as it is on disk now (`GET
  /api/p/P/file`), with a line map to the published file so SyncTeX and the
  PDF marks still land. The save names the blob id the editor loaded; if the
  file changed on disk since (VS Code, Claude), it is refused with 409 and
  nothing is written.
- The write is atomic: a temporary file in the same directory, renamed over
  the file, mode kept.
- Without a config naming the project (or when it is not in git) the desk
  cannot save (400).

The header says the PDF is older than the source when a working-tree file
differs from what the PDF was built from (`changed` in `GET /api/p/P/status`).
**Compile** (header button, shown when the project has a `build`) runs
`review-desk publish PROJECT` as a background child process of the server
([compile.py](reviewdesk/compile.py)): it builds the working tree, saves
included, in the build directory and activates the new bundle, so the notice
clears. The page shows who started the build, the elapsed time, then success
or the LaTeX errors and the log tail, and reloads the PDF, plan and goal trees
in place (same file, cursor and PDF position). One build at a time: a second
click shows the running build, and a lock file (`<data>/builds/.build.lock`)
makes a CLI publish wait for it as well. A bundle published from elsewhere (a CLI
`publish`, another reviewer's Compile) is picked up by the same 4 s poll and
swapped in place the same way; with unsaved edits the header asks to save and reload. Logs and the last status are kept in
`<data>/builds/<project>/`.

### The snapshot repository

`<data>/review/<project>/repo` is a bare repository the desk keeps for diffs
against a hitl item's `base` when the project is not in git (or the revision
is not in its repository). It has one ref, `refs/desk/published` (not a
branch): the commit the PDF was built from, which is the project's own commit
(fetched, read only) or one commit on top of it holding the uncommitted
changes that were built; for a project outside git, a chain of snapshots.

A repository from before saves went to the working tree may still have the
branches `review` and `published`. They are left exactly as they were; a
publish counts the saves on `review` that are not in `published`
(`legacy_review` in `repo-state.json`) and prints a note, so none is lost.
See them with `git -C <data>/review/<project>/repo log published..review`.

### Commit into the source repository

**Commit** in a change view commits that hunk, **Commit file** all hunks of the
file, in the project's own git repository (found from `latex_root` in the config,
never from the request), on its current branch, with the message typed in the
field (prefilled `Review desk: FILE:LINES`; Enter commits, Esc cancels).
`POST /api/p/P/commit {path, message, hunk | all}` ([source.py](reviewdesk/source.py)):
the new lines are taken from the working-tree file after checking it still has
them at that place (otherwise 409); the index entry becomes HEAD plus those
hunks and `git commit` records only that. Refused when the index already has
staged changes, on a detached HEAD or during a merge or rebase. The working tree
is never written. The page says *Committed HASH* and the mark goes, since HEAD
moved. Commit works on the project's working tree (what VS Code, Claude and the
desk's saves edit), so a saved edit can be committed right away.

## Deploying to the home machine (not done)

Nothing below has been run. It assumes the home machine as checked:
Ubuntu 22.04, Python 3.10.12, git, TeX Live with lualatex and synctex but no
latexmk, no root.

1. Copy the code: `git clone` this repository to `~/review-desk` (or rsync it).
   No packages, no venv.
2. Put the projects there: a clone of your project's repository and the plan
   directory (the `plans` tool is already installed there). Write a
   `review-desk.local.json` with their paths, `"engine": "lualatex"`,
   `"commands": "auto"` (latexmk is absent, so `texbuild.py` runs the
   tools), and an `env` with `OSFONTDIR` pointing at a directory holding the
   fonts your document class uses. Check that the system TeX has biber,
   makeglossaries and the fonts with one `publish`; a missing package shows
   in `var/build/<project>/build.log`.
3. `review-desk publish <project>`, then `review-desk user add` for each reviewer.
4. Run the server as a user service, so it survives logout without root:

   ```ini
   # ~/.config/systemd/user/review-desk.service
   [Service]
   ExecStart=/usr/bin/python3 %h/review-desk/review-desk --config %h/review-desk/review-desk.local.json serve --port 8765 --quiet
   Restart=on-failure
   [Install]
   WantedBy=default.target
   ```

   `systemctl --user enable --now review-desk` (lingering, so it runs without
   a login, needs `loginctl enable-linger`, which may need an administrator;
   otherwise start it in `tmux`).
5. Reviewers connect with a tunnel; nothing listens on a public interface:

   ```sh
   ssh -N -L 8765:127.0.0.1:8765 reviewer@home-machine
   # then open http://127.0.0.1:8765/
   ```

   Every tunnel arrives from 127.0.0.1, so the app tells reviewers apart only
   by their login, not by connection. A reviewer with an SSH login on the
   host can read the data directory directly unless it is made private
   (`chmod 700` on the data directory, and run the server as its own user).
6. A Claude session on the host answers `@claude` with `review-desk queue
   ...` and proposes angles with `review-desk angles add`. Another machine
   reads comments with `review-desk comments pull --from home:/path/to/data`
   and takes saved edits from the host's project repository with plain git
   once they are committed.
7. A machine without TeX on the host can still publish from elsewhere:
   `review-desk publish <project> --to home:/path/to/data --remote-command '~/review-desk/review-desk'`.

## Measurements

On the development machine (8 cores; TinyTeX), for a 315-page book built with lualatex,
biblatex with biber, glossaries and an index:

| what | value |
| --- | --- |
| TinyTeX installed size | 404 MB |
| full cold build of the book, latexmk (4 lualatex runs, biber ×2, makeglossaries, makeindex) | 87.5 s wall, 485 MB peak RSS |
| full cold build with `texbuild.py` instead of latexmk (3 lualatex runs) | 65 s wall, 510 MB peak RSS; same PDF text and the same warnings |
| rebuild with latexmk `-g` on a warm build directory | 24–28 s, about 500 MB peak RSS |
| SyncTeX file → index | 2.0 MB gz → 41 209 spans, 260 kB gz JSON, under 1 s, 35 MB peak |
| server memory, idle with both projects | 22.5 MB RSS |
| server memory, after serving the whole 75 MB PDF and 20 parallel range requests | 26 MB RSS, 39 MB peak |
| data directory per project | the bundle (PDF 75 MB + 2 MB) ×3 kept, plus the git clone (243 MB for the book: its full history) |

## Tests

```sh
python3 -m unittest discover -s tests -t .      # about 40 s
tests/e2e/run.sh paper chromium [BROWSER]       # real browser, see below
tests/e2e/run.sh <project> firefox              # your own project, see below
```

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
range requests, host and origin checks), the goal trees (listing at publish
and `--plan-only`, marker places, both angle-round shapes, the angle round
trip through `angles add` and `angles status` as the workflow engine runs
them, goal anchors over HTTP), and a real `pdflatex` build of the
example through `texbuild.py` when TeX is present.

`tests/e2e/run.sh` publishes into a throwaway data directory, creates an
account, starts a server on a free port and drives the page with Playwright
(`playwright-core`, installed under `var/tools`, using the browsers already in
`~/.cache/ms-playwright`): login, plan node → source and PDF, hitl item →
file, line and page, click → PDF highlight, double-click and Ctrl+click →
source line, a drag over PDF text selects it (one line, across lines, zoomed
in with Dim on) and Ctrl+C copies it while a single click does not jump, comments on a source range (with `@claude`, its queued and working chips, claimed and answered by the CLI),
a PDF spot, a plan node and a hitl item, angles, the goal tree (rows, node →
source below its marker and PDF, ranked current round, choice, edit, own
angle and comment read back by `angles status`), an edit saved with Ctrl+S into the
clone's working tree (no Save button, no commit, no branch) and a save over a change
made on disk refused with 409, the
stale-PDF notice, comments and forward search following the edit, the dark
theme (toggle, contrast, survives a reload, follows the system), the
highlight fading and flashing again, `\ref` and `\cite` links jumping to
page 2 (pointer and outline on hover), an unwritten goal node opening its
place with a notice, Compile (running status with the user, new PDF in
place, stale notice cleared, log, forward search on the compiled edit), the
layout (toggles hide and show each pane and the others take its space, the
file explorer opens files and marks the open one, keyboard toggles with a
focus ring, close buttons, a divider drag and arrow keys,
the layout surviving a reload, a reload returning to the PDF page and the open file and line, a plan node reopening a hidden PDF pane, a PDF
double-click reopening a hidden editor, stacked panes at 600 px, the toolbar
in the dark theme, and the page with `localStorage` blocked, which starts at the top of the PDF), plan nodes with
no Source line (one placed by its heading, one by its parent, with the
notice), the PDF keeping its place while its pane is hidden, pins following a
zoom, a reply being typed surviving another post, an orphaned comment losing
its highlight, comment highlights (light blue, hover popover, click opens the thread; resolved: the grey comment glyph), grounding icons above-right of the hyperref label and following a rewritten grounding.json live, logging in again after the session ended keeping unsaved
edits, a JSON hitl item selecting exactly its resolved lines with the whole range highlighted in the PDF and its detail panel, Approve and Revise (Esc cancels, feedback sent) landing in the queue and `queue show`, settled items leaving the list and coming back with show settled, a withdrawn verdict, the diff gutter in the editor and the PDF change bars with their old text, Commit from the editor's change view (prefilled message, Esc cancels, the commit lands in a throwaway clone of the example made by `run.sh` and the mark goes), the changed word of a modified line marked with the word class, and no console errors: 131 checks. Screenshots of the example go to
`docs/screenshots/`; screenshots of your own project go to
`docs/screenshots/private/`, which git ignores. `run.sh paper` builds the
example with the TeX on `PATH`. `run.sh <project>` takes the project from
`review-desk.local.json`, reuses its last build (`var/build/<project>`, from
an earlier `publish`) and reads the places it checks (the `PLAN` object in
`run.sh`, with that project's node names, files, lines and pages) from
`tests/e2e/local/<project>.json`, which git ignores.

## Known gaps

- Angles exist for plan nodes (`plan:<id>`) and goal-tree nodes
  (`goal:<doc>:<node>`). Choosing an angle does not trigger any writing by
  itself; the workflow reads `angles status` when it is run again.
- The goal trees are as of the last publish: run `publish --plan-only` to
  reread them (the workflows do so after posting angles).
- Comments on a PDF spot keep their page coordinates; after a republish they
  are marked as placed on an earlier PDF but are not moved.
- The page refreshes comments every 20 s and on focus; there is no push.
- Two reviewers editing the same file: the second save is refused with a
  message, and the editor does not merge.
- Python 3.10 compatibility was checked by parsing every file with the 3.10
  grammar and by scanning for 3.11+ APIs, not by running under 3.10; no 3.10
  interpreter is installed here.
