"""The desk's Claude: a headless Claude Code session per @claude request.

`serve` starts `Agent.run` in a thread when a project's config has an "agent"
entry:

    "agent": {
      "cwd": "/path/to/repo",           where the session runs (its CLAUDE.md,
                                        settings and skills apply); default: latex_root
      "command": ["claude"],            optional
      "args": [...],                    optional: replaces DEFAULT_ARGS (permissions)
      "timeout_minutes": 60             optional: per session
      "max_sessions": 4                 optional: sessions running at once (MAX_SESSIONS)
      "models": {"opus": "opus", ...}   optional: mention -> --model value
                                        (store.MODELS is built in)
    }

`Agent.run` looks at the project's pending queue (store.py) every few seconds,
and at once when a session ends. Every request that can start now gets its own
session in its own thread (`dispatch`), running `claude -p PROMPT` at the same
time as the others: the prompt is the request as `review-desk queue show`
prints it, with the rules for answering. The session claims the thread's
requests ("Claude session running": the desk shows "Claude is working" on that
thread only) and answers with `review-desk queue answer`, which moves the
requests it claimed to done; a request queued on the thread meanwhile stays
queued and gets the next session. When the session changed the commented
text, it names the new text (--quote, --place) and the comment is put on it.
A request records the model its mention asked for (store.py): @claude runs
without --model (Claude's default model), @opus with --model opus, and so on.
A later request on the same thread resumes that thread's session (--resume),
so Claude keeps what it did there, with that request's model.

Which requests start (`next_requests`), oldest first:
- never one whose thread has a session running (a thread is never run twice
  at once; its session id is resumed in turn), nor one claimed by someone
  else (`queue claim`);
- never more than max_sessions sessions at once (each is a claude process);
- two comments on the same file whose lines, as the file reads now, share or
  touch a line never run at once: the later stays queued until the earlier is
  answered. Both would rewrite the same text, and git's diff would make their
  changes one hunk, so no commit could hold only one of them. Comments on
  other lines of the same file run at once: each session edits only its
  place, with the Edit tool (an exact replacement in the file as it reads at
  that moment, refused when the file changed since the session read it).

Writes that sessions running at once share are serialised by file locks
(util.file_lock): the comment store (store.py, its .lock), sessions.json
(agent/.lock), and commits: a session asked to commit runs `review-desk queue
commit`, which commits only the hunks on its comment's lines (as the desk's
Commit does, source.Source.commit: only those hunks are staged) under the
lock the desk's Save and Commit hold (.commit.lock), so each commit holds only
its own request's change.

The session prints its events as they happen (--output-format stream-json):
each goes to its log at once, and the latest step it starts (`step`: a tool
call's description, "Reading FILE", or its latest text) is recorded on the
requests it claimed (store.step), so the desk shows under "Claude is working"
what the session is doing now and since when. Its last event is its result.

State in <data>/review/<project>/agent/: sessions.json (thread -> session id,
and the threads being run, so that requests interrupted by a restart run
again) and one log per session in logs/. A session that ends without answering
its claimed requests gets an answer that states the cause in plain words, from
its result event, exit code and error output (`failure`): finished without
`queue answer` (with its last words), an error subtype (out of turns, say), a
usage limit, tools refused permission, a timeout, a failed exit (with its last
error output), or no result at all; the log path follows, for reference. A
session that cannot start gets an answer that says why, so no request stays
"working".
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from . import anchor as anchor_mod
from . import repo, source, store, util

POLL = 5
MAX_SESSIONS = 4          # sessions at once, unless the config says max_sessions
DEFAULT_ARGS = ["--permission-mode", "acceptEdits",
                "--allowedTools", "Bash", "Read", "Edit", "Write", "Glob", "Grep", "Skill", "Agent",
                "WebFetch", "WebSearch", "TodoWrite", "Workflow"]   # Workflow: the Goal tab's Write paragraph
NOTE = "Claude session running"
DESK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "review-desk")

RULES = """You are Claude, answering a request a reviewer left in the review desk
(project {project}, thread {thread}). The request, its thread and its place in the
source are below.

