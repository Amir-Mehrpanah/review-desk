import json
import os
import shutil
import stat
import sys
import tempfile
import unittest

import subprocess
import threading
import time

from reviewdesk import agent, anchor, config, store

from tests.helpers import ENV, git, make_project

# a stand-in for `claude -p`: records its arguments, answers the thread unless told not to,
# and prints its result event (stream-json) with a session id
FAKE = """#!{python}
import json, os, subprocess, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as h:
    h.write(json.dumps(args) + "\\n")
prompt = args[args.index("-p") + 1]
if "LIMIT" in prompt:
    print(json.dumps({{"type": "result", "session_id": "s-1", "is_error": True, "api_error_status": 429,
                      "api_error": "usage_limit_reached",
                      "result": "You've hit your Fable limit · resets Dec 2, 3pm. Switch to another model to continue."}}))
    sys.exit(1)
if "SILENT" not in prompt:
    line = next(l for l in prompt.split("\\n") if "queue answer" in l).split()
    line = line[:line.index("answer") + 3]      # the command up to PROJECT THREAD (the options are optional)
    subprocess.run(line + ["-"], input="done: " + os.getcwd(), text=True, check=True)
print(json.dumps({{"type": "result", "session_id": "s-1", "result": "ok"}}))
"""


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.repo = os.path.join(self.d, "repo")
        os.makedirs(self.repo)
        fake = os.path.join(self.d, "claude")
        with open(fake, "w") as h:
            h.write(FAKE.format(python=sys.executable))
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        self.calls = os.path.join(self.d, "calls.jsonl")
        os.environ["FAKE_LOG"] = self.calls
        self.addCleanup(os.environ.pop, "FAKE_LOG", None)
        path = os.path.join(self.d, "review-desk.json")
        with open(path, "w") as h:
            json.dump({"data_dir": "data", "projects": {"p": {
                "latex_root": "repo", "main": "main.tex",
                "agent": {"cwd": "repo", "command": [fake]}}}}, h)
        self.cfg = config.Config(path)
        self.agent = agent.Agent(self.cfg, "p", dict(self.cfg.project("p"), agent=self.cfg.raw["projects"]["p"]["agent"]))
        self.st = store.Store(self.cfg.data_dir, "p")

    def ask(self, text):
        return self.st.add_thread("amir", {"type": "plan", "node": "n1"}, text)["id"]

    def calls_made(self):
        with open(self.calls) as h:
            return [json.loads(line) for line in h]

    def test_a_request_runs_a_session_in_the_repo_that_answers_it(self):
        thread = self.ask("@claude fix this")
        self.assertEqual(self.agent.next_request(), thread)
        self.agent.run_one(thread)
        self.assertEqual(self.st.queue(), [])
        answer = self.st.thread(thread)["messages"][-1]
        self.assertEqual((answer["author"], answer["text"]), (store.CLAUDE, "done: " + os.path.realpath(self.repo)))
        self.assertEqual(self.st.queue("done")[0]["note"], "")   # claimed without a note: the chip says "Claude is working…"
        args = self.calls_made()[0]
        self.assertIn("acceptEdits", args)
        self.assertIn("PreToolUse", json.loads(args[args.index("--settings") + 1])["hooks"])
        self.assertNotIn("--resume", args)
        self.assertIsNone(self.agent.next_request())

    def test_a_later_request_on_the_thread_resumes_its_session(self):
        thread = self.ask("@claude fix this")
        self.agent.run_one(thread)
        self.st.reply(thread, "amir", "@claude and this too")
        self.agent.run_one(self.agent.next_request())
        args = self.calls_made()[1]
        self.assertEqual(args[args.index("--resume") + 1], "s-1")

    def test_a_session_that_does_not_answer_gets_an_answer_naming_its_log(self):
        thread = self.ask("@claude SILENT")
        self.agent.run_one(thread)
        self.assertEqual(self.st.queue(), [])
        text = self.st.thread(thread)["messages"][-1]["text"]
        self.assertIn("finished but did not post its answer with `queue answer`", text)
        self.assertIn('Its last words: "ok"', text)
        self.assertTrue(os.path.isfile(text.split("Its log: ")[1]))

    def model_of(self, args):
        return args[args.index("--model") + 1] if "--model" in args else None

    def test_each_mention_asks_its_model_and_claude_the_default(self):
        for text, model in (("@claude fix this", None), ("@Opus fix this", "opus"), ("please @fable, then @opus", "fable"),
                            ("@opusx fix this @claude", None)):
            thread = self.ask(text)
            self.agent.run_one(thread)
            self.assertEqual(self.model_of(self.calls_made()[-1]), model, text)
            answer = self.st.thread(thread)["messages"][-1]
            self.assertEqual(answer.get("model"), model)

    def test_a_configured_model_is_a_mention_too(self):
        self.agent.models["sonnet"] = "claude-sonnet-x"
        self.agent.store.models["sonnet"] = "claude-sonnet-x"
        thread = self.agent.store.add_thread("amir", {"type": "plan", "node": "n1"}, "@sonnet fix this")["id"]
        self.agent.run_one(thread)
        self.assertEqual(self.model_of(self.calls_made()[-1]), "claude-sonnet-x")

    def test_a_chat_reply_without_a_mention_keeps_the_threads_model_and_resumes_with_it(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "fix this", claude_chat=True)["id"]
        self.agent.run_one(thread)
        self.assertIsNone(self.model_of(self.calls_made()[-1]))
        self.st.reply(thread, "amir", "@opus look again")
        self.agent.run_one(thread)
        args = self.calls_made()[-1]
        self.assertEqual((self.model_of(args), args[args.index("--resume") + 1]), ("opus", "s-1"))
        self.st.reply(thread, "amir", "and once more")
        self.agent.run_one(thread)
        self.assertEqual(self.model_of(self.calls_made()[-1]), "opus")
        self.st.reply(thread, "amir", "@claude back to you")
        self.agent.run_one(thread)
        self.assertIsNone(self.model_of(self.calls_made()[-1]))

    def test_an_ordinary_reply_needs_a_mention(self):
        thread = self.ask("@opus fix this")
        self.agent.run_one(thread)
        self.st.reply(thread, "amir", "thanks")
        self.assertEqual(self.st.queue(), [])

    def test_a_failed_session_quotes_claudes_error(self):
        thread = self.ask("@fable LIMIT")
        self.agent.run_one(thread)
        self.assertEqual(self.model_of(self.calls_made()[-1]), "fable")
        text = self.st.thread(thread)["messages"][-1]["text"]
        self.assertIn("Claude could not answer: You've hit your Fable limit · resets Dec 2, 3pm.", text)
        self.assertIn("@opus or @fable", text)
        self.assertTrue(os.path.isfile(text.split("Its log: ")[1]))
        self.assertEqual(self.st.queue(), [])

    def test_the_prompt_keeps_the_session_on_the_commented_place(self):
        prompt = self.agent.prompt(self.ask("@claude fix this"))
        self.assertIn("Stay on the commented place", prompt)
        self.assertIn("Work only there", prompt)
        self.assertIn("No side\n  notes", prompt)

    def test_the_prompt_has_one_answer_command_that_can_name_the_new_text(self):
        prompt = self.agent.prompt(self.ask("@claude fix this"))
        lines = [l for l in prompt.split("\n") if "queue answer" in l]
        self.assertEqual(len(lines), 1)
        self.assertIn("--quote", lines[0])
        self.assertIn("--place", lines[0])
        self.assertIn("pass the new text with --quote", prompt)

    def test_a_request_interrupted_by_a_restart_runs_again_and_claimed_ones_wait(self):
        first, second = self.ask("@claude one"), self.ask("@claude two")
        self.st.claim(first, "someone else")
        self.assertEqual(self.agent.next_request(), second)
        self.agent._save({"sessions": {}, "running": first})
        self.assertEqual(self.agent.next_request(), first)


