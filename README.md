# Review desk

A self-hosted web app for reviewing a LaTeX project, in the spirit of
Overleaf: the source and the PDF side by side, linked by SyncTeX, with
comments on both, Claude answering `@claude` requests, a plan tree with status
marks, change bars against git, compile from the page and citation grounding
icons. It runs on 127.0.0.1, uses only the Python standard library and keeps
its own data in `var/`.

![The example paper: plan tree, source and PDF with status marks and grounding icons](docs/screenshots/paper-chromium-13-grounding.png)

## Requirements

- Python 3.10 or newer (nothing to install with pip).
- git.
- A TeX distribution. `latexmk` is used when present; without it the desk runs
  its own small build loop (engine, biber or bibtex, makeglossaries,
  makeindex, repeated until the `.aux` settles).
- LuaLaTeX, only for warm builds and the two fast compile levels.
- The Claude Code CLI (`claude`), only for `@claude` requests.
- Node 18+ and `playwright-core`, only for the browser tests.
- Node and `npm install` in the repository (esbuild, pinned in `package.json`),
  optional: the server then sends the page as one bundled script and one
  stylesheet, cached by the browser; without it, the files one by one.
- The Claude skills (orchestrator, relay, academic-writing,
  academic-critique, citation-grounding, rigorous-math), only for the writing
  loop and citation grounding. They are part of plaude
  (<https://github.com/Amir-Mehrpanah/plaude>), included here as the git
  submodule `plaude/` (skills in `plaude/skills/`): clone with
  `git clone --recurse-submodules`, or run `git submodule update --init` in a
  clone. plaude's `install.sh` links each skill into `~/.claude/skills`, where
  the desk's agents and `review-desk.json` look for them; it expects its
  checkout at `~/.claude/tools` (or `$PLAUDE_TOOLS`).

## Quick start

```sh
./review-desk publish paper        # build the example with SyncTeX and bundle it
./review-desk serve                # port 8765; then open http://127.0.0.1:8765/
```

Log in with any name. The example (`examples/paper`) is a two-page paper with
plan nodes in several statuses (`examples/paper-plans/`), items to decide
(`examples/paper-hitl.json`), goal data on one node and grounding records. One
record is a real check: it quotes Zhou et al. (2022), which ships with the
example in `examples/paper/cited_papers/` (Yilun Zhou, Serena Booth, Marco
Tulio Ribeiro and Julie Shah, "Do Feature Attribution Methods Correctly
Attribute Features?", AAAI 2022, arXiv:2104.14403v2,
<https://arxiv.org/abs/2104.14403>, CC BY 4.0
<https://creativecommons.org/licenses/by/4.0/>, unmodified). The other
records are test fixtures.

`./review-desk --help` lists every command; `./review-desk COMMAND --help`
gives its options.

## Adding your own project

### Config

Create `review-desk.local.json` beside `review-desk.json`. Git ignores it, and
when it exists it is read instead of `review-desk.json` (copy the `paper`
entry if you still want the example). `--config FILE` or
`$REVIEW_DESK_CONFIG` picks another file. Relative paths are relative to the
config file.

```json
{
  "data_dir": "var/data",
  "projects": {
    "mypaper": {
      "title": "My paper",
      "latex_root": "/path/to/mypaper",
      "main": "main.tex",
      "build": {"engine": "lualatex", "commands": "auto"},
      "agent": {}
    }
  }
}
```

Only `latex_root` and `main` are required. `latex_root` should be in a git
repository for change bars and Commit. Optional keys
([config.py](reviewdesk/config.py) and [agent.py](reviewdesk/agent.py) have
the full comments):

| Key | Meaning |
| --- | --- |
| `title` | Name shown in the page. |
| `pdf`, `synctex` | A prebuilt PDF and its SyncTeX file, used instead of a build (`publish --no-build`). |
| `plan_dir` | Directory of plan files (markdown with `---` front matter: `plan`, `parent`, `status`, `title`, ...). |
| `hitl` | Items to decide, review or approve ([format](docs/hitl-format.md)). |
| `writing_root` | Where `cited_papers/grounding.json` is looked for first (then `latex_root`), and the writing loop's root. |
| `build.engine` | `pdflatex` (default), `xelatex` or `lualatex`; also set from the settings panel. |
| `build.commands` | `"auto"` (latexmk if installed, else the built-in loop) or a list of commands. |
| `build.work_dir` | Build copy; default `var/build/<project>`. |
| `build.path`, `build.env` | Directories prepended to `PATH`; extra environment (e.g. `OSFONTDIR`). |
| `build.marks` | `false` builds without the desk's position marks. |
| `agent` | Present (even `{}`): Claude answers `@claude` requests. Keys: `cwd` (default `latex_root`; its CLAUDE.md, settings and skills apply), `command` (default `["claude"]`), `args` (replaces the default permissions), `max_sessions` (4), `idle_minutes` (20), `timeout_minutes` (480), `models` (mention to `--model` value; `@opus` and `@fable` are built in). |
| `plan_sync` | Present (even `{}`): plan sync runs after saves, commits and publish. Keys: `levels` (headings that get nodes; default chapter to subsubsection), `exclude` (file globs left alone), `new_status` (`draft`), `removed_status` (`stale`), `keep_status` (`["backlog"]`: never archived), `archive` (`.archive`), `auto` (`false`: only `plan sync` runs it). Statuses are the plans tool's. |
| `writing` | For **Write paragraph**: `scripts` (folder holding `write-paragraph.js`), `genre`, optional `bib` (list of .bib files). |

### Publish and serve

```sh
./review-desk publish mypaper      # build, bundle, make it the served version
./review-desk serve [--port N]     # restart it after adding a project to the config
```

Afterwards the page's **Compile** button runs `publish` for you. Builds run in
a copy under `var/build/`; the desk writes into your repository only when you
save (Ctrl+S, into the working tree, uncommitted), press **Commit** or
**Discard**, or when a Claude session edits a file. `publish --to
HOST:DATA_DIR` builds here and sends the bundle to a desk on another machine
(rsync over ssh); `comments pull --from HOST:DATA_DIR` copies its comments
back.

`serve` options: `--no-agent` (no Claude sessions), `--quiet` (no request
log), `--secure-cookies` (behind HTTPS).

The page arrives with its panes in place, rendered by the server
([render.py](reviewdesk/render.py), [panes.py](reviewdesk/panes.py)): the
plan tree (folded as you left it: a cookie), the items to decide, the comments
list (one line per thread) and the thread, plan node or item named in the URL.
A click loads a thread's, node's or item's panel; every button and form posts
with [htmx](reviewdesk/static/vendor/htmx) and the answer swaps in what
changed. The lists poll with their ETags (a 304 when nothing changed). The
page's own code keeps the editor, the PDF, their marks and pins.

### Users and access

The server listens on 127.0.0.1 only and refuses non-loopback `Host`
headers, so SSH is the gate. Inside it a reviewer types a name at the login
screen; a new name creates the reviewer. `review-desk user add|list|remove
NAME` manages names from the shell. The name "Claude" is reserved.

From another machine, open a tunnel and browse to `http://127.0.0.1:8765/`:

```sh
ssh -N -L 8765:127.0.0.1:8765 user@server
```

### Running it as a service

Any service manager works; for example a systemd user unit
`~/.config/systemd/user/review-desk.service`:

```ini
[Unit]
Description=Review desk

[Service]
WorkingDirectory=/path/to/review-desk
ExecStart=/path/to/review-desk/review-desk serve --quiet
Restart=on-failure

[Install]
WantedBy=default.target
```

Then `systemctl --user enable --now review-desk` (and `loginctl
enable-linger $USER` to keep it running after logout). The Claude CLI must be
on the service's `PATH` (`~/.local/bin` is added).

## Features

![Source comment with an @claude request and its answer](docs/screenshots/paper-chromium-4-source-comment-claude.png)

### Reading

- **SyncTeX in both directions**: click a source line to highlight it in the
  PDF; double-click (or Ctrl+click) the PDF to open the source line. `\ref` and
  `\cite` links jump in the PDF.
- **Layout**: plan tree, file explorer, editor and PDF panes; hide, show and
  resize each; the layout, page and open file survive a reload.
- **Editor**: Ctrl+S saves into the working tree; Ctrl+F searches; Ctrl+/
  toggles a `%` comment and Alt+Up/Down move lines. A change
  on disk (an agent, another editor) is merged into unsaved edits at once, by
  paragraph: edits in different paragraphs always merge. A paragraph changed on
  both sides keeps your text in the editor, unsaved and marked amber, and the
  next Ctrl+S saves it over the disk's.
- **Live reload**: files, plan files and grounding records changed on disk
  show within seconds.
- **Items to decide** (`hitl`): each opens its lines and page; Approve and
  Revise verdicts go to the `@claude` queue.

### Comments and Claude

- **Comments** on a source selection, on words selected (or Alt+clicked) in the
  PDF, on a plan node or an item. They follow the text through edits. Each row
  of the comments list (the anchor, the first message's start, author, time,
  replies) has Resolve/Reopen and Delete; a click opens the whole thread.
- **Drafts**: text typed in a new comment is kept on the server as your
  draft (outline icon, Draft row) until you post or delete it. An unsent
  reply stays in its thread's box (in this browser) until sent or resolved; a
  resolved thread has no reply box until reopened.
- **Ask Claude**: the sparkles button on a selection (Ctrl+Alt+A) opens a chat
  with Claude; `@claude` in any comment queues a request. `@opus` and `@fable`
  pick that model; the settings set your default model.
- **Sessions**: each request gets its own Claude Code session (up to
  `agent.max_sessions`); requests on the same or touching lines run one after
  another. The request's chip has **Details** (the session's recent steps) and
  **Stop**. A session idle for `idle_minutes` or running past
  `timeout_minutes` is stopped. Without an `agent` entry, requests wait in the
  queue (`review-desk queue list|claim|answer`).
- Claude can commit only the changes on its comment's paragraphs
  (`review-desk queue commit`).

### Changes and commits

![Change bars and the change view](docs/screenshots/paper-chromium-11-diff.png)

- **Change bars** against git HEAD in the editor gutter and the PDF margin; a
  click shows the old text. Each change is one paragraph.
- **Commit** and **Discard** per change or per file from the change view,
  with a prefilled message.
- **Diff underline** (off by default): added words underlined in green,
  removed words struck through in red, in the editor and the PDF.

### Compile

- **Compile** builds and publishes; the build status shows the time, errors and
  log, and an unchanged tree reuses the last PDF. A failed build keeps the old
  PDF.
- **Levels** (settings, LuaLaTeX only): **Edited part only** builds up to the
  end of the top-level `\input`/`\include` part holding the changed files;
  **Edited part alone (preview)** builds that part alone with the full build's
  numbers and pages. Each falls back to a fuller build, with the reason, when
  it cannot be exact. On the shell: `publish --level part|alone`.
- **LaTeX engine** (settings): pdfLaTeX, XeLaTeX or LuaLaTeX for the project,
  shared by all viewers; written back into the config's `build.engine`. With
  LuaLaTeX the desk keeps warm engines with the preamble loaded
  (`review-desk warm`), so passes start fast.

### Plan and goals

- **Plan tree** from `plan_dir`, with each node's status (live, trial, done,
  stale, draft, backlog, redo) beside its heading in the editor and the PDF.
  Changing a status (right-click a mark, or click the status icon in the tree
  or the node's panel) runs the bundled `plans` tool
  (`reviewdesk/vendor/plans.py`; `$REVIEW_DESK_PLANS` names another one).
- **Paragraph markers**: a line `% plan: <id>` directly above a paragraph
  places that node there. The plan pane offers **Add node**, **Create node**
  and **Remove node** for unmarked paragraphs, new markers and lost markers;
  `review-desk plan add-node|create-node|goal|status` does the same from the
  shell.
- **Plan sync** (needs `plan_sync`): after each save, discard and commit in
  the desk, `queue commit` and `publish`, a background run brings the plan
  tree in line with every file the main file reaches: a node for each new
  heading (`<parent>-s<N>`, by its `\label`) and each unmarked paragraph
  (with its marker), paragraph nodes moved under their section's node, and
  the node of a deleted or merged-away paragraph or heading archived with the
  `removed_status` into `<plan_dir>/.archive/` (nothing is deleted). Every
  run ends with the plans tool's roll-up over the whole tree (all children
  done: the parent is done; a trial child: trial; ...). The icon
  beside the build's info icon turns while a sync runs and is a green tick
  when in sync; its hover lists what the last run changed.
  `review-desk plan sync PROJECT [--dry-run]` runs it from the shell (writing
  loops call it at the end of a run); `--dry-run` prints the changes only.
