"""The desk's Claude: a headless Claude Code session per @claude request.

`serve` starts `Agent.run` in a thread when a project's config has an "agent"
entry:

    "agent": {
      "cwd": "/path/to/repo",           where the session runs (its CLAUDE.md,
                                        settings and skills apply); default: latex_root
      "command": ["claude"],            optional
      "args": [...],                    optional: replaces DEFAULT_ARGS (permissions)
      "idle_minutes": 20                optional: a session that shows no progress this
                                        long is stopped (IDLE_MINUTES)
      "timeout_minutes": 480            optional: a session's hard cap, however active (TIMEOUT_MINUTES)
      "max_sessions": 4                 optional: sessions running at once (MAX_SESSIONS)
      "models": {"opus": "opus", ...}   optional: mention -> --model value
                                        (store.MODELS is built in)
    }

`Agent.run` looks at the project's pending queue (store.py) every few seconds,
and at once when a session ends. Every request that can start now gets its own
session in its own thread (`dispatch`), running `claude -p PROMPT` at the same
time as the others: the prompt is the request as `review-desk queue show`
prints it, with the rules for answering. The session claims the thread's
requests, without a note (the desk shows "Claude is working" on that thread
only, with the session's latest step) and answers with `review-desk queue answer`, which moves the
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
commit`, which commits only the changes on its comment's paragraphs (diff.scoped:
the file's hunks, one per paragraph, on those paragraphs are staged,
source.Source.commit) under the
lock the desk's Save and Commit hold (.commit.lock), so each commit holds only
its own request's change.

The session prints its events as they happen (--output-format stream-json):
each goes to its log at once, and the latest step it starts (`step`: a tool
call's description, "Reading FILE", or its latest text; a workflow or
background agent it started, and their progress) is recorded on the requests
it claimed (store.step), so the desk shows under "Claude is working" what the
session is doing now and since when, and keeps the last steps as the request's
activity (its Details). Its last event is its result. The stream carries its
background tasks too: while the session waits on a workflow (the Workflow
tool) or a background agent it emits no tool calls of its own, but Claude Code
streams a system event per task step (task_started, task_progress on each of
the task's agents' tool calls, task_notification at its end), so no file of
Claude Code's (a workflow's journal.jsonl, a subagent's transcript) needs to be
read: the stream already has their progress, as it happens.

Time limits: a session is stopped when it has printed no event for
idle_minutes (no progress: neither its own steps nor its workflows' or
background agents', which stream as above), or when it has run for
timeout_minutes in all however active it is (a hard cap). Its answer says
which limit stopped it.

A reviewer's Stop (POST .../comments/THREAD/stop, server.py) takes the thread's
requests out of the queue first (store.stop: queued or working, with "Stopped by
NAME." in the thread), then `stop` ends the thread's session: the claude process
runs in a process group of its own, and the whole group is killed (its tools and
subagents too), as on a timeout. Its requests are no longer pending, so the run
ends without an answer of its own, without a retry and without a restart running
it again. A Stop between the claim and the process start is caught by the
session itself: once its process is known, it looks whether its requests are
still pending, and ends at once when they are not.

State in <data>/review/<project>/agent/: sessions.json (thread -> session id,
and the threads being run, so that requests interrupted by a restart run
again) and one log per session in logs/. A session that ends without answering
its claimed requests gets an answer that states the cause in plain words, from
its result event, exit code and error output (`failure`): finished without
`queue answer` (with its last words), an error subtype (out of turns, say), a
usage limit, tools refused permission, which time limit stopped it, a failed exit (with its last
error output), or no result at all; the log path follows, for reference. A
session that cannot start gets an answer that says why, so no request stays
"working".
"""
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

from . import anchor as anchor_mod
from . import hooks, repo, source, store, util

