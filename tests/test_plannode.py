"""GET /api/p/P/plancheck and POST /api/p/P/plannode: the paragraph changes of the
files on disk, and the one-click Add node (marker line + plan file) and Remove node;
`review-desk plan add-node` and `plan goal`, the same Add node for the writing loop."""
import contextlib
import io
import os
import tempfile
import unittest

from reviewdesk import bundle, cli, server, util
from tests import helpers
from tests.helpers import Client

INTRO = ("\\section{Intro}\n\\label{sec:intro}\n% plan: 01-intro-p1\nFirst paragraph.\n\n"
         "Second paragraph,\nno marker.\n")


def plan_md(plan, parent, extra=""):
    return "---\nplan: {}\nproject: demo\nparent: {}\nstatus: trial\ntitle: 1 {}\n{}---\n\n**Source:** `sec/intro.tex`.\n".format(
        plan, parent, plan, extra)


class PlanNodeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = self.tmp.name
        self.project, self.data, self.top = helpers.make_project(tmp)
        self.plans = self.project["plan_dir"]
        helpers.write(os.path.join(self.plans, "01-intro.md"),
                      "---\nplan: 01-intro\nproject: demo\nparent: 00-root\nstatus: trial\ntitle: 1 Intro\n---\n\n"
                      "**Source:** `sec/intro.tex`, label `sec:intro`.\n")
        helpers.write(os.path.join(self.plans, "01-intro-p1.md"), plan_md("01-intro-p1", "01-intro", "place: marker\n"))
        helpers.write(os.path.join(self.plans, "01-intro-gone.md"), plan_md("01-intro-gone", "01-intro", "place: marker\n"))
        self.intro = os.path.join(self.project["latex_root"], "sec", "intro.tex")
        helpers.write(self.intro, INTRO)
        helpers.git(self.top, "commit", "-qam", "markers")
        helpers.publish(self.project, self.data)
        cfg = helpers.make_config(tmp, {"demo": {k: v for k, v in self.project.items() if k != "id"}}, data_dir=self.data)
        self.config = os.path.join(tmp, "review-desk.json")
        self.server, self.base = server.start_in_thread(self.data, config=cfg)
        self.client = Client(self.base)
        self.assertEqual(self.client.login("Ann Lee")[0], 200)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def check(self):
        status, body, _ = self.client.call("/api/p/demo/plancheck")
        self.assertEqual(status, 200, body)
        return body

    def served_plan(self):
        directory, _ = bundle.current_bundle(self.data, "demo")
        return util.read_json(os.path.join(directory, "plan.json"))["nodes"]

    def read(self):
        with open(self.intro, encoding="utf-8") as handle:
            return handle.read()

    def test_the_check_of_the_files_on_disk(self):
        out = self.check()
        self.assertEqual([(u["file"], u["line"], u["end_line"], u["parent"], u["words"]) for u in out["unplanned"]],
                         [("sec/intro.tex", 6, 7, "01-intro", "Second paragraph, no marker.")])
        self.assertEqual(out["removed"], ["01-intro-gone"])
        self.assertEqual(out["conflicts"], [])
        place = out["nodes"]["01-intro-p1"]
        self.assertEqual((place["how"], place["file"], place["line"], place["end_line"]), ("marker", "sec/intro.tex", 4, 4))
        self.assertEqual(out["nodes"]["01-intro-gone"]["reason"], "marker removed")
        self.assertEqual(list(out["shas"]), ["sec/intro.tex"])
        self.assertEqual(out["order"], {"01-intro": ["01-intro-gone", "01-intro-p1"]})   # the children, marker nodes in text order
        # an edit on disk is in the next check: two markers above one paragraph
        helpers.write(self.intro, INTRO.replace("% plan: 01-intro-p1\n", "% plan: 01-intro-p1\n% plan: 01-intro-gone\n"))
        out = self.check()
        self.assertEqual([(c["line"], c["nodes"], c["reason"]) for c in out["conflicts"]],
                         [(5, ["01-intro-p1", "01-intro-gone"], "two nodes on one paragraph")])
        self.assertTrue(out["nodes"]["01-intro-p1"]["conflict"] and out["nodes"]["01-intro-gone"]["conflict"])

    def test_add_node_writes_the_marker_and_the_plan_file(self):
        out = self.check()
        old = bundle.current_bundle(self.data, "demo")[1]["bundle_id"]
        status, body, _ = self.client.call("/api/p/demo/plannode", {
            "action": "add", "file": "sec/intro.tex", "line": 6, "sha": out["shas"]["sec/intro.tex"]})
        self.assertEqual(status, 200, body)
        self.assertEqual((body["node"], body["file"]), ("01-intro-p2", "sec/intro.tex"))
        self.assertNotEqual(body["bundle"], old)
        self.assertEqual(self.read(), INTRO.replace("\nSecond", "\n% plan: 01-intro-p2\nSecond"))
        with open(os.path.join(self.plans, "01-intro-p2.md"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(text, "---\nplan: 01-intro-p2\nproject: demo\nparent: 01-intro\nstatus: trial\norder: 2\n"
                               "title: 1 p2 -- Second paragraph, no marker.\nplace: marker\n---\n\n"
                               "# 1 p2 -- Second paragraph, no marker.\n\n**Source:** `sec/intro.tex`.\n\n"
                               "A paragraph of `01-intro`, placed by its marker `% plan: 01-intro-p2` in the source.\n")
        self.assertIn("01-intro-p2", self.served_plan())
        after = self.check()
        self.assertEqual(after["unplanned"], [])
        self.assertEqual((after["nodes"]["01-intro-p2"]["how"], after["nodes"]["01-intro-p2"]["line"]), ("marker", 7))
        self.assertEqual(helpers.git(self.top, "status", "--porcelain"), "M tex/sec/intro.tex")   # not committed

    def test_add_node_refuses_a_stale_file_or_a_wrong_line(self):
        sha = self.check()["shas"]["sec/intro.tex"]
        for body in ({"file": "sec/intro.tex", "line": 6, "sha": "0" * 40},     # the file changed on disk since the check
                     {"file": "sec/intro.tex", "line": 4, "sha": sha},          # a planned paragraph
                     {"file": "sec/intro.tex", "line": 7, "sha": sha}):         # not a paragraph's first line
            status, out, _ = self.client.call("/api/p/demo/plannode", dict(body, action="add"))
            self.assertEqual(status, 409, out)
        self.assertEqual(self.read(), INTRO)
        self.assertNotIn("01-intro-p2.md", os.listdir(self.plans))
        self.assertEqual(self.client.call("/api/p/demo/plannode", {"action": "add", "file": "nope.tex", "line": 1, "sha": sha})[0], 404)
        self.assertEqual(self.client.call("/api/p/demo/plannode", {"action": "move"})[0], 400)

    def test_remove_node_only_for_a_removed_marker(self):
        status, out, _ = self.client.call("/api/p/demo/plannode", {"action": "remove", "node": "01-intro-p1"})
        self.assertEqual(status, 409, out)
        self.assertEqual(self.client.call("/api/p/demo/plannode", {"action": "remove", "node": "nope"})[0], 404)
        self.assertEqual(Client(self.base).call("/api/p/demo/plannode", {"action": "remove", "node": "01-intro-gone"})[0], 401)
        self.assertIn("01-intro-gone.md", os.listdir(self.plans))
        helpers.write(os.path.join(self.plans, "01-intro-gone.goal.json"), '{"version": 1, "node": "01-intro-gone"}')
        status, out, _ = self.client.call("/api/p/demo/plannode", {"action": "remove", "node": "01-intro-gone"})
        self.assertEqual(status, 200, out)
        self.assertEqual([n for n in os.listdir(self.plans) if n.startswith("01-intro-gone")], [])   # with its goal data
        self.assertNotIn("01-intro-gone", self.served_plan())
        self.assertEqual(self.check()["removed"], [])
        self.assertEqual(self.read(), INTRO)


    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--config", self.config, "plan"] + list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_cli_add_node_is_the_desks_add_node(self):
        for line, parent, said in ((7, "01-intro", "sec/intro.tex:7 is not the first line of a prose paragraph"),
                                   (4, "01-intro", "the paragraph at sec/intro.tex:4 has a marker already (01-intro-p1)"),
                                   (6, "02-none", "no plan node 02-none")):
            code, out, err = self.cli("add-node", "demo", "--file", "sec/intro.tex", "--line", str(line), "--parent", parent)
            self.assertEqual((code, out, err.strip()), (1, "", "review-desk: " + said))
        self.assertEqual(self.read(), INTRO)
        self.assertNotIn("01-intro-p2.md", os.listdir(self.plans))
        code, out, err = self.cli("add-node", "demo", "--file", "sec/intro.tex", "--line", "6", "--parent", "01-intro")
        self.assertEqual((code, out, err), (0, "01-intro-p2\n", ""))
        self.assertEqual(self.read(), INTRO.replace("\nSecond", "\n% plan: 01-intro-p2\nSecond"))
        with open(os.path.join(self.plans, "01-intro-p2.md"), encoding="utf-8") as handle:
            self.assertIn("title: 1 p2 -- Second paragraph, no marker.\nplace: marker\n", handle.read())
        self.assertEqual(self.check()["unplanned"], [])
        self.assertEqual(self.cli("goal", "demo", "01-intro-p2")[:2], (0, os.path.join(self.plans, "01-intro-p2.goal.json") + "\n"))
        self.assertEqual(self.cli("goal", "demo", "02-none")[0], 1)


if __name__ == "__main__":
    unittest.main()