How to work:
- Do what the request asks. Use the skills that fit the task (the Skill tool lists
  them; for example citation-grounding for citations, academic-writing with the
  orchestrator for prose).
- Change files only as far as the request needs, with the Edit tool. Other Claude
  sessions work on other comments in the same files at the same time: never rewrite
  a whole file (Write) you did not create, never run git add, commit, stash,
  checkout, reset or restore. Commit only when the request asks for a commit, and
  then only with
    {desk} --config {config} queue commit {project} {thread} [-m MESSAGE]
  which commits the changes on the comment's lines and nothing else.
- Never make HTTP requests to the review desk (localhost); use its command line.
- A question for the reviewer goes into your answer, not into a guess.

Stay on the commented place:
- The request is about one place: the quoted text and its line, and what the
  thread asks about it. Work only there. Do not change or re-check anything
  outside that place unless the request asks for it.
- The answer is only about that place and that request. Nothing about other
  lines, other citations, other files or the state of the repository. No side
  notes, no "also", no unrelated findings.

When you are done, post exactly one answer to the thread, plain text, short: what
you did at that place (file:line), the question the reviewer must answer about
it, or why you could not. Post it with
  {desk} --config {config} queue answer {project} {thread} [--quote "NEW TEXT" [--place FILE:LINE-END]] -
with the text on standard input (a heredoc). That answer closes the request.
When you changed the commented text, pass the new text with --quote (and --place
when its line changed) so the comment stays on it. The quote must be the exact new
text and occur once on those lines; if the command says it does not, fix the quote
or the lines and post again.