- **Goal data** (`<id>.goal.json` beside the plan file,
  [format](docs/goal-format.md)): goal, takeaway, sentence goals and angles
  in the node's panel. The **Goal** tab sets the goal, asks Claude for angles
  or takes your own, records the choice, and **Write paragraph** runs the
  configured writing loop (needs `writing`).

### Citations

- **Grounding icons** on each `\cite` (green shield, yellow warning, red
  danger) from `cited_papers/grounding.json`
  ([format](docs/grounding-format.md)). Hovering shows the claim and the quote
  with its page; **Redo check** and **Ground this citation** ask Claude.

### Settings (gear)

Theme (system, light, dark), Claude's default model, LaTeX engine, compile
level, and Show toggles for status marks, grounding, comments, diff bars and
diff underline; facts about the PDF on screen; log out. The PDF toolbar has
zoom, page and **Dim**.

<!-- tests -->
## Tests

```sh
python3 tests/run.py quick                     # unit tests without TeX, 2 processes, about 30 s
REVIEW_DESK_TEX=/path/to/texbin python3 tests/run.py full   # every unit test, 2 processes, about 3 min
tests/e2e/run.sh paper chromium [BROWSER]      # real browser, about 3.5 min
tests/e2e/run.sh paper chromium [BROWSER] --shards 2         # the same in 2 processes, about 2 min
tests/e2e/run.sh paper chromium [BROWSER] --only compile,commit   # some sections only
tests/e2e/run.sh --help                        # the e2e sections and what each checks
python3 tests/thesis_check.py --config review-desk.local.json --project <project> \
    --chapter <chapter.tex> --scratch /tmp/thesis-check   # marks change nothing
```

