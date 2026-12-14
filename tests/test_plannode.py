"""GET /api/p/P/plancheck and POST /api/p/P/plannode: the paragraph changes of the
files on disk, and the one-click Add node (marker line + plan file) and Remove node;
`review-desk plan add-node` and `plan goal`, the same Add node for the writing loop."""
import contextlib
import io
import os
import unittest

from reviewdesk import bundle, cli, planmarks, util
from tests import helpers
from tests.helpers import Client

INTRO = ("\\section{Intro}\n\\label{sec:intro}\n% plan: 01-intro-p1\nFirst paragraph.\n\n"
         "Second paragraph,\nno marker.\n")


def plan_md(plan, parent, extra=""):
    return "---\nplan: {}\nproject: demo\nparent: {}\nstatus: trial\ntitle: 1 {}\n{}---\n\n**Source:** `sec/intro.tex`.\n".format(
        plan, parent, plan, extra)


class PlanNodeTest(helpers.ServerMixin, unittest.TestCase):
    def setUp(self):
        self.tmp = self.case_dir()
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
        self.serve(self.data, cfg)

    def check(self):
        status, body, _ = self.client.call("/api/p/demo/plancheck")
        self.assertEqual(status, 200, body)
        return body

    def test_the_page_check_is_per_file(self):
        status, out, _ = self.client.call("/api/p/demo/plancheck?file=sec/intro.tex")
        self.assertEqual(status, 200)
        self.assertNotIn("shas", out); self.assertNotIn("order", out)
        self.assertIn("01-intro-p1", out["nodes"])
        self.assertEqual(self.client.call("/api/p/demo/plancheck?file=")[1]["nodes"], {})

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

    def test_live_places_follow_the_files_on_disk(self):
        """Every node's place is read from the files on disk now: a marker moved by an
        edit (no build) is at its new line; a label node too; /live's plan stamp changes
        with the plan files."""
        before = self.check()["nodes"]
        self.assertEqual((before["01-intro-p1"]["marker_line"], before["01-intro"]["how"], before["01-intro"]["line"]),
                         (3, "label", 2))
        helpers.write(self.intro, "% a new first line\n\n" + INTRO)
        after = self.check()["nodes"]
        self.assertEqual((after["01-intro-p1"]["marker_line"], after["01-intro-p1"]["line"], after["01-intro"]["line"]),
                         (5, 6, 4))
        self.assertEqual(self.served_plan()["01-intro-p1"]["source"]["marker_line"], 3)   # the bundle is as it was
        stamp = self.client.call("/api/p/demo/live")[1]["plan"]
        self.assertEqual(self.client.call("/api/p/demo/live")[1]["plan"], stamp)
        helpers.write(os.path.join(self.plans, "01-intro-p9.md"), plan_md("01-intro-p9", "01-intro"))
        self.assertNotEqual(self.client.call("/api/p/demo/live")[1]["plan"], stamp)

    def test_a_node_added_on_disk_is_in_the_plan_without_a_build(self):
        """GET plan is the plan on disk now: a node file and its marker written after the
        last publish (in a file with markers, and in one with none before) are in the
        served plan, with their status, and placed by the check; /live's stamp moves."""
        stamp = self.client.call("/api/p/demo/live")[1]["plan"]
        self.assertNotIn("01-intro-p9", self.client.call("/api/p/demo/plan")[1]["nodes"])
        helpers.write(self.intro, INTRO.replace("\nSecond", "\n% plan: 01-intro-p9\nSecond"))
        helpers.write(os.path.join(self.plans, "01-intro-p9.md"), plan_md("01-intro-p9", "01-intro", "place: marker\n"))
        main = os.path.join(self.project["latex_root"], "main.tex")   # no marker in it before
        with open(main, encoding="utf-8") as handle:
            text = handle.read()
        helpers.write(main, text.replace("\\input{sec/intro}", "% plan: 01-intro-main\nA main paragraph.\n\n\\input{sec/intro}"))
        helpers.write(os.path.join(self.plans, "01-intro-main.md"),
                      plan_md("01-intro-main", "01-intro", "place: marker\n").replace("status: trial", "status: done"))
        self.assertNotEqual(self.client.call("/api/p/demo/live")[1]["plan"], stamp)
        nodes = self.client.call("/api/p/demo/plan")[1]["nodes"]
        self.assertEqual((nodes["01-intro-p9"]["status"], nodes["01-intro-main"]["status"]), ("trial", "done"))
        self.assertIn("01-intro-main", nodes["01-intro"]["children"])
        self.assertNotIn("01-intro-p9", self.served_plan())   # the bundle is as it was
        places = self.check()["nodes"]
        self.assertEqual((places["01-intro-p9"]["how"], places["01-intro-p9"]["file"], places["01-intro-p9"]["marker_line"]),
                         ("marker", "sec/intro.tex", 6))
        self.assertEqual((places["01-intro-main"]["how"], places["01-intro-main"]["file"], places["01-intro-main"]["marker_line"]),
                         ("marker", "main.tex", 3))
        # a status set on disk is in the next read too (the stamp holds every plan file)
        helpers.write(os.path.join(self.plans, "01-intro-p9.md"), plan_md("01-intro-p9", "01-intro", "place: marker\n")
                      .replace("status: trial", "status: live"))
        self.assertEqual(self.client.call("/api/p/demo/plan")[1]["nodes"]["01-intro-p9"]["status"], "live")

    def test_create_node_for_a_marker_naming_no_node(self):
        helpers.write(self.intro, INTRO.replace("\nSecond", "\n% plan: 01-intro-new\nSecond"))
        stray = [c for c in self.check()["conflicts"] if c["reason"] == "a marker naming no plan node"]
        self.assertEqual([(c["line"], c["nodes"], c["parent"], c["why"]) for c in stray], [(6, ["01-intro-new"], "01-intro", None)])
        for body in ({"line": 7, "node": "01-intro-new"},           # not the marker's line
                     {"line": 6, "node": "01-intro-other"}):        # not the id the marker names
            status, out, _ = self.client.call("/api/p/demo/plannode", dict(body, action="create", file="sec/intro.tex"))
            self.assertEqual(status, 409, out)
        self.assertNotIn("01-intro-new.md", os.listdir(self.plans))
        status, out, _ = self.client.call("/api/p/demo/plannode",
                                          {"action": "create", "file": "sec/intro.tex", "line": 6, "node": "01-intro-new"})
        self.assertEqual(status, 200, out)
        with open(os.path.join(self.plans, "01-intro-new.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "---\nplan: 01-intro-new\nproject: demo\nparent: 01-intro\nstatus: backlog\n"
                             "title: 01-intro-new\nplace: marker\n---\n\n# 01-intro-new\n\n**Source:** `sec/intro.tex`.\n\n"
                             "A paragraph of `01-intro`, placed by its marker `% plan: 01-intro-new` in the source.\n")
        served = self.served_plan()["01-intro-new"]
        self.assertEqual((served["status"], served["parent"]), ("backlog", "01-intro"))
        after = self.check()
        self.assertEqual([c for c in after["conflicts"] if c["reason"] == "a marker naming no plan node"], [])
        self.assertEqual({k: after["nodes"]["01-intro-new"][k] for k in ("how", "marker_line", "line")},
                         {"how": "marker", "marker_line": 6, "line": 7})
        self.assertEqual(self.read(), INTRO.replace("\nSecond", "\n% plan: 01-intro-new\nSecond"))   # the source is not written
        status, out, _ = self.client.call("/api/p/demo/plannode",                                  # once only
                                          {"action": "create", "file": "sec/intro.tex", "line": 6, "node": "01-intro-new"})
        self.assertEqual(status, 409, out)

    def test_create_node_refuses_a_marker_not_above_a_prose_paragraph(self):
        # a marker directly above a float, not prose, and not followed by a blank line
        helpers.write(self.intro, INTRO + "\n% plan: 01-intro-loose\n\\begin{figure}\n\\centering\n\\end{figure}\n")
        stray = [c for c in self.check()["conflicts"] if c["reason"] == "a marker naming no plan node"]
        self.assertEqual([(c["line"], c["parent"], c["why"]) for c in stray],
                         [(9, None, "the marker at sec/intro.tex:9 is neither directly above a prose paragraph "
                                    "nor followed by a blank line")])
        status, out, _ = self.client.call("/api/p/demo/plannode",
                                          {"action": "create", "file": "sec/intro.tex", "line": 9, "node": "01-intro-loose"})
        self.assertEqual(status, 409, out)
        self.assertIn("neither directly above a prose paragraph", out["error"])
        self.assertNotIn("01-intro-loose.md", os.listdir(self.plans))

    def test_create_node_for_a_bare_marker_writes_only_its_plan_file(self):
        # a marker followed by a blank line: the place of a paragraph not written yet
        bare = INTRO + "\n% plan: 01-intro-next\n\nLast paragraph.\n"
        helpers.write(self.intro, bare)
        out = self.check()
        stray = [c for c in out["conflicts"] if c["reason"] == "a marker naming no plan node"]
        self.assertEqual([(c["line"], c["parent"], c["why"]) for c in stray], [(9, "01-intro", None)])
        self.assertEqual([c for c in out["conflicts"] if c["reason"] != "a marker naming no plan node"], [])
        body = {"action": "create", "file": "sec/intro.tex", "line": 9, "node": "01-intro-next"}
        status, got, _ = self.client.call("/api/p/demo/plannode", body)
        self.assertEqual(status, 200, got)
        self.assertEqual(self.read(), bare)                       # the source is not written
        self.assertEqual((got["node"], got["file"], got["sha"]), ("01-intro-next", None, None))
        with open(os.path.join(self.plans, "01-intro-next.md"), encoding="utf-8") as handle:
            self.assertIn("parent: 01-intro\nstatus: backlog\ntitle: 01-intro-next\nplace: marker\n", handle.read())
        after = self.check()
        self.assertEqual(after["conflicts"], [])
        place = after["nodes"]["01-intro-next"]
        self.assertEqual({k: place.get(k) for k in ("how", "marker_line", "line", "end_line", "unwritten", "missing", "conflict")},
                         {"how": "marker", "marker_line": 9, "line": 9, "end_line": 9, "unwritten": True,
                          "missing": None, "conflict": None})
        # a bare marker of a node that exists: not written yet, no conflict
        helpers.write(self.intro, INTRO.replace("% plan: 01-intro-p1\nFirst paragraph.\n", "% plan: 01-intro-p1\n"))
        out = self.check()
        self.assertEqual(out["conflicts"], [])
        self.assertEqual({k: out["nodes"]["01-intro-p1"].get(k) for k in ("how", "unwritten", "conflict")},
                         {"how": "marker", "unwritten": True, "conflict": None})

    def test_create_node_for_a_bare_marker_at_the_end_of_the_file(self):
        helpers.write(self.intro, INTRO + "\n% plan: 01-intro-end")
        status, got, _ = self.client.call("/api/p/demo/plannode", {"action": "create", "file": "sec/intro.tex", "line": 9,
                                                                   "node": "01-intro-end"})
        self.assertEqual(status, 200, got)
        self.assertEqual(self.read(), INTRO + "\n% plan: 01-intro-end")
        self.assertTrue(self.check()["nodes"]["01-intro-end"]["unwritten"])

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
        from reviewdesk import journal
        got = journal.Journal(self.data, "demo").entries("sec/intro.tex")
        self.assertEqual([e["by"]["kind"] for e in got], ["desk"])
        self.assertEqual(journal.apply_ops(INTRO, got[0]["ops"]), self.read())
        with open(os.path.join(self.plans, "01-intro-p2.md"), encoding="utf-8") as handle:
            self.assertIn("title: 1 p2 -- Second paragraph, no marker.\nplace: marker\n", handle.read())
        self.assertEqual(self.check()["unplanned"], [])
        self.assertEqual(self.cli("goal", "demo", "01-intro-p2")[:2], (0, os.path.join(self.plans, "01-intro-p2.goal.json") + "\n"))
        self.assertEqual(self.cli("goal", "demo", "02-none")[0], 1)

    def test_cli_create_node_is_the_desks_create_node(self):
        helpers.write(self.intro, INTRO.replace("\nSecond", "\n% plan: 01-intro-new\nSecond"))
        code, out, err = self.cli("create-node", "demo", "--id", "01-intro-new", "--file", "sec/intro.tex", "--line", "7")
        self.assertEqual((code, out, err.strip()), (1, "", "review-desk: sec/intro.tex:7 is not the marker % plan: 01-intro-new"))
        code, out, err = self.cli("create-node", "demo", "--id", "01-intro-new", "--file", "sec/intro.tex", "--line", "6")
        self.assertEqual((code, out, err), (0, "01-intro-new\n", ""))
        with open(os.path.join(self.plans, "01-intro-new.md"), encoding="utf-8") as handle:
            self.assertIn("parent: 01-intro\nstatus: backlog\ntitle: 01-intro-new\nplace: marker\n", handle.read())
        # a bare marker: only its plan file, the source stays as it is
        helpers.write(self.intro, self.read() + "\n% plan: 01-intro-bare\n")
        before = self.read()
        self.assertEqual(self.cli("create-node", "demo", "--id", "01-intro-bare", "--file", "sec/intro.tex", "--line", "10"),
                         (0, "01-intro-bare\n", ""))
        self.assertEqual(self.read(), before)
        self.assertIn("01-intro-bare.md", os.listdir(self.plans))


if __name__ == "__main__":
    unittest.main()