{request}
"""


class Agent:
    def __init__(self, cfg, project, entry):
        self.cfg, self.project, self.conf = cfg, project, entry["agent"] or {}
        self.cwd = self.conf.get("cwd") and cfg.resolve(self.conf["cwd"]) or entry["latex_root"]
        self.models = store.models_of(cfg, project)
        self.store = store.Store(cfg.data_dir, project, self.models)
        self.source = source.Source.at(entry["latex_root"])
        self.dir = os.path.join(self.store.root, "agent")
        os.makedirs(os.path.join(self.dir, "logs"), exist_ok=True)
        self.state_path = os.path.join(self.dir, "sessions.json")
        command = self.conf.get("command") or ["claude"]
        found = shutil.which(command[0]) or shutil.which(command[0], path=os.path.expanduser("~/.local/bin"))
        self.command = [found or command[0]] + command[1:]
        self.max_sessions = max(1, int(self.conf.get("max_sessions") or MAX_SESSIONS))
        self.running = {}                   # thread id -> its worker thread (threading.Thread)
        self.lock = threading.Lock()        # guards self.running
        self.wake = threading.Event()       # a session ended: look at the queue again now

    def _state(self):
        state = util.read_json(self.state_path) or {}
        running = state.get("running") or []
        return {"sessions": state.get("sessions") or {},
                "running": [running] if isinstance(running, str) else list(running)}   # a str: one session at a time (before)

    def _save(self, state):
        util.write_json(self.state_path, state)

    def _update(self, change):
        """Read, change and write sessions.json under its lock (sessions end at any time). -> the state"""
        with util.file_lock(os.path.join(self.dir, ".lock")):
            state = self._state()
            change(state)
            self._save(state)
        return state

    def busy(self):
        """The threads a session of this agent is running for now."""
        with self.lock:
            return set(self.running)

    def place(self, thread_id):
        """Where a source comment is as its file reads now: (file, first line, last line);
        None for a comment on no source text (or whose text is gone)."""
        try:
            target = self.store.thread(thread_id)["anchor"]
            if target.get("type") != "source" or self.source is None:
                return None
            data, _ = self.source.read(target["file"])
        except (store.StoreError, repo.RepoError):
            return None
        if data is None:
            return None
        base = self.store.blob(target.get("base")) if target.get("base") else None
        at, _ = anchor_mod.relocate(data.decode("utf-8", errors="replace"), target, base)
        return None if at["status"] == "removed" else (target["file"], at["line"], at["end_line"])

    def next_requests(self):
        """The threads to start a session for now: those interrupted by a restart,
        then those nobody has claimed, oldest first; none whose thread has a session running,
        none whose comment's lines overlap or touch those of a running or chosen one
        (it waits, queued), and no more than max_sessions running in all."""
        busy = self.busy()
        interrupted = set(self._state()["running"]) - busy
        threads, claimed = [], set()
        for entry in self.store.queue():
            if entry["thread"] not in threads:
                threads.append(entry["thread"])
            if entry.get("state") == "working":
                claimed.add(entry["thread"])
        threads.sort(key=lambda t: t not in interrupted)     # interrupted ones first (a stable sort)
        taken = [p for p in (self.place(t) for t in busy) if p]
        chosen = []
        for thread in threads:
            if len(busy) + len(chosen) >= self.max_sessions:
                break
            if thread in busy or (thread in claimed and thread not in interrupted):
                continue        # running here, or claimed by someone else (queue claim)
            at = self.place(thread)
            if at and any(overlap(at, other) for other in taken):
                continue
            chosen.append(thread)
            if at:
                taken.append(at)
        return chosen

    def next_request(self):
        """The first of next_requests, or None."""
        return (self.next_requests() or [None])[0]

    def prompt(self, thread):
        shown = subprocess.run([sys.executable, DESK, "--config", self.cfg.path, "queue", "show", self.project, thread],
                               capture_output=True, text=True)
        return RULES.format(project=self.project, thread=thread, desk=DESK, config=self.cfg.path,
                            request=shown.stdout or shown.stderr)

    def run_one(self, thread):
        """Claim the thread's requests and run one session for them, to its end."""
        self._update(lambda state: state["running"].append(thread) if thread not in state["running"] else None)
        try:
            self._session(thread)
        finally:
            self._update(lambda state: state.update(running=[t for t in state["running"] if t != thread]))

    def _session(self, thread):
        asked = self.store.claim(thread, NOTE)
        session = self._state()["sessions"].get(thread)
        args = list(self.command) + ["-p", self.prompt(thread), "--output-format", "stream-json", "--verbose"]
        args += self.conf.get("args") or DEFAULT_ARGS
        if asked[-1].get("model"):
            args += ["--model", self.models.get(asked[-1]["model"], asked[-1]["model"])]
        if session:
            args += ["--resume", session]
        log_path = os.path.join(self.dir, "logs", "{}-{}.log".format(thread, time.strftime("%Y%m%dT%H%M%S")))
        timeout = 60 * float(self.conf.get("timeout_minutes", 60))
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([os.path.expanduser("~/.local/bin"), env.get("PATH", "")])
        # wait for the session's own background work (a workflow it started) instead of
        # ending the run before the answer is posted; the timeout above still bounds it
        env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] = "0"
        messages = [e["message"] for e in asked]
        result = {}
        with open(log_path, "w", encoding="utf-8") as log, tempfile.TemporaryFile("w+", encoding="utf-8") as err:
            stopped = threading.Event()
            with subprocess.Popen(args, cwd=self.cwd, env=env, stdout=subprocess.PIPE, stderr=err,
                                  encoding="utf-8", errors="replace") as proc:
                def stop():
                    stopped.set()
                    proc.kill()
                timer = threading.Timer(timeout, stop)
                timer.start()
                try:
                    for line in proc.stdout:        # one event per line, as it happens (stream-json)
                        log.write(line)
                        log.flush()
                        try:
                            event = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(event, dict):
                            continue
                        if event.get("type") == "result":
                            result = event
                        said = step(event, self.cwd)
                        if said:
                            self.store.step(thread, messages, said)
                except BaseException:
                    proc.kill()                     # the desk failed while it read: the session goes too
                    raise
                finally:
                    timer.cancel()
            code = "timeout" if stopped.is_set() else proc.returncode
            err.seek(0)
            stderr = err.read()
            log.write(stderr)
        if result.get("session_id"):
            self._update(lambda state: state["sessions"].__setitem__(thread, result["session_id"]))
        mine = {e["message"] for e in asked}
        if any(e["thread"] == thread and e["message"] in mine for e in self.store.queue()):
            self.store.reply(thread, store.CLAUDE, failure(result, code, log_path, stderr, timeout / 60))

    def _work(self, thread):
        """A worker thread: one session; an error that stops it before Claude
        answers is the request's answer, so it does not stay "working"."""
        try:
            self.run_one(thread)
        except Exception as error:
            print("agent ({}, {}): {}".format(self.project, thread, error), file=sys.stderr, flush=True)
            try:
                if any(e["thread"] == thread and e.get("state") == "working" for e in self.store.queue()):
                    self.store.reply(thread, store.CLAUDE, "The Claude session could not run: the desk failed "
                                     "to start or finish it ({}: {}).".format(type(error).__name__, error))
            except Exception as again:
                print("agent ({}, {}): {}".format(self.project, thread, again), file=sys.stderr, flush=True)
        finally:
            with self.lock:
                self.running.pop(thread, None)
            self.wake.set()

    def dispatch(self):
        """Start a session, each in its own thread, for every request next_requests
        names. -> the threads started"""
        started = self.next_requests()
        for thread in started:
            worker = threading.Thread(target=self._work, args=(thread,), daemon=True,
                                      name="agent-{}-{}".format(self.project, thread))
            with self.lock:
                self.running[thread] = worker
            worker.start()
        return started

    def run(self):
        while True:
            self.wake.clear()
            try:
                self.dispatch()
            except Exception as error:      # keep serving; the next poll tries again
                print("agent ({}): {}".format(self.project, error), file=sys.stderr, flush=True)
            self.wake.wait(POLL)