# a stand-in for `claude -p` that blocks: it notes that it started, waits until the
# test releases it, then (EDIT in the request) puts " (edited)" after the commented
# text, commits with `queue commit` and answers with --quote; else it just answers
BLOCKING = """#!{python}
import fcntl, json, os, subprocess, sys, time
args = sys.argv[1:]
prompt = args[args.index("-p") + 1]
line = next(l for l in prompt.split("\\n") if "queue answer" in l).split()
desk, thread = line[:line.index("queue")], line[line.index("answer") + 2]
with open(os.environ["FAKE_LOG"], "a") as h:
    h.write(json.dumps({{"thread": thread, "args": args}}) + "\\n")
release = os.environ["FAKE_RELEASE"]
for _ in range(600):
    if os.path.exists(release):
        break
    time.sleep(0.05)
answer = line[:line.index("answer") + 3]
if "EDIT" in prompt:
    shown = subprocess.run(desk + ["comments", "show", answer[-2], thread, "--json"], capture_output=True, text=True, check=True)
    target = json.loads(shown.stdout)["anchor"]
    path = os.path.join(os.environ["FAKE_ROOT"], target["file"])
    new = target["quote"] + " (edited)"
    with open(os.environ["FAKE_LOCK"], "a") as lock:   # the Edit tool: one exact replacement at a time
        fcntl.flock(lock, fcntl.LOCK_EX)
        with open(path) as h:
            text = h.read()
        assert text.count(target["quote"]) == 1
        with open(path, "w") as h:
            h.write(text.replace(target["quote"], new))
    sys.path.insert(0, os.environ["FAKE_REPO"])   # the desk records the edit it made possible (journal.py)
    from reviewdesk import anchor, journal
    at = text.index(target["quote"])
    journal.Journal(os.environ["FAKE_DATA"], "p").append({{"file": target["file"], "before": anchor.text_id(text),
        "after": anchor.text_id(text.replace(target["quote"], new)), "ops": [[at, len(target["quote"]), new]],
        "by": {{"kind": "session", "thread": thread}}}})
    subprocess.run(desk + ["queue", "commit", answer[-2], thread], check=True)
    answer += ["--quote", new]
subprocess.run(answer + ["-"], input="done", text=True, check=True)
print(json.dumps({{"type": "result", "session_id": "s-" + thread, "result": "ok"}}))
"""


