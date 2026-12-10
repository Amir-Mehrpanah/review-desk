"""The Goal tab of a plan node: POST /api/p/P/goal/<id> (the goal in its
goal data, made in format v1 when missing), the angle chosen on the page written into
the goal data, and the two requests to Claude (goal/<id>/angles, goal/<id>/write: a
Claude chat on the node with the desk's fixed text; Write paragraph names the
write-paragraph script and its args from the project's config)."""
import json
import os
import re
import unittest

from reviewdesk import agent, bundle, goaldata, server, store, util
from tests import helpers

INTRO = "\\section{Intro}\n\\label{sec:intro}\n% plan: 01-intro-p1\nplaceholder\n\nNo marker here.\n"


def plan_md(plan, parent, status, extra=""):
    return "---\nplan: {}\nproject: demo\nparent: {}\nstatus: {}\ntitle: {}\n{}---\n\nbody\n".format(
        plan, parent, status, plan, extra)


class GoalTabSetup(helpers.ServerMixin):
    """The served project with two marker nodes; `writing` says whether its config has a writing entry."""
    writing = True

    def setUp(self):
        self.tmp = self.case_dir()
        tmp = self.tmp.name
        self.project, self.data, self.top = helpers.make_project(tmp)
        self.plans = self.project["plan_dir"]
        helpers.write(os.path.join(self.plans, "01-intro.md"),
                      "---\nplan: 01-intro\nproject: demo\nparent: 00-root\nstatus: trial\ntitle: 1 Intro\n---\n\n"
                      "**Source:** `sec/intro.tex`, label `sec:intro`.\n")
        helpers.write(os.path.join(self.plans, "01-intro-p1.md"), plan_md("01-intro-p1", "01-intro", "backlog", "place: marker\n"))
        helpers.write(os.path.join(self.plans, "01-intro-p2.md"), plan_md("01-intro-p2", "01-intro", "backlog", "place: marker\n"))
        helpers.write(os.path.join(self.project["latex_root"], "sec", "intro.tex"), INTRO)
        helpers.git(self.top, "add", "-A")
        helpers.git(self.top, "commit", "-qm", "markers")
        helpers.publish(self.project, self.data)
        entry = {k: v for k, v in self.project.items() if k != "id"}
        if self.writing:
            entry.update(writing_root=self.top, writing={"scripts": os.path.join(tmp, "wf"), "genre": "thesis",
                                                                 "terms": os.path.join(tmp, "terms.md"),
                                                                 "verbatim_gate": os.path.join(tmp, "gate.sh"),
                                                                 "papers": os.path.join(tmp, "papers")})
        self.cfg = helpers.make_config(tmp, {"demo": entry}, data_dir=self.data)
        self.serve(self.data, self.cfg)

    def goal_file(self, node="01-intro-p1"):
        return util.read_json(goaldata.path(self.plans, node))

    def served_goal(self, node="01-intro-p1"):
        directory, _ = bundle.current_bundle(self.data, "demo")
        return util.read_json(os.path.join(directory, "plan.json"))["nodes"][node]["goal"]

    def set_goal(self, goal="Attribution maps disagree with the features a model uses."):
        return self.client.call("/api/p/demo/goal/01-intro-p1", {"goal": goal})