POLL = 5
ON_RUN_END = None            # callable(project) the server sets: called when a session's run ended (done paragraphs check)
AGENTS = {}               # project -> its Agent (start), for a reviewer's Stop (stop)
MAX_SESSIONS = 4          # sessions at once, unless the config says max_sessions
IDLE_MINUTES = 20         # no event for this long: the session is stopped, unless the config says idle_minutes
TIMEOUT_MINUTES = 480     # a session's hard cap, unless the config says timeout_minutes
DEFAULT_ARGS = ["--permission-mode", "acceptEdits",
                "--allowedTools", "Bash", "Read", "Edit", "Write", "Glob", "Grep", "Skill", "Agent",
                "WebFetch", "WebSearch", "TodoWrite", "Workflow"]   # Workflow: the Goal tab's Write paragraph
DESK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "review-desk")

RULES = """You are Claude, answering a request a reviewer left in the review desk
(project {project}, thread {thread}). The request, its thread and its place in the
source are below.

How to work:
- Do what the request asks. Use the skills that fit the task (the Skill tool lists
  them; for example citation-grounding for citations, academic-writing with the
  orchestrator for prose).
- Edit source files only with the Edit tool (every other way of writing them is refused).
  Change files only as far as the request needs. Other Claude
  sessions work on other comments in the same files at the same time: never rewrite
  a whole file (Write) you did not create, never run git add, commit, stash,
  checkout, reset or restore. Commit only when the request asks for a commit, and
  then only with
    {desk} --config {config} queue commit {project} {thread} [-m MESSAGE]
  which commits the changes on the paragraphs the comment is on (each with its
  heading, plan marker and the blank lines after it) and nothing else, and
  prints the lines it committed. When it refuses (no change there, or a change
  reaching beyond those paragraphs), nothing is committed: tell the reviewer
  its error.
- Never make HTTP requests to the review desk (localhost); use its command line.
- A question for the reviewer goes into your answer, not into a guess.

Stay on what the request names:
- The comment marks where the reviewer pointed; the request says what to change.
  Work on what the request names: the commented text itself, or the paragraph,
  section or lines it refers to from there (for example a comment on a heading
  asking for edits in its paragraph). Do not change anything the request does
  not ask for, and do not re-check other places.
- The answer is about that request only. No side notes, no "also", no unrelated
  findings.
- The comment stays where the reviewer put it: editing text near it does not
  move it. Only when the commented text itself was rewritten does --quote/--place
  apply.

When you are done, post exactly one answer to the thread, plain text, short: what
you did at that place (file:line), the question the reviewer must answer about
it, or why you could not. Post it with
  {desk} --config {config} queue answer {project} {thread} [--quote "NEW TEXT" [--place FILE:LINE-END]] -
with the text on standard input (a heredoc). That answer closes the request.
When you rewrote the commented text itself, pass the new text with --quote (and
--place when its line changed) so the comment moves onto it. The desk allows it
only when your edits deleted or changed text inside the comment's range and the
--place range lies entirely inside text your edits inserted; otherwise the
command refuses and posts nothing: the comment stays where the reviewer put it,
so post the answer without --quote/--place. The quote must be the exact new
text and occur once on those lines; if the command says it does not, fix the
quote or the lines and post again.

{request}
"""