class ConcurrentTest(unittest.TestCase):
    """Each pending request gets its own session, at once (agent.dispatch)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.project, _, self.top = make_project(self.d)
        fake = os.path.join(self.d, "claude")
        with open(fake, "w") as h:
            h.write(BLOCKING.format(python=sys.executable))
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        self.calls, self.release = os.path.join(self.d, "calls.jsonl"), os.path.join(self.d, "release")
        env = {"FAKE_LOG": self.calls, "FAKE_RELEASE": self.release, "FAKE_ROOT": self.project["latex_root"],
               "FAKE_LOCK": os.path.join(self.d, "edit.lock"),
               "FAKE_REPO": os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
               "FAKE_DATA": os.path.join(self.d, "data")}
        env.update({k: v for k, v in ENV.items() if k.startswith("GIT_")})
        for key, value in env.items():
            self.addCleanup(os.environ.pop, key, None) if key not in os.environ else None
            os.environ[key] = value
        path = os.path.join(self.d, "review-desk.json")
        with open(path, "w") as h:
            json.dump({"data_dir": "data", "projects": {"p": {
                "latex_root": self.project["latex_root"], "main": "main.tex",
                "agent": {"cwd": self.top, "command": [fake], "max_sessions": 4}}}}, h)
        self.cfg = config.Config(path)
        self.agent = agent.Agent(self.cfg, "p", dict(self.cfg.project("p"), agent=self.cfg.raw["projects"]["p"]["agent"]))
        self.st = self.agent.store
        self.addCleanup(self.finish)

    def finish(self):
        """Release every session and wait for its thread."""
        open(self.release, "w").close()
        for worker in list(self.agent.running.values()):
            worker.join(30)

    def ask_plan(self, text):
        return self.st.add_thread("amir", {"type": "plan", "node": "n1"}, text)["id"]

    def ask_source(self, line, quote, text="@claude EDIT"):
        with open(os.path.join(self.project["latex_root"], "sec", "intro.tex")) as h:
            body = h.read()
        self.st.put_blob(body)
        return self.st.add_thread("amir", anchor.make(body, "sec/intro.tex", line, quote=quote), text)["id"]

    def started(self, count):
        """Wait until `count` sessions have started. -> the threads they run for"""
        for _ in range(400):
            if os.path.exists(self.calls):
                with open(self.calls) as h:
                    calls = [json.loads(l) for l in h]
                if len(calls) >= count:
                    return [c["thread"] for c in calls]
            time.sleep(0.05)
        self.fail("{} sessions did not start".format(count))

    def states(self):
        return {e["thread"]: e.get("state") for e in self.st.queue()}

    def test_pending_requests_start_at_once_and_none_runs_twice(self):
        threads = [self.ask_plan("@claude one"), self.ask_plan("@claude two"), self.ask_plan("@claude three")]
        self.assertEqual(sorted(self.agent.dispatch()), sorted(threads))
        self.assertEqual(sorted(self.started(3)), sorted(threads))       # all three blocked at once
        for _ in range(100):
            if set(self.states().values()) == {"working"}:
                break
            time.sleep(0.05)
        self.assertEqual(self.states(), {t: "working" for t in threads})
        self.assertEqual(self.agent.dispatch(), [])                      # none started again
        self.finish()
        self.assertEqual(self.st.queue(), [])
        self.assertEqual(sorted(self.started(3)), sorted(threads))       # one session each
        for thread in threads:
            answers = [m for m in self.st.thread(thread)["messages"] if m["author"] == store.CLAUDE]
            self.assertEqual(len(answers), 1)
        self.assertEqual(sorted(e["state"] for e in self.st.queue("done")), ["answered"] * 3)
        self.assertEqual(self.agent._state()["running"], [])

    def test_no_more_sessions_than_the_cap(self):
        self.agent.max_sessions = 2
        threads = [self.ask_plan("@claude one"), self.ask_plan("@claude two"), self.ask_plan("@claude three")]
        first = self.agent.dispatch()
        self.assertEqual(len(first), 2)
        self.started(2)
        self.assertEqual(self.agent.dispatch(), [])
        rest = sorted(set(threads) - set(first))
        self.assertEqual(self.states()[rest[0]], None)                   # still queued
        self.finish()
        self.assertEqual(self.agent.dispatch(), rest)
        self.finish()
        self.assertEqual(self.st.queue(), [])

    def test_a_request_queued_on_a_running_thread_waits_for_the_next_session(self):
        """The live incident: a follow-up posted on the thread while its session runs;
        the session answers its own claimed request, so no failure answer is posted."""
        thread = self.ask_plan("@claude one")
        self.agent.dispatch()
        self.started(1)
        for _ in range(100):
            if self.states().get(thread) == "working":
                break
            time.sleep(0.05)
        self.st.reply(thread, "amir", "@claude and two")
        self.assertEqual(self.agent.dispatch(), [])                      # its thread has a session
        self.finish()
        claude = [m["text"] for m in self.st.thread(thread)["messages"] if m["author"] == store.CLAUDE]
        self.assertEqual(claude, ["done"])                               # its own answer, no failure answer
        self.assertEqual([e["text"] for e in self.st.queue()], ["@claude and two"])   # not closed by the first answer
        self.assertEqual(self.st.requests()[thread]["state"], "queued")
        self.assertEqual(self.agent.dispatch(), [thread])
        self.finish()
        self.assertEqual(self.st.queue(), [])
        with open(self.calls) as h:
            args = [json.loads(l)["args"] for l in h][1]
        self.assertEqual(args[args.index("--resume") + 1], "s-" + thread)

    def test_answers_on_one_file_at_once_land_as_separate_commits_of_their_own_change(self):
        head = git(self.top, "rev-parse", "HEAD")
        first = self.ask_source(3, "First paragraph.")
        second = self.ask_source(5, "Second paragraph.")
        self.assertEqual(sorted(self.agent.dispatch()), sorted([first, second]))
        self.started(2)
        self.finish()
        self.assertEqual(self.st.queue(), [])
        commits = git(self.top, "rev-list", head + "..HEAD").split()
        self.assertEqual(len(commits), 2)
        changed = sorted(git(self.top, "show", "--format=", "-U0", c).split("\n")[-1] for c in commits)
        self.assertEqual(changed, ["+First paragraph. (edited)", "+Second paragraph. (edited)"])
        for commit in commits:
            self.assertEqual(git(self.top, "show", "--format=", "--name-only", commit), "tex/sec/intro.tex")
            self.assertRegex(git(self.top, "log", "-1", "--format=%s", commit), r"^Review desk: sec/intro.tex:[35]$")
        self.assertEqual(git(self.top, "status", "--porcelain"), "")
        for thread, line in ((first, 3), (second, 5)):
            self.assertEqual(self.st.thread(thread)["anchor"]["line"], line)

    def test_comments_on_the_same_or_touching_lines_wait_for_each_other(self):
        first = self.ask_source(3, "First paragraph.", text="@claude look")   # nobody edits: an edit that replaces
        same = self.ask_source(3, "paragraph", text="@claude look")          # the other's text removes that comment
        touching = self.ask_source(4, "", text="@claude look")
        elsewhere = self.ask_plan("@claude other")
        on_three = {first, same, touching}                # line 3, line 3, line 4: each touches the others
        started = self.agent.dispatch()
        self.assertEqual(len(started), 2)
        self.assertIn(elsewhere, started)
        self.started(2)
        self.assertEqual(self.agent.dispatch(), [])
        self.assertEqual({self.states()[t] for t in on_three - set(started)}, {None})   # waiting, queued
        for _ in range(2):
            self.finish()
            self.assertEqual(len(set(self.agent.dispatch()) & on_three), 1)
        self.finish()
        self.assertEqual(self.st.queue(), [])



class FailureTest(unittest.TestCase):
    """agent.failure: the cause in plain words, the log path at the end."""
    LOG = "/data/agent/logs/c-1.log"

    def says(self, *args, **kwargs):
        text = agent.failure(*args, **kwargs)
        self.assertTrue(text.endswith(" Its log: " + self.LOG), text)
        self.assertNotRegex(text, r"^\S+ \(exit \d+\)\. Its log")
        return text

    def test_a_session_that_finished_without_answering_quotes_its_last_words(self):
        words = "x" * 400 + " I posted nothing."
        text = self.says({"subtype": "success", "is_error": False, "num_turns": 11, "result": words}, 0, self.LOG)
        self.assertIn("finished after 11 turns but did not post its answer with `queue answer`", text)
        self.assertIn('Its last words: "…' + words[-300:] + '"', text)

    def test_an_error_subtype_is_named_in_words(self):
        text = self.says({"subtype": "error_max_turns", "is_error": True, "num_turns": 30}, 1, self.LOG)
        self.assertIn("The Claude session ran out of turns after 30 turns before it answered.", text)
        text = self.says({"subtype": "error_during_execution", "is_error": True, "num_turns": 2,
                          "errors": ["Tool crashed"]}, 1, self.LOG)
        self.assertIn('stopped with an error while it ran after 2 turns before it answered. It said: "Tool crashed"', text)
        text = self.says({"subtype": "error_new_kind", "is_error": True}, 1, self.LOG)
        self.assertIn("ended with an error (error_new_kind) before it answered.", text)

    def test_permission_denials_name_the_tools(self):
        text = self.says({"subtype": "success", "num_turns": 3, "result": "I could not edit.",
                          "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "sed -i s/a/b/ f.md"}},
                                                 {"tool_name": "Write", "tool_input": {"file_path": "/p/x.md"}}]},
                         0, self.LOG)
        self.assertIn("It was refused permission for: Bash (sed -i s/a/b/ f.md); Write (/p/x.md).", text)

    def test_a_time_limit_says_which_and_how_long(self):
        text = self.says({}, "timeout", self.LOG, "", 480)
        self.assertIn("reached its time limit of 480 minutes (timeout_minutes) while still working", text)
        text = self.says({}, "idle", self.LOG, "", 20)
        self.assertIn("showed no progress for 20 minutes (no event of its own, of its workflows or of its "
                      "background agents; idle_minutes) and was stopped before it answered.", text)

    def test_a_failed_exit_without_json_quotes_its_error_output(self):
        text = self.says({}, 2, self.LOG, "starting\n\nError: invalid model name\n")
        self.assertIn('failed (exit 2) and printed no result. Its last error output: "starting / Error: invalid model name"', text)
        self.assertIn("It wrote no error output.", self.says({}, 127, self.LOG, ""))

    def test_exit_zero_without_json(self):
        text = self.says({}, 0, self.LOG, "")
        self.assertIn("exited normally (exit 0) but printed no result, so what it did is not known.", text)

    def test_a_usage_limit_quotes_claude_and_names_other_models(self):
        text = self.says({"is_error": True, "api_error": "usage_limit_reached", "result": "You've hit your limit."}, 1, self.LOG)
        self.assertIn("Claude could not answer: You've hit your limit. Ask another model with @opus or @fable.", text)


# a stand-in for `claude -p` that streams its events (stream-json): a Bash call, then
# (once the test creates go1) a Read, then (go2) a line of text, then it answers, writes
# a line of error output and prints its result event
STREAMING = """#!{python}
import json, os, subprocess, sys, time
args = sys.argv[1:]
prompt = args[args.index("-p") + 1]
def say(event):
    print(json.dumps(event), flush=True)
