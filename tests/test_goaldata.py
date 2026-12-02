"""A plan node's goal data (<plan dir>/<id>.goal.json, goaldata.py): read into the
bundle's plan at publish, its writing-loop status set from the page, and the
angle round trip through the CLI the writing loop calls."""
import contextlib
import io
import json
import os
import re
import tempfile
import unittest

from reviewdesk import bundle, cli, server, store, util
from tests import helpers
from tests.helpers import Client

GOAL = {
    "version": 1, "node": "01-intro", "context": {"genre": "paper"},
    "goal": {"unit": "section", "goal": "G", "takeaway": {"text": "T"}, "status": "angles-proposed",
             "requests": "one ask", "unknown": "dropped"},
    "rounds": [{"round": 1, "kind": "explore", "base": None, "feedback": None,
                "angles": [{"id": "r1a", "round": 1, "rank": 1, "label": "a", "summary": "sa", "extra": "x"}]}],
    "sentences": [{"id": "n1", "position": "opening", "goal": "n1 goal", "status": "written"}],
    "ledger": [{"round": 1, "note": "kept on disk"}], "revisions": [], "migrated_from": None,
}


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue() + err.getvalue()


class GoalDataTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project, self.data, _ = helpers.make_project(self.tmp.name)
        self.plans = self.project["plan_dir"]
        helpers.write(os.path.join(self.plans, "01-intro.goal.json"), json.dumps(GOAL))
        helpers.write(os.path.join(self.plans, "00-root.goal.json"), json.dumps(dict(GOAL, node="other")))
        helpers.publish(self.project, self.data)
        cfg = helpers.make_config(self.tmp.name, {"demo": {k: v for k, v in self.project.items() if k != "id"}},
                                  data_dir=self.data)
        self.server, self.base = server.start_in_thread(self.data, config=cfg)
        self.client = Client(self.base)
        self.assertEqual(self.client.login("Ann Lee")[0], 200)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def served_plan(self):
        directory, _ = bundle.current_bundle(self.data, "demo")
        self.assertFalse(os.path.exists(os.path.join(directory, "goals.json")))
        return util.read_json(os.path.join(directory, "plan.json"))["nodes"]

    def test_publish_puts_the_goal_data_on_its_plan_node(self):
        nodes = self.served_plan()
        goal = nodes["01-intro"]["goal"]
        self.assertEqual(goal["goal"], {"unit": "section", "goal": "G", "takeaway": {"text": "T"},
                                        "status": "angles-proposed", "requests": ["one ask"]})
        self.assertEqual(goal["rounds"], [{"round": 1, "kind": "explore",
                                           "angles": [{"id": "r1a", "round": 1, "rank": 1, "label": "a", "summary": "sa"}]}])
        self.assertEqual(goal["sentences"], [{"id": "n1", "position": "opening", "goal": "n1 goal", "status": "written"}])
        self.assertEqual(goal["context"], {"genre": "paper"})
        self.assertNotIn("ledger", goal)
        self.assertEqual(nodes["00-root"]["goal"], {"error": "{}: node is 'other', not '00-root' (the file's name)".format(
            os.path.join(self.plans, "00-root.goal.json"))})
        self.assertEqual(nodes["01-intro"]["status"], "trial")              # the plan status is its own

    def test_the_loop_status_is_written_to_the_goal_data_only(self):
        status, body, _ = self.client.call("/api/p/demo/status", {"kind": "goal", "node": "01-intro", "status": "angle-chosen"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["changed"], [{"id": "01-intro", "status": "angle-chosen", "was": "angles-proposed"}])
        on_disk = util.read_json(os.path.join(self.plans, "01-intro.goal.json"))
        self.assertEqual(on_disk, dict(GOAL, goal=dict(GOAL["goal"], status="angle-chosen")))   # the rest kept as it was
        nodes = self.served_plan()
        self.assertEqual((nodes["01-intro"]["goal"]["goal"]["status"], nodes["01-intro"]["status"]), ("angle-chosen", "trial"))
        for body, code in (({"kind": "goal", "node": "01-intro", "status": "trial"}, 400),
                           ({"kind": "goal", "node": "02-none", "status": "done"}, 404),
                           ({"kind": "goal", "node": "00-root", "status": "done"}, 422)):
            self.assertEqual(self.client.call("/api/p/demo/status", body)[0], code, body)


class AngleRoundTripTest(unittest.TestCase):
    """The commands the writing loop runs: `angles add` with round, rank and ref,
    then, after reviewers act in the page, `angles status` for the waiting units."""
    UNIT = "plan:01-intro"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.project, cls.data, _ = helpers.make_project(cls.tmp.name)
        helpers.publish(cls.project, cls.data)
        cls.server, cls.base = server.start_in_thread(cls.data)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def post(self, unit, statement, round_no, rank, ref):
        code, out = run_cli("--data", self.data, "angles", "add", "demo", unit, statement,
                            "--outline", "Axis: x\nForegrounds: f\nGives up: g",
                            "--round", str(round_no), "--rank", str(rank), "--ref", ref)
        self.assertEqual(code, 0)
        match = re.fullmatch(r"(\S+): (\d+) proposal\(s\); added (a-\S+)\n", out)
        self.assertTrue(match, out)
        self.assertEqual(match.group(1), unit)
        return match.group(3)

    def status(self, *units):
        code, out = run_cli("--data", self.data, "angles", "status", "demo", *units, "--json")
        self.assertEqual(code, 0)
        return json.loads(out)["units"]

    def test_choice_round_trip(self):
        ids = [self.post(self.UNIT, "Point to the page: say the details follow", 1, 1, "r1a"),
               self.post(self.UNIT, "List the details: name them in one sentence", 1, 2, "r1b")]
        self.assertEqual(self.status(self.UNIT), [{"unit": self.UNIT, "chosen": False, "comments": []}])
        ann = Client(self.base)
        ann.login("Ann Lee")
        _, record, _ = ann.call("/api/p/demo/angles/{}/choose".format(self.UNIT), {"id": ids[1]})
        self.assertEqual(record["proposals"][1]["ref"], "r1b")
        row = self.status(self.UNIT)[0]
        self.assertEqual({k: row[k] for k in ("unit", "chosen", "proposal", "proposed_by", "edited", "ref", "round", "comments")},
                         {"unit": self.UNIT, "chosen": True, "proposal": ids[1], "proposed_by": "Claude", "edited": False,
                          "ref": "r1b", "round": 1, "comments": []})
        self.assertEqual((row["statement"], row["chosen_by"]), ("List the details: name them in one sentence", "Ann Lee"))
        # an edit by the reviewer makes it the user's own angle for the loop
        ann.call("/api/p/demo/angles/{}/edit".format(self.UNIT), {"id": ids[1], "statement": "List the two details"})
        row = self.status(self.UNIT)[0]
        self.assertEqual((row["edited"], row["statement"]), (True, "List the two details"))

    def test_comments_on_a_plan_node_come_back_without_claude_messages(self):
        unit = "plan:00-root"
        ann = Client(self.base)
        ann.login("Ann Lee")
        status, thread, _ = ann.call("/api/p/demo/comments", {"anchor": {"type": "plan", "node": "00-root"},
                                                              "text": "like A1 but end on the formula"})
        self.assertEqual(status, 200)
        st = store.Store(self.data, "demo")
        st.reply(thread["id"], store.CLAUDE, "Noted.")
        st.reply(thread["id"], "Bob", "and keep it short")
        self.assertEqual(self.status(unit)[0]["comments"], [{"id": thread["id"], "author": "Ann Lee",
                                                            "text": "like A1 but end on the formula\n\nand keep it short"}])
        st.set_status(thread["id"], "Ann Lee", "resolved")
        self.assertEqual(self.status(unit)[0]["comments"], [])
        # the goal-tree anchor is gone with the goal trees
        self.assertEqual(ann.call("/api/p/demo/comments", {"anchor": {"type": "goal", "doc": "d", "node": "s"}, "text": "x"})[0], 400)

    def test_bad_round_or_rank_is_refused(self):
        code, _ = run_cli("--data", self.data, "angles", "add", "demo", self.UNIT, "x", "--rank", "0")
        self.assertEqual(code, 1)
        with self.assertRaises(store.StoreError):
            store.Store(self.data, "demo").propose_angle(self.UNIT, "Claude", "x", round="two")


if __name__ == "__main__":
    unittest.main()