class Agent:
    def __init__(self, cfg, project, entry):
        self.cfg, self.project, self.conf = cfg, project, entry["agent"] or {}
        self.cwd = self.conf.get("cwd") and cfg.resolve(self.conf["cwd"]) or entry["latex_root"]
        self.models = store.models_of(cfg, project)
        self.store = store.Store(cfg.data_dir, project, self.models)
        self.root = entry["latex_root"]
        self.source = source.Source.at(self.root)
        self.dir = os.path.join(self.store.root, "agent")
        os.makedirs(os.path.join(self.dir, "logs"), exist_ok=True)
        self.state_path = os.path.join(self.dir, "sessions.json")
        command = self.conf.get("command") or ["claude"]
        found = shutil.which(command[0]) or shutil.which(command[0], path=os.path.expanduser("~/.local/bin"))
        self.command = [found or command[0]] + command[1:]
        self.max_sessions = max(1, int(self.conf.get("max_sessions") or MAX_SESSIONS))
        self.running = {}                   # thread id -> its worker thread (threading.Thread)
        self.procs = {}                     # thread id -> its session's claude process, while it runs
        self.lock = threading.Lock()        # guards self.running and self.procs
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
            thread = self.store.thread(thread_id)
            target = thread["anchor"]
            if target.get("type") != "source" or self.source is None:
                return None
            data, _ = self.source.read(target["file"])
        except (store.StoreError, repo.RepoError):
            return None
        if data is None:
            return None
        at, _ = self.store.locate(thread, data.decode("utf-8", errors="replace"))
        return None if at["status"] in ("removed", "unplaced") else (target["file"], at["line"], at["end_line"])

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

    def stop(self, thread):
        """End the thread's running session, if one runs here: its process group is
        killed. Its requests must be out of the queue first (store.stop), so the run
        ends as stopped (no answer of its own, no retry). -> whether one ran"""
        with self.lock:                     # held: the process is not reaped meanwhile (its id not reused)
            proc = self.procs.get(thread)
            if proc is not None:
                kill(proc)
        return proc is not None

    def _pending(self, thread, messages):
        """Whether any of the thread's requests `messages` is still pending."""
        return any(e["thread"] == thread and e["message"] in messages for e in self.store.queue())

    def _session(self, thread):
        try:
            asked = self.store.claim(thread)
        except store.NothingPending:
            return              # stopped (store.stop) before it was claimed: nothing to run
        session = self._state()["sessions"].get(thread)
        args = list(self.command) + ["-p", self.prompt(thread), "--output-format", "stream-json", "--verbose"]
        args += self.conf.get("args") or DEFAULT_ARGS
        args += ["--settings", hooks.settings()]
        if asked[-1].get("model"):
            args += ["--model", self.models.get(asked[-1]["model"], asked[-1]["model"])]
        if session:
            args += ["--resume", session]
        log_path = os.path.join(self.dir, "logs", "{}-{}.log".format(thread, time.strftime("%Y%m%dT%H%M%S")))
        limits = {"idle": 60 * float(self.conf.get("idle_minutes", IDLE_MINUTES)),
                  "timeout": 60 * float(self.conf.get("timeout_minutes", TIMEOUT_MINUTES))}
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([os.path.expanduser("~/.local/bin"), env.get("PATH", "")])
        # wait for the session's own background work (a workflow it started) instead of
        # ending the run before the answer is posted; the time limits still bound it
        env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] = "0"
        # a desk session answers a request by editing files itself; a user hook that keeps
        # an interactive main session from editing (orchestrator role) lets this one through
        env["CLAUDE_ALLOW_DIRECT_EDITS"] = "1"
        # the hooks (hooks.py) deny writes outside Edit and journal each Edit
        env.update(REVIEW_DESK_DATA=self.cfg.data_dir, REVIEW_DESK_PROJECT=self.project,
                   REVIEW_DESK_ROOT=self.root, REVIEW_DESK_THREAD=thread)
        # the writing-loop engine's wfstore.py insert hands its exact ops to this command (journaled)
        env["WFSTORE_EDIT_CMD"] = " ".join(shlex.quote(a) for a in [
            sys.executable, DESK, "--config", self.cfg.path, "edit", self.project, "--ops", "-", "--thread", thread])
        messages = [e["message"] for e in asked]
        mine = set(messages)
        result, tasks, said_last = {}, {}, None
        with open(log_path, "w", encoding="utf-8") as log, tempfile.TemporaryFile("w+", encoding="utf-8") as err:
            # a process group of its own: a Stop or a time limit kills the session's tools and subagents too
            with subprocess.Popen(args, cwd=self.cwd, env=env, stdout=subprocess.PIPE, stderr=err,
                                  encoding="utf-8", errors="replace", start_new_session=True) as proc:
                watch = Watchdog(proc, limits["idle"], limits["timeout"])
                with self.lock:
                    self.procs[thread] = proc
                try:
                    if not self._pending(thread, mine):
                        kill(proc)                  # stopped between the claim and now (store.stop)
                    for line in proc.stdout:        # one event per line, as it happens (stream-json)
                        watch.progress()
                        try:
                            event = json.loads(line)
                        except ValueError:
                            event = None
                        log.write(log_line(line, event))
                        log.flush()
                        if not isinstance(event, dict):
                            continue
                        if event.get("type") == "result":
                            result = event
                        said = step(event, self.cwd, tasks)
                        if said and said != said_last:      # the same step again (a task's next tool call) goes on
                            self.store.step(thread, messages, said)
                            said_last = said
                except BaseException:
                    kill(proc)                      # the desk failed while it read: the session goes too
                    raise
                finally:
                    watch.cancel()
                    with self.lock:
                        self.procs.pop(thread, None)
            code = watch.fired or proc.returncode
            err.seek(0)
            stderr = err.read()
            log.write(stderr)
        if result.get("session_id"):
            self._update(lambda state: state["sessions"].__setitem__(thread, result["session_id"]))
        if self._pending(thread, mine):     # not answered, not stopped
            self.store.reply(thread, store.CLAUDE, failure(result, code, log_path, stderr, limits.get(code, 0) / 60))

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
            if ON_RUN_END:      # the session may have edited files with no page open: the one place a run's end is noticed
                try:
                    ON_RUN_END(self.project)
                except Exception as error:
                    print("agent ({}): run-end check: {}".format(self.project, error), file=sys.stderr, flush=True)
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