def wait(name):
    for _ in range(600):
        if os.path.exists(os.path.join(os.environ["FAKE_DIR"], name)):
            return
        time.sleep(0.05)
def tool(name, given, parent=None):
    say({{"type": "assistant", "parent_tool_use_id": parent,
         "message": {{"content": [{{"type": "thinking", "thinking": "hm"}}, {{"type": "tool_use", "name": name, "input": given}}]}}}})
say({{"type": "system", "subtype": "init", "session_id": "s-9"}})
tool("Bash", {{"command": "ls -la", "description": "List the chapter files"}})
print("not json", flush=True)
wait("go1")
say({{"type": "user", "message": {{"content": [{{"type": "tool_result", "content": "a b"}}]}}}})
tool("Read", {{"file_path": os.path.join(os.getcwd(), "chapters", "x.tex")}}, parent="toolu_1")
wait("go2")
say({{"type": "assistant", "message": {{"content": [{{"type": "text", "text": "Now I fix the sentence.\\nThen more."}}]}}}})
wait("go3")
line = next(l for l in prompt.split("\\n") if "queue answer" in l).split()
subprocess.run(line[:line.index("answer") + 3] + ["-"], input="done", text=True, check=True)
sys.stderr.write("a warning\\n")
say({{"type": "result", "subtype": "success", "session_id": "s-9", "result": "ok"}})
"""


class LogLineTest(unittest.TestCase):
    """The session log keeps every line, but not a task progress event's repeated workflow state."""

    def test_progress_event_loses_workflow_state_only(self):
        event = {"type": "system", "subtype": "task_progress", "description": "write: writer p1 r2",
                 "workflow_progress": [{"label": "x" * 1000}] * 100}
        line = json.dumps(event) + "\n"
        kept = json.loads(agent.log_line(line, event))
        self.assertNotIn("workflow_progress", kept)
        self.assertEqual(kept["description"], "write: writer p1 r2")
        self.assertLess(len(agent.log_line(line, event)), 200)

    def test_other_lines_unchanged(self):
        for line, event in (('{"type": "assistant"}\n', {"type": "assistant"}), ("not json\n", None)):
            self.assertEqual(agent.log_line(line, event), line)


