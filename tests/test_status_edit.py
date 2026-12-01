"""POST /api/p/P/status: plan nodes through the real plans tool (temp plans dir),
goal-tree nodes through the real wfstore.py (temp store); the bundle is reread."""
import json
import os
import tempfile
import unittest

from reviewdesk import bundle, server, statusedit, util
from tests import helpers
from tests.helpers import Client

TOOLS = os.path.isfile(statusedit.PLANS) and os.path.isfile(statusedit.WFSTORE)


def plan_md(plan, status, parent=None):
    return "---\nplan: {}\n{}status: {}\ntitle: {}\n---\nbody\n".format(
        plan, "parent: {}\n".format(parent) if parent else "", status, plan)


@unittest.skipUnless(TOOLS, "needs ~/.local/bin/plans and the orchestrator's wfstore.py")
class StatusEditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = self.tmp.name
        self.project, self.data, _ = helpers.make_project(tmp)
        plans = self.project["plan_dir"]
        for name in os.listdir(plans):
            os.remove(os.path.join(plans, name))
        # root (live) > mid (trial) > a (trial), b (backlog): a -> live rolls mid up to live
        helpers.write(os.path.join(plans, "00-root.md"), plan_md("00-root", "live"))
        helpers.write(os.path.join(plans, "01-mid.md"), plan_md("01-mid", "trial", "00-root"))
        helpers.write(os.path.join(plans, "01-mid-a.md"), plan_md("01-mid-a", "trial", "01-mid"))
        helpers.write(os.path.join(plans, "01-mid-b.md"), plan_md("01-mid-b", "backlog", "01-mid"))
        writing = os.path.join(tmp, "writing-root")
        tree = {"version": 2, "doc": "paper", "context": {}, "revisions": {},
                "root": {"id": "d", "unit": "document", "status": "decomposed",
                         "children": [{"id": "s1", "unit": "section", "status": "goal-set", "children": []}]}}
        helpers.write(os.path.join(writing, "writing", "paper", "tree.json"), json.dumps(tree))
        self.project["writing_root"] = writing
        helpers.publish(self.project, self.data)
        projects = {"demo": {k: v for k, v in self.project.items() if k != "id"}}
        cfg = helpers.make_config(tmp, projects, data_dir=self.data)
        self.server, self.base = server.start_in_thread(self.data, config=cfg)
        self.client = Client(self.base)
        self.assertEqual(self.client.login("Ann Lee")[0], 200)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def served_plan(self):
        directory, _ = bundle.current_bundle(self.data, "demo")
        return util.read_json(os.path.join(directory, "plan.json"))["nodes"]

    def test_plan_status_returns_the_rolled_up_parent_and_rereads_the_bundle(self):
        old = bundle.current_bundle(self.data, "demo")[1]["bundle_id"]
        status, body, _ = self.client.call("/api/p/demo/status", {"kind": "plan", "node": "01-mid-a", "status": "live"})
        self.assertEqual(status, 200, body)
        self.assertEqual({c["id"]: (c["was"], c["status"]) for c in body["changed"]},
                         {"01-mid-a": ("trial", "live"), "01-mid": ("trial", "live")})
        self.assertNotEqual(body["bundle"], old)
        nodes = self.served_plan()
        self.assertEqual((nodes["01-mid-a"]["status"], nodes["01-mid"]["status"]), ("live", "live"))

    def test_bad_status_is_400_and_unknown_node_404(self):
        self.assertEqual(self.client.call("/api/p/demo/status", {"kind": "plan", "node": "01-mid", "status": "finished"})[0], 400)
        self.assertEqual(self.client.call("/api/p/demo/status", {"kind": "plan", "node": "01-mid"})[0], 400)
        self.assertEqual(self.client.call("/api/p/demo/status", {"kind": "goal", "doc": "paper", "node": "s1", "status": "live"})[0], 400)
        self.assertEqual(self.client.call("/api/p/demo/status", {"kind": "plan", "node": "nope", "status": "done"})[0], 404)

    def test_root_invariant_refusal_is_409_with_the_tools_message(self):
        status, body, _ = self.client.call("/api/p/demo/status", {"kind": "plan", "node": "00-root", "status": "done"})
        self.assertEqual(status, 409)
        self.assertIn("refused", body["error"])
        self.assertEqual(self.served_plan()["00-root"]["status"], "live")

    def test_not_logged_in_is_401(self):
        status, _, _ = Client(self.base).call("/api/p/demo/status", {"kind": "plan", "node": "01-mid", "status": "done"})
        self.assertEqual(status, 401)
        self.assertEqual(self.served_plan()["01-mid"]["status"], "trial")

    def test_goal_status_goes_through_the_store_tool(self):
        status, body, _ = self.client.call("/api/p/demo/status", {"kind": "goal", "doc": "paper", "node": "s1", "status": "written"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["changed"], [{"doc": "paper", "id": "s1", "status": "written", "was": "goal-set"}])
        directory, _ = bundle.current_bundle(self.data, "demo")
        goals = util.read_json(os.path.join(directory, "goals.json"))
        self.assertEqual(goals["docs"][0]["nodes"]["s1"]["status"], "written")
        self.assertEqual(goals["docs"][0]["nodes"]["d"]["children"], ["s1"])


if __name__ == "__main__":
    unittest.main()