class Watchdog:
    """Stops a session (kill) at the first of its two limits: `idle` seconds since its
    last progress (progress(): it printed an event), or `timeout` seconds since it
    started. `fired` is then "idle" or "timeout"; None while it runs and after cancel()."""

    def __init__(self, proc, idle, timeout):
        self.proc, self.idle, self.fired = proc, idle, None
        self.last = self.started = time.monotonic()
        self.deadline = self.started + timeout
        self.done = threading.Event()
        threading.Thread(target=self._watch, daemon=True, name="agent-watchdog").start()

    def progress(self):
        self.last = time.monotonic()

    def cancel(self):
        self.done.set()

    def _watch(self):
        while True:
            now, quiet_until = time.monotonic(), self.last + self.idle
            if now >= self.deadline or now >= quiet_until:
                break
            if self.done.wait(min(self.deadline, quiet_until) - now):
                return
        self.fired = "timeout" if now >= self.deadline else "idle"
        kill(self.proc)


def kill(proc):
    """Kill a session's process and everything in its process group (Popen with
    start_new_session: the group is the process's id); one already reaped is left
    (its id may be another process's by now)."""
    if proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def stop(project, thread):
    """End the running session of `thread` in `project`, if this process runs one
    (AGENTS). -> whether one ran"""
    agent = AGENTS.get(project)
    return agent.stop(thread) if agent else False


def overlap(a, b):
    """Whether two places (file, first line, last line) share or touch a line of one file."""
    return a[0] == b[0] and a[1] <= b[2] + 1 and b[1] <= a[2] + 1


def _said(text, limit):
    """`text` on one line, its last `limit` characters (… before when cut)."""
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else "…" + text[-limit:]


TOOL_VERBS = {"Read": "Reading", "Edit": "Editing", "MultiEdit": "Editing", "Write": "Writing",
              "NotebookEdit": "Editing"}   # tools on a file: the verb before its path


TASKS = {"local_workflow": "Workflow", "local_agent": "Background agent"}   # task_type -> its name in a step


def log_line(line, event):
    """The log's copy of one output line: as printed, except a task's progress event, whose
    `workflow_progress` repeats the whole workflow's state on every tool call of every agent in it
    (up to ~125 KB a line); its description, which says what happened, is kept."""
    if isinstance(event, dict) and "workflow_progress" in event:
        return json.dumps({k: v for k, v in event.items() if k != "workflow_progress"}) + "\n"
    return line