class StepTest(unittest.TestCase):
    """A running session's latest step is recorded on its requests as it streams (agent.step)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.repo = os.path.join(self.d, "repo")
        os.makedirs(self.repo)
        fake = os.path.join(self.d, "claude")
        with open(fake, "w") as h:
            h.write(STREAMING.format(python=sys.executable))
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        os.environ["FAKE_DIR"] = self.d
        self.addCleanup(os.environ.pop, "FAKE_DIR", None)
        path = os.path.join(self.d, "review-desk.json")
        with open(path, "w") as h:
            json.dump({"data_dir": "data", "projects": {"p": {
                "latex_root": "repo", "main": "main.tex", "agent": {"cwd": "repo", "command": [fake]}}}}, h)
        self.cfg = config.Config(path)
        self.agent = agent.Agent(self.cfg, "p", dict(self.cfg.project("p"), agent=self.cfg.raw["projects"]["p"]["agent"]))
        self.st = self.agent.store

    def go(self, name):
        open(os.path.join(self.d, name), "w").close()

    def step_becomes(self, thread, text):
        """Wait until the thread's request shows the step `text`. -> its request state"""
        for _ in range(400):
            now = self.st.requests().get(thread, {})
            if now.get("step") == text:
                return now
            time.sleep(0.05)
        self.fail("the step did not become {!r}: {}".format(text, self.st.requests().get(thread)))

    def test_the_latest_step_shows_while_the_session_runs_and_the_result_is_read_at_the_end(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "@claude fix this")["id"]
        self.addCleanup(lambda: [self.go(n) for n in ("go1", "go2", "go3")])
        worker = threading.Thread(target=self.agent.run_one, args=(thread,))
        worker.start()
        self.addCleanup(worker.join, 30)
        first = self.step_becomes(thread, "List the chapter files")
        self.assertEqual(first["state"], "working")
        self.assertTrue(first["step_time"])
        self.go("go1")
        self.step_becomes(thread, "Reading chapters/x.tex")      # a subagent's step, relative to the session's cwd
        self.go("go2")
        self.step_becomes(thread, "Now I fix the sentence. Then more.")   # whole: Details shows it in full
        self.go("go3")
        worker.join(30)
        self.assertEqual(self.st.requests(), {})                  # answered: no request, no step
        self.assertEqual(self.agent._state()["sessions"][thread], "s-9")   # from the result event
        self.assertEqual([m["text"] for m in self.st.thread(thread)["messages"] if m["author"] == store.CLAUDE], ["done"])
        logs = os.listdir(os.path.join(self.agent.dir, "logs"))
        with open(os.path.join(self.agent.dir, "logs", logs[0])) as h:
            log = h.read().split("\n")
        self.assertEqual(json.loads(log[0])["subtype"], "init")    # every event, in order, then the error output
        self.assertIn("not json", log)
        self.assertEqual(json.loads(log[-3])["type"], "result")
        self.assertEqual(log[-2:], ["a warning", ""])

    def test_a_session_without_progress_is_stopped_and_says_so(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "@claude fix this")["id"]
        self.agent.conf["idle_minutes"] = 0.02          # it waits for go1, which never comes
        self.agent.run_one(thread)
        text = self.st.thread(thread)["messages"][-1]["text"]
        self.assertIn("The Claude session showed no progress for 0.02 minutes", text)
        self.assertEqual(self.st.requests(), {})

    def test_a_new_claim_drops_an_old_step(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "@claude fix this")["id"]
        asked = self.st.claim(thread, "one")
        self.st.step(thread, [e["message"] for e in asked], "  Reading\n  a.tex ")
        self.assertEqual(self.st.requests()[thread]["step"], "Reading a.tex")
        self.assertEqual([s["text"] for s in self.st.activity(thread)], ["Reading a.tex"])
        self.st.claim(thread, "again")
        self.assertNotIn("step", self.st.requests()[thread])
        self.assertEqual(self.st.activity(thread), [])

    def test_the_activity_keeps_the_last_steps_with_their_times_and_only_while_working(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "@claude fix this")["id"]
        self.assertEqual(self.st.activity(thread), [])              # queued: no session, no steps
        asked = [e["message"] for e in self.st.claim(thread)]
        for n in range(store.ACTIVITY + 7):
            self.st.step(thread, asked, "step {}".format(n))
        steps = self.st.activity(thread)
        self.assertEqual([s["text"] for s in steps], ["step {}".format(n) for n in range(7, store.ACTIVITY + 7)])
        self.assertTrue(all(s["time"] for s in steps))
        self.assertEqual(self.st.requests()[thread]["step"], "step {}".format(store.ACTIVITY + 6))
        self.assertNotIn("activity", self.st.requests()[thread])   # the poll's requests stay small
        self.st.reply(thread, store.CLAUDE, "done")
        self.assertEqual(self.st.activity(thread), [])

    def test_step_reads_a_workflow_and_a_background_agent(self):
        tasks = {}
        def system(kind, **fields):
            return agent.step(dict(type="system", subtype=kind, **fields), "/r", tasks)
        self.assertEqual(system("task_started", task_id="w1", task_type="local_workflow", workflow_name="revise-paragraph",
                                description="Revise existing paragraphs with the writer"), "Workflow revise-paragraph started")
        self.assertEqual(system("task_progress", task_id="w1", description="Check: critic claims p1 r1",
                                last_tool_name="critic claims p1 r1"), "Check: critic claims p1 r1")
        self.assertEqual(system("task_started", task_id="a1", task_type="local_agent", description="Plan the paragraphs"),
                         "Background agent Plan the paragraphs started")
        self.assertEqual(system("task_progress", task_id="a1", description="Running Verify the taxonomy"),
                         "Plan the paragraphs: Running Verify the taxonomy")
        self.assertEqual(system("task_notification", task_id="w1", status="completed"), "Workflow revise-paragraph completed")
        # a task started before this run (resumed): its progress only; a shell task and other events: no step
        self.assertEqual(system("task_progress", task_id="old", description="Write: writer p3 r6"), "Write: writer p3 r6")
        self.assertIsNone(system("task_started", task_id="b1", task_type="local_bash", description="Search"))
        self.assertIsNone(system("task_notification", task_id="b1", status="completed"))
        self.assertIsNone(system("task_updated", task_id="w1", patch={"status": "completed"}))
        self.assertIsNone(system("init", session_id="s"))
        self.assertEqual(agent.step({"type": "system", "subtype": "task_progress", "description": "x"}, "/r"), "x")

    def test_step_reads_tool_calls_and_text(self):
        def call(name, given):
            return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": given}]}}
        self.assertEqual(agent.step(call("Agent", {"description": "Check the citation", "prompt": "long"}), "/r"),
                         "Check the citation")
        self.assertEqual(agent.step(call("Edit", {"file_path": "/r/a/b.tex", "old_string": "x"}), "/r"), "Editing a/b.tex")
        self.assertEqual(agent.step(call("Write", {"file_path": "/elsewhere/n.md"}), "/r"), "Writing /elsewhere/n.md")
        self.assertEqual(agent.step(call("Grep", {"pattern": "cite"}), "/r"), "Grep cite")
        self.assertEqual(agent.step(call("TodoWrite", {"todos": [{"status": "completed", "activeForm": "A"},
                                                                 {"status": "in_progress", "activeForm": "Fixing B"}]}), "/r"),
                         "Fixing B")
        self.assertEqual(agent.step(call("Mystery", {}), "/r"), "Mystery")
        long = {"type": "assistant", "message": {"content": [{"type": "text", "text": "w " * 100}]}}
        self.assertEqual(agent.step(long, "/r"), ("w " * 100).strip())   # whole: the page wraps it
        for quiet in ({"type": "user", "message": {"content": [{"type": "tool_result"}]}}, {"type": "result"},
                      {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "x"}]}},
                      {"type": "assistant", "message": "odd"}):
            self.assertIsNone(agent.step(quiet, "/r"))