While working, run the modules you changed (`python3 -m unittest tests.test_<module>`)
and `run.py quick`; run `run.py full` and the e2e once before a commit, and again
only after a failure. `run.py` splits the modules across processes (`-j N`) by the
measured times in its `TIMES` table and prints each module's time.

Tests that run TeX use the bin directory in `$REVIEW_DESK_TEX` (`none`: no TeX),
else the directory of the `pdflatex` on `PATH`. A test that needs a tool that
bin lacks (`latexmk`, `lualatex`, or a recent LaTeX kernel) is skipped and says why.

`tests/thesis_check.py` checks that the desk's marks change nothing in a real
project's PDF: in a scratch directory it builds the project with and without
marks, as a full build and at the edited-part level, and compares every word box
of every page, the `.toc` and `.out` files and the PDF outline. It prints PASS
only when all four builds succeed and everything is identical.

`tests/e2e/run.sh` publishes into a throwaway data directory once, then runs each
section in a fresh desk (a copy of that publish, its own server and browser
context), driving the page with Playwright (`playwright-core` under `var/tools`,
browsers from `~/.cache/ms-playwright`; Node 18+): 270 checks. The page runs with
short poll and hover timings passed as URL parameters; the `defaults` section
checks the real ones. Screenshots of the example go to `docs/screenshots/`; of
your own project to `docs/screenshots/private/` (git ignores it). `run.sh
<project>` takes the project from `review-desk.local.json`, reuses its last build
and reads the places it checks from `tests/e2e/local/<project>.json` (git ignored).
Each run's throwaway directories live in a directory of its own under `var/e2e`
(about 0.5 GB with shards), removed when the run passes, so runs started at the
same time are independent.
<!-- /tests -->