def overlap(a, b):
    """Whether two places (file, first line, last line) share or touch a line of one file."""
    return a[0] == b[0] and a[1] <= b[2] + 1 and b[1] <= a[2] + 1


def _said(text, limit):
    """`text` on one line, its last `limit` characters (… before when cut)."""
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else "…" + text[-limit:]


TOOL_VERBS = {"Read": "Reading", "Edit": "Editing", "MultiEdit": "Editing", "Write": "Writing",
              "NotebookEdit": "Editing"}   # tools on a file: the verb before its path


def step(event, cwd):
    """What a stream-json event of a running session says it is doing now, as a short
    line (None when it starts no step): the last tool call or text of an assistant
    message, the session's own or one of its subagents'. A tool call reads as its
    `description` when it has one (Bash, Agent), else as the tool on its object
    ("Reading FILE" with FILE relative to `cwd`, the pattern, URL or query, the todo in
    progress); text reads as its first line."""
    message = event.get("message") if event.get("type") == "assistant" else None
    blocks = message.get("content") if isinstance(message, dict) else None
    for block in reversed(blocks if isinstance(blocks, list) else []):
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and str(block.get("text") or "").strip():
            return _first(block["text"].strip().split("\n")[0])
        if block.get("type") == "tool_use":
            name, given = str(block.get("name") or "a tool"), block.get("input")
            given = given if isinstance(given, dict) else {}
            if isinstance(given.get("description"), str) and given["description"].strip():
                return _first(given["description"])
            path = given.get("file_path") or given.get("notebook_path")
            if isinstance(path, str) and path:
                inside = os.path.relpath(path, cwd)
                return "{} {}".format(TOOL_VERBS.get(name, name), path if inside.startswith("..") else inside)
            todos = [t for t in given.get("todos") or [] if isinstance(t, dict) and t.get("status") == "in_progress"]
            if todos:
                return _first(todos[0].get("activeForm") or todos[0].get("content") or name)
            for key in ("pattern", "url", "query", "skill", "command", "prompt"):
                if isinstance(given.get(key), str) and given[key].strip():
                    return _first("{} {}".format(name, given[key]))
            return name
    return None