# a stand-in for `claude -p` that runs a workflow: its own tool call, then only the workflow's
# progress (system task events, as Claude Code streams them while the session waits on it),
# one every 0.1 s until the test creates "end"; it never answers
WORKING = """#!{python}
import json, os, sys, time
def say(event):
    print(json.dumps(event), flush=True)
say({{"type": "assistant", "message": {{"content": [{{"type": "tool_use", "name": "Workflow", "input": {{"script": "x"}}}}]}}}})
say({{"type": "system", "subtype": "task_started", "task_id": "w1", "task_type": "local_workflow", "workflow_name": "loop"}})
n = 0
while not os.path.exists(os.path.join(os.environ["FAKE_DIR"], "end")):
    n += 1
    say({{"type": "system", "subtype": "task_progress", "task_id": "w1", "description": "Write: writer r{{}}".format(n // 3)}})
    time.sleep(0.1)
say({{"type": "result", "subtype": "success", "session_id": "s-3", "result": "ok"}})
"""


class LimitTest(unittest.TestCase):
    """The two time limits (Watchdog): no progress for idle_minutes, or timeout_minutes in all."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        os.makedirs(os.path.join(self.d, "repo"))
        fake = os.path.join(self.d, "claude")
        with open(fake, "w") as h:
            h.write(WORKING.format(python=sys.executable))
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        os.environ["FAKE_DIR"] = self.d
        self.addCleanup(os.environ.pop, "FAKE_DIR", None)
        path = os.path.join(self.d, "review-desk.json")
        with open(path, "w") as h:
            json.dump({"data_dir": "data", "projects": {"p": {
                "latex_root": "repo", "main": "main.tex", "agent": {"cwd": "repo", "command": [fake]}}}}, h)
        self.cfg = config.Config(path)
        self.agent = agent.Agent(self.cfg, "p", dict(self.cfg.project("p"), agent=self.cfg.raw["projects"]["p"]["agent"]))
        self.st = self.agent.store

    def test_a_session_whose_workflow_makes_progress_runs_past_the_idle_limit_until_the_hard_cap(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "@claude fix this")["id"]
        self.agent.conf.update(idle_minutes=0.01, timeout_minutes=0.04)   # 0.6 s quiet; 2.4 s in all
        seen = []
        step = self.st.step
        self.st.step = lambda thread_id, messages, text: (seen.append(text), step(thread_id, messages, text))
        started = time.time()
        self.agent.run_one(thread)
        self.assertGreater(time.time() - started, 2.4)
        text = self.st.thread(thread)["messages"][-1]["text"]
        self.assertIn("reached its time limit of 0.04 minutes (timeout_minutes) while still working", text)
        # the step line follows the workflow, each step once (the same step again is no new step)
        self.assertEqual(seen[:3], ["Workflow", "Workflow loop started", "Write: writer r0"])
        self.assertIn("Write: writer r5", seen)
        self.assertEqual(len(seen), len(set(seen)))

    def test_the_idle_limit_alone_does_not_stop_a_session_in_progress(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "@claude fix this")["id"]
        self.agent.conf.update(idle_minutes=0.01)
        threading.Timer(2.0, lambda: open(os.path.join(self.d, "end"), "w").close()).start()
        self.agent.run_one(thread)
        text = self.st.thread(thread)["messages"][-1]["text"]
        self.assertIn("finished but did not post its answer", text)     # it ran to its end, not stopped


# a stand-in for `claude -p` that starts a tool (a child process that sleeps), says so
# as its step and never ends by itself
HANGING = """#!{python}
import json, os, subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
with open(os.path.join(os.environ["FAKE_DIR"], "child.pid"), "w") as h:
    h.write(str(child.pid))
