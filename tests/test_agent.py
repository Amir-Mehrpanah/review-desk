import json
import os
import shutil
import stat
import sys
import tempfile
import unittest

from reviewdesk import agent, config, store

# a stand-in for `claude -p`: records its arguments, answers the thread unless told not to,
# and prints the JSON result with a session id
FAKE = """#!{python}
import json, os, subprocess, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as h:
    h.write(json.dumps(args) + "\\n")
prompt = args[args.index("-p") + 1]
if "LIMIT" in prompt:
    print(json.dumps({{"session_id": "s-1", "is_error": True, "api_error_status": 429,
                      "api_error": "usage_limit_reached",
                      "result": "You've hit your Fable limit · resets Dec 2, 3pm. Switch to another model to continue."}}))
    sys.exit(1)
if "SILENT" not in prompt:
    line = next(l for l in prompt.split("\\n") if "queue answer" in l).split()
    line = line[:line.index("answer") + 3]      # the command up to PROJECT THREAD (the options are optional)
    subprocess.run(line + ["-"], input="done: " + os.getcwd(), text=True, check=True)
print(json.dumps({{"session_id": "s-1", "result": "ok"}}))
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
        args = self.calls_made()[0]
        self.assertIn("acceptEdits", args)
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
        self.assertIn("ended without answering", text)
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


if __name__ == "__main__":
    unittest.main()