class GoalTabTest(GoalTabSetup, unittest.TestCase):
    def test_set_goal_makes_the_goal_file_in_format_v1(self):
        self.assertIsNone(self.goal_file())
        status, out, _ = self.set_goal()
        self.assertEqual(status, 200, out)
        data = self.goal_file()
        self.assertEqual(data, {"version": 1, "node": "01-intro-p1", "context": None,
                                "goal": {"goal": "Attribution maps disagree with the features a model uses.", "goal_source": "user",
                                         "status": "goal-set"},
                                "rounds": [], "sentences": [], "ledger": None, "revisions": [], "migrated_from": None})
        self.assertEqual(goaldata.read(self.plans, "01-intro-p1"), data)   # the desk reads it back as format v1
        self.assertEqual(self.served_goal()["goal"]["status"], "goal-set")   # the plan is reread
        self.assertTrue(os.path.exists(goaldata.lock_path(self.plans, "01-intro-p1")))
        # a second save keeps the loop status and the rest of the file (the loop's requests too); the desk
        # writes no requests
        with open(goaldata.path(self.plans, "01-intro-p1"), "w", encoding="utf-8") as handle:
            json.dump(dict(data, goal=dict(data["goal"], status="written", requests=["Keep it short"]), ledger={"entries": []}), handle)
        self.assertEqual(self.client.call("/api/p/demo/goal/01-intro-p1", {"goal": "A new  takeaway.", "requests": ["ignored"]})[0], 200)
        data = self.goal_file()
        self.assertEqual((data["goal"], data["ledger"]),
                         ({"goal": "A new takeaway.", "goal_source": "user", "status": "written", "requests": ["Keep it short"]},
                          {"entries": []}))
        # refused: an empty goal, a node that is not in the plan
        self.assertEqual(self.set_goal(goal="  ")[0], 400)
        self.assertEqual(self.client.call("/api/p/demo/goal/02-none", {"goal": "x"})[0], 404)

    def choose(self, statement, ref=None, author="Bob"):
        st = store.Store(self.data, "demo")
        record = st.propose_angle("plan:01-intro-p1", author, statement, "Axis: a", ref=ref)
        proposal = record["proposals"][-1]["id"]
        status, out, _ = self.client.call("/api/p/demo/angles/plan:01-intro-p1/choose", {"id": proposal})
        self.assertEqual(status, 200, out)
        return proposal

    def test_a_chosen_angle_goes_into_the_goal_data(self):
        # no goal file yet: the choice makes it, with no loop status (there is no goal)
        self.choose("Start from a failure case")
        self.assertEqual(self.goal_file()["goal"],
                         {"angle": {"chosen": "user", "text": "Start from a failure case\nAxis: a", "chosen_by": "Ann Lee"}})
        # the goal set afterwards: angle-chosen
        self.set_goal()
        self.assertEqual(self.goal_file()["goal"]["status"], "angle-chosen")
        # clearing the choice: back to goal-set
        self.client.call("/api/p/demo/angles/plan:01-intro-p1/choose", {"id": None})
        self.assertEqual((self.goal_file()["goal"].get("angle"), self.goal_file()["goal"]["status"]), (None, "goal-set"))
        # Claude's angle for an angle of the goal data's rounds is chosen by its id
        data = self.goal_file()
        data["rounds"] = [{"round": 1, "kind": "first", "angles": [{"id": "A1", "label": "Failure", "summary": "s"}]}]
        util.write_json(goaldata.path(self.plans, "01-intro-p1"), data)
        proposal = self.choose("Failure: s", ref="A1", author="Claude")
        goal = self.goal_file()["goal"]
        self.assertEqual((goal["angle"], goal["status"]), ({"chosen": "A1", "chosen_by": "Ann Lee"}, "angle-chosen"))
        self.assertEqual(self.served_goal()["goal"]["angle"]["chosen"], "A1")
        # edited by a reviewer, it is the user's own text
        self.client.call("/api/p/demo/angles/plan:01-intro-p1/edit", {"id": proposal, "statement": "Failure, shorter"})
        self.assertEqual(self.goal_file()["goal"]["angle"], {"chosen": "user", "text": "Failure, shorter", "chosen_by": "Ann Lee"})
        # a written paragraph keeps its loop status when the angle changes
        data = self.goal_file()
        data["goal"]["status"] = "done"
        util.write_json(goaldata.path(self.plans, "01-intro-p1"), data)
        self.choose("Yet another")
        self.assertEqual(self.goal_file()["goal"]["status"], "done")

    def test_ask_claude_for_angles(self):
        status, out, _ = self.client.call("/api/p/demo/goal/01-intro-p1/angles", {})
        self.assertEqual(status, 409, out)                  # no goal yet
        self.set_goal()
        st = store.Store(self.data, "demo")
        st.set_default_model("Ann Lee", "opus")
        status, out, _ = self.client.call("/api/p/demo/goal/01-intro-p1/angles", {})
        self.assertEqual(status, 200, out)
        thread = out["thread"]
        self.assertTrue(out["created"] and thread["claude_chat"])
        self.assertEqual((thread["loop"], thread["anchor"]), ("angles", {"type": "plan", "node": "01-intro-p1"}))
        text = thread["messages"][0]["text"]
        self.assertEqual(text, server.ANGLES_REQUEST.format(node="01-intro-p1", goal_file=goaldata.path(self.plans, "01-intro-p1"),
                                                            desk=agent.DESK, config=self.cfg.path, project="demo"))
        self.assertIn("{} --config {} angles add demo plan:01-intro-p1 ".format(agent.DESK, self.cfg.path), text)
        self.assertIn("do not write the paragraph", text)
        [entry] = st.queue()
        self.assertEqual((entry["thread"], entry["model"]), (thread["id"], "opus"))   # the default model applies
        # asked again while it is pending: the same thread, nothing queued
        status, again, _ = self.client.call("/api/p/demo/goal/01-intro-p1/angles", {})
        self.assertEqual((again["created"], again["thread"]["id"], len(st.queue())), (False, thread["id"], 1))
        # the request is no feedback on the angles for the loop
        self.assertEqual(store.unit_status(st, ["plan:01-intro-p1"])[0]["comments"], [])

    def test_write_paragraph_posts_the_loop_with_the_args_of_the_config(self):
        self.assertEqual(self.client.call("/api/p/demo/goal/01-intro-p1/write", {})[0], 409)   # no goal yet
        self.set_goal()
        status, out, _ = self.client.call("/api/p/demo/goal/01-intro-p1/write", {})
        self.assertEqual(status, 200, out)
        thread = out["thread"]
        self.assertEqual((thread["loop"], thread["claude_chat"], thread["anchor"]["node"]), ("write", True, "01-intro-p1"))
        text = thread["messages"][0]["text"]
        script = os.path.join(self.tmp.name, "wf", "write-paragraph.js")
        match = re.search(r"\n    scriptPath: (.+)\n    args: (.+)\n", text)
        self.assertEqual(match.group(1), script)
        args = json.loads(match.group(2))
        self.assertRegex(args.pop("nonce"), r"^n-\d{8}T\d{6}-[0-9a-f]{6}$")
        self.assertEqual(args, {"root": os.path.realpath(self.top), "plansDir": os.path.realpath(self.plans),
                                "texRoot": os.path.realpath(self.project["latex_root"]), "unit": "01-intro-p1",
                                "goal": "Attribution maps disagree with the features a model uses.",
                                "desk": {"project": "demo", "config": self.cfg.path}, "genre": "thesis",
                                "termsFile": os.path.realpath(os.path.join(self.tmp.name, "terms.md")),
                                "verbatimGate": os.path.realpath(os.path.join(self.tmp.name, "gate.sh")),
                                "papers": os.path.realpath(os.path.join(self.tmp.name, "papers"))})
        self.assertTrue(text.startswith("Write the paragraph of plan node 01-intro-p1 with the writing loop: call the Workflow tool once"))
        self.assertIn("sets the node's plan status to trial", text)
        self.assertEqual([e["thread"] for e in store.Store(self.data, "demo").queue()], [thread["id"]])
        # a node with a goal whose marker is in no file: refused, nothing asked
        goaldata.set_goal(self.plans, "01-intro-p2", "Another takeaway.")
        status, out, _ = self.client.call("/api/p/demo/goal/01-intro-p2/write", {})
        self.assertEqual(status, 409, out)
        self.assertIn("not placed by its marker", out["error"])
        self.assertEqual(len(store.Store(self.data, "demo").queue()), 1)

    def test_the_loop_gets_the_workflow_tool(self):
        self.assertIn("Workflow", agent.DEFAULT_ARGS)


class GoalTabWithoutWritingTest(GoalTabSetup, unittest.TestCase):
    """A project whose config has no writing entry: Write paragraph says what is missing."""
    writing = False

    def test_write_paragraph_posts_the_loop_with_the_args_of_the_config(self):
        self.set_goal()
        status, out, _ = self.client.call("/api/p/demo/goal/01-intro-p1/write", {})
        self.assertEqual(status, 400, out)
        self.assertIn("writing entry", out["error"])
        self.assertEqual(store.Store(self.data, "demo").queue(), [])


if __name__ == "__main__":
    unittest.main()