print(json.dumps({{"type": "assistant", "message": {{"content": [
    {{"type": "tool_use", "name": "Bash", "input": {{"description": "Run the tool"}}}}]}}}}), flush=True)
time.sleep(300)
"""


def gone(pid):
    """Whether process `pid` has ended (a zombie counts)."""
    try:
        with open("/proc/{}/stat".format(pid)) as h:
            return h.read().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


class StopTest(unittest.TestCase):
    """A reviewer's Stop: the requests leave the queue (store.stop), the session's process group is killed (Agent.stop)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        os.makedirs(os.path.join(self.d, "repo"))
        fake = os.path.join(self.d, "claude")
        with open(fake, "w") as h:
            h.write(HANGING.format(python=sys.executable))
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        os.environ["FAKE_DIR"] = self.d
        self.addCleanup(os.environ.pop, "FAKE_DIR", None)
        path = os.path.join(self.d, "review-desk.json")
        with open(path, "w") as h:
            json.dump({"data_dir": "data", "projects": {"p": {
                "latex_root": "repo", "main": "main.tex", "agent": {"cwd": "repo", "command": [fake]}}}}, h)
        self.cfg = config.Config(path)
        self.agent = agent.Agent(self.cfg, "p", dict(self.cfg.project("p"), agent=self.cfg.raw["projects"]["p"]["agent"]))
        self.st = self.agent.store
        agent.AGENTS["p"] = self.agent
        self.addCleanup(agent.AGENTS.pop, "p", None)

    def wait(self, test, what):
        for _ in range(400):
            if test():
                return
            time.sleep(0.05)
        self.fail(what)

    def test_stop_kills_the_session_and_its_tools_and_the_run_ends_as_stopped(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "@claude fix this")["id"]
        self.assertEqual(self.agent.dispatch(), [thread])
        self.wait(lambda: self.st.requests().get(thread, {}).get("step") == "Run the tool", "the session did not start")
        pid_file = os.path.join(self.d, "child.pid")
        self.wait(lambda: os.path.exists(pid_file), "no child")
        with open(pid_file) as h:
            child = int(h.read())
        session = self.agent.procs[thread].pid
        self.st.stop(thread, "amir")
        self.assertTrue(agent.stop("p", thread))
        self.wait(lambda: thread not in self.agent.busy(), "the run did not end")
        self.wait(lambda: gone(child) and gone(session), "the session or its tool still runs")
        texts = [m["text"] for m in self.st.thread(thread)["messages"]]
        self.assertEqual(len(texts), 2)                     # the request and the stop: no failure answer
        self.assertTrue(texts[1].startswith("Stopped by amir."))
        self.assertEqual(self.st.queue(), [])
        self.assertEqual(self.agent._state()["running"], [])   # not run again after a restart
        self.assertEqual(self.agent.next_requests(), [])     # nor now
        self.assertEqual(self.agent.procs, {})
        self.assertFalse(agent.stop("p", thread))            # nothing runs for it any more

    def test_a_stop_before_the_claim_runs_nothing(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "@claude fix this")["id"]
        self.st.stop(thread, "amir")
        self.agent.run_one(thread)
        self.assertFalse(os.path.exists(os.path.join(self.d, "child.pid")))
        self.assertEqual([m["text"] for m in self.st.thread(thread)["messages"]][1:], ["Stopped by amir."])

    def test_a_stop_between_the_claim_and_the_process_start_ends_the_session_at_once(self):
        thread = self.st.add_thread("amir", {"type": "plan", "node": "n1"}, "@claude fix this")["id"]
        claim = self.st.claim
        def claim_then_stop(*args, **kwargs):     # the Stop comes in just after the claim
            out = claim(*args, **kwargs)
            self.st.stop(thread, "amir")
            self.assertFalse(agent.stop("p", thread))   # no process yet
            return out
        self.st.claim = claim_then_stop
        started = time.time()
        self.agent.run_one(thread)
        self.assertLess(time.time() - started, 30)
        texts = [m["text"] for m in self.st.thread(thread)["messages"]]
        self.assertEqual(len(texts), 2)
        self.assertTrue(texts[1].startswith("Stopped by amir."))
        self.assertEqual(self.agent.procs, {})


if __name__ == "__main__":
    unittest.main()