def _first(text, limit=120):
    """`text` on one line, its first `limit` characters (… after when cut)."""
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _minutes(value):
    return "{:g} minute{}".format(value, "" if value == 1 else "s")


SUBTYPES = {   # Claude's JSON result subtype -> what happened, in words
    "error_max_turns": "ran out of turns",
    "error_during_execution": "stopped with an error while it ran",
    "error_max_budget_usd": "reached its spending limit",
    "error_max_structured_output_retries": "could not produce its structured output",
}


def failure(result, code, log_path, stderr="", timeout_minutes=None):
    """The answer for a session that ended without answering its claimed
    request: the cause in plain words, from Claude's JSON result (`result`,
    {} when it printed none), its exit code (`code`, "timeout" when it was
    stopped), its error output (`stderr`) and its time limit; only the fields
    that are there are used. The log path ends it, for reference."""
    turns = result.get("num_turns")
    after = " after {} turn{}".format(turns, "" if turns == 1 else "s") if isinstance(turns, int) else ""
    if code == "timeout":
        text = "The Claude session timed out{} and was stopped before it answered.".format(
            " after " + _minutes(timeout_minutes) if timeout_minutes else "")
    elif result.get("api_error") or result.get("api_error_status") == 429:
        text = "Claude could not answer: {}".format(_said(result.get("result") or result.get("api_error") or "an API error", 300))
        if result.get("api_error") == "usage_limit_reached" or result.get("api_error_status") == 429:
            text += " Ask another model with @opus or @fable."
    elif result and (result.get("is_error") or (result.get("subtype") or "success") != "success"):
        subtype = result.get("subtype") or "error"
        what = SUBTYPES.get(subtype, "ended with an error ({})".format(subtype))
        text = "The Claude session {}{} before it answered.".format(what, after)
        details = result.get("errors") if isinstance(result.get("errors"), list) else []
        said = "; ".join(str(e) for e in details) or (result.get("result") if isinstance(result.get("result"), str) else "")
        if said.strip():
            text += " It said: \"{}\"".format(_said(said, 300))
    elif result:
        text = ("The Claude session finished{} but did not post its answer with `queue answer`, "
                "so the request stayed open.".format(after))
        if str(result.get("result") or "").strip():
            text += " Its last words: \"{}\"".format(_said(result["result"], 300))
    elif code not in (0, None):
        text = "The Claude session failed (exit {}) and printed no result.".format(code)
        lines = [l.strip() for l in (stderr or "").strip().split("\n") if l.strip()][-5:]
        text += " Its last error output: \"{}\"".format(_said(" / ".join(lines), 500)) if lines else \
            " It wrote no error output."
    else:
        text = "The Claude session exited normally (exit 0) but printed no result, so what it did is not known."
        lines = [l.strip() for l in (stderr or "").strip().split("\n") if l.strip()][-5:]
        if lines:
            text += " Its last error output: \"{}\"".format(_said(" / ".join(lines), 500))
    denied = []
    for denial in result.get("permission_denials") or []:
        if isinstance(denial, dict) and denial.get("tool_name"):
            given = denial.get("tool_input") if isinstance(denial.get("tool_input"), dict) else {}
            what = given.get("command") or given.get("file_path") or given.get("pattern") or ""
            denied.append("{}{}".format(denial["tool_name"], " ({})".format(_said(what, 80)) if what else ""))
    if denied:
        text += " It was refused permission for: {}.".format("; ".join(dict.fromkeys(denied)))
    return "{} Its log: {}".format(text, log_path)


def start(cfg):
    """One agent thread per project whose config has an "agent" entry. -> [Agent]"""
    agents = []
    for name, raw in (cfg.raw.get("projects") or {}).items():
        if raw.get("agent") is None:
            continue
        agent = Agent(cfg, name, dict(cfg.project(name), agent=raw["agent"]))
        threading.Thread(target=agent.run, daemon=True, name="agent-" + name).start()
        print("agent: Claude answers @claude requests of {} (in {})".format(name, agent.cwd), flush=True)
        agents.append(agent)
    return agents
