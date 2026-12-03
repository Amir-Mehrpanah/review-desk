"""The desk's Claude: a headless Claude Code session per @claude request.

`serve` starts `Agent.run` in a thread when a project's config has an "agent"
entry:

    "agent": {
      "cwd": "/path/to/repo",           where the session runs (its CLAUDE.md,
                                        settings and skills apply); default: latex_root
      "command": ["claude"],            optional
      "args": [...],                    optional: replaces DEFAULT_ARGS (permissions)
      "timeout_minutes": 60             optional
      "models": {"opus": "opus", ...}   optional: mention -> --model value
                                        (store.MODELS is built in)
    }

Every few seconds the agent looks at the project's pending queue (store.py).
A request nobody has claimed is claimed ("Claude session running"), and one
session at a time runs `claude -p PROMPT`: the prompt is the request as
`review-desk queue show` prints it, with the rules for answering. The session
answers with `review-desk queue answer`, which moves the request to done;
when it changed the commented text, it names the new text (--quote, --place)
and the comment is put on it.
A request records the model its mention asked for (store.py): @claude runs
without --model (Claude's default model), @opus with --model opus, and so on.
A later request on the same thread resumes that thread's session (--resume),
so Claude keeps what it did there, with that request's model.

State in <data>/review/<project>/agent/: sessions.json (thread -> session id,
and the thread being run, so that a request interrupted by a restart runs
again) and one log per run in logs/. A session that ends without answering
gets an answer that says so and names its log; when Claude's JSON result is an
error (a usage limit, say), the answer quotes its message.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time

from . import store, util

POLL = 5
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
- Change files only as far as the request needs. Commit only when the request asks
  for a commit.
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
        self.dir = os.path.join(self.store.root, "agent")
        os.makedirs(os.path.join(self.dir, "logs"), exist_ok=True)
        self.state_path = os.path.join(self.dir, "sessions.json")
        command = self.conf.get("command") or ["claude"]
        found = shutil.which(command[0]) or shutil.which(command[0], path=os.path.expanduser("~/.local/bin"))
        self.command = [found or command[0]] + command[1:]

    def _state(self):
        return util.read_json(self.state_path, default={"sessions": {}, "running": None}) or {"sessions": {}, "running": None}

    def _save(self, state):
        util.write_json(self.state_path, state)

    def next_request(self):
        """The thread to run next: one interrupted by a restart, else the oldest unclaimed."""
        pending = self.store.queue()
        running = self._state().get("running")
        if running and any(e["thread"] == running for e in pending):
            return running
        for entry in pending:
            if entry.get("state") != "working":
                return entry["thread"]
        return None

    def prompt(self, thread):
        shown = subprocess.run([sys.executable, DESK, "--config", self.cfg.path, "queue", "show", self.project, thread],
                               capture_output=True, text=True)
        return RULES.format(project=self.project, thread=thread, desk=DESK, config=self.cfg.path,
                            request=shown.stdout or shown.stderr)

    def run_one(self, thread):
        state = self._state()
        state["running"] = thread
        self._save(state)
        asked = self.store.claim(thread, NOTE)[-1]
        session = state["sessions"].get(thread)
        args = list(self.command) + ["-p", self.prompt(thread), "--output-format", "json"]
        args += self.conf.get("args") or DEFAULT_ARGS
        if asked.get("model"):
            args += ["--model", self.models.get(asked["model"], asked["model"])]
        if session:
            args += ["--resume", session]
        log_path = os.path.join(self.dir, "logs", "{}-{}.log".format(thread, time.strftime("%Y%m%dT%H%M%S")))
        timeout = 60 * float(self.conf.get("timeout_minutes", 60))
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([os.path.expanduser("~/.local/bin"), env.get("PATH", "")])
        with open(log_path, "w", encoding="utf-8") as log:
            try:
                proc = subprocess.run(args, cwd=self.cwd, env=env, stdout=subprocess.PIPE, stderr=log,
                                      text=True, timeout=timeout)
                out, code = proc.stdout, proc.returncode
            except subprocess.TimeoutExpired as error:
                out, code = error.stdout or "", "timeout"
            log.write(out if isinstance(out, str) else out.decode("utf-8", "replace"))
        result = {}
        for text in [out] + (out or "").strip().split("\n")[::-1]:   # the JSON result is the output's last line
            try:
                result = json.loads(text)
                break
            except (TypeError, ValueError):
                continue
        if not isinstance(result, dict):
            result = {}
        state = self._state()
        if result.get("session_id"):
            state["sessions"][thread] = result["session_id"]
        state["running"] = None
        self._save(state)
        if any(e["thread"] == thread for e in self.store.queue()):
            self.store.reply(thread, store.CLAUDE, failure(result, code, log_path))

    def run(self):
        while True:
            try:
                thread = self.next_request()
                if thread:
                    self.run_one(thread)
                    continue
            except Exception as error:      # keep serving; the next poll tries again
                print("agent ({}): {}".format(self.project, error), file=sys.stderr, flush=True)
            time.sleep(POLL)


def failure(result, code, log_path):
    """The answer for a session that ended without answering: Claude's own
    error message when its JSON result is an error, else the exit code."""
    if result.get("is_error") or result.get("api_error"):
        text = "Claude could not answer: {}".format(
            " ".join(str(result.get("result") or result.get("api_error") or "an error").split()))
        if result.get("api_error") == "usage_limit_reached" or result.get("api_error_status") == 429:
            text += " Ask another model with @opus or @fable."
        return "{} Its log: {}".format(text, log_path)
    return "The Claude session ended without answering (exit {}). Its log: {}".format(code, log_path)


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