def step(event, cwd, tasks=None):
    """What a stream-json event of a running session says it is doing now, as a short
    line (None when it starts no step): the last tool call or text of an assistant
    message, the session's own or one of its subagents'. A tool call reads as its
    `description` when it has one (Bash, Agent), else as the tool on its object
    ("Reading FILE" with FILE relative to `cwd`, the pattern, URL or query, the todo in
    progress); text reads as its first line. A workflow or background agent the session
    started (`task`) reads as its start, each step of its progress and its end."""
    if event.get("type") == "system":
        return task(event, {} if tasks is None else tasks)
    message = event.get("message") if event.get("type") == "assistant" else None
    blocks = message.get("content") if isinstance(message, dict) else None
    for block in reversed(blocks if isinstance(blocks, list) else []):
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and str(block.get("text") or "").strip():
            return _first(block["text"])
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


def task(event, tasks):
    """The step of a system event about a background task of the session: a workflow
    (the Workflow tool) or a background agent; None for any other. task_started: "Workflow
    NAME started"; task_progress: its description (a workflow's "PHASE: AGENT LABEL", a
    background agent's latest tool call, after the agent's description); task_notification:
    "Workflow NAME completed" (or its other status). `tasks` (task id -> "Workflow NAME"
    or "Background agent DESCRIPTION", from task_started) is kept across a session's events;
    a task started before this run (a resumed session) is known by its progress only."""
    kind, task_id = event.get("subtype"), event.get("task_id")
    if kind == "task_started" and event.get("task_type") in TASKS:
        name = event.get("workflow_name") or event.get("description") or ""
        tasks[task_id] = _first("{} {}".format(TASKS[event["task_type"]], name).strip())
        return tasks[task_id] + " started"
    if kind == "task_progress" and str(event.get("description") or "").strip():
        owner = tasks.get(task_id, "")
        if owner.startswith(TASKS["local_agent"]):
            return _first("{}: {}".format(owner[len(TASKS["local_agent"]) + 1:], event["description"]))
        return _first(event["description"])
    if kind == "task_notification" and task_id in tasks:
        return "{} {}".format(tasks[task_id], event.get("status") or "ended")
    return None


def _first(text):
    """`text` whole, on one line: the page cuts the summary line, and Details shows it in full."""
    return " ".join(str(text or "").split())


def _minutes(value):
    return "{:g} minute{}".format(value, "" if value == 1 else "s")


SUBTYPES = {   # Claude's JSON result subtype -> what happened, in words
    "error_max_turns": "ran out of turns",
    "error_during_execution": "stopped with an error while it ran",
    "error_max_budget_usd": "reached its spending limit",
    "error_max_structured_output_retries": "could not produce its structured output",
}


def failure(result, code, log_path, stderr="", minutes=None):
    """The answer for a session that ended without answering its claimed
    request: the cause in plain words, from Claude's JSON result (`result`,
    {} when it printed none), its exit code (`code`; "idle" or "timeout" when
    a time limit stopped it, Watchdog), its error output (`stderr`) and the
    minutes of the limit that stopped it; only the fields that are there are
    used. The log path ends it, for reference."""
    turns = result.get("num_turns")
    after = " after {} turn{}".format(turns, "" if turns == 1 else "s") if isinstance(turns, int) else ""
    if code == "idle":
        text = ("The Claude session showed no progress{} (no event of its own, of its workflows or of its "
                "background agents; idle_minutes) and was stopped before it answered.").format(
            " for " + _minutes(minutes) if minutes else "")
    elif code == "timeout":
        text = ("The Claude session reached its time limit{} (timeout_minutes) while still working, and was "
                "stopped before it answered.").format(" of " + _minutes(minutes) if minutes else "")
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
        AGENTS[name] = agent
        threading.Thread(target=agent.run, daemon=True, name="agent-" + name).start()
        print("agent: Claude answers @claude requests of {} (in {})".format(name, agent.cwd), flush=True)
        agents.append(agent)
    return agents
