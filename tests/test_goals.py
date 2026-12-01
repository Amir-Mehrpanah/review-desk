"""Goal trees of the writing workflows: listing at publish time, the angle
round trip through the CLI the workflow engine calls, and the HTTP routes."""
import contextlib
import io
import json
import os
import re
import tempfile
import unittest

from reviewdesk import bundle, cli, goals, server, store
from tests import helpers
from tests.helpers import Client, git

METHOD = ("% wf:demo:s\n\\section{Method}\n% wf:demo:s.g1\nThe method has one step.\n\n"
          "% wf:demo:s.g2\n\n% wf:demo:s.g3\n")

# A tree as the engine writes it: flat `angles` with round/round_no, desk ids.
ENGINE_TREE = {
    "version": 1, "doc": "demo", "context": {"genre": "paper", "motivation": "m"},
    "root": {"id": "s", "unit": "section", "heading": "Method", "file": "tex/sec/method.tex", "goal": "G",
             "status": "scaffolded",
             "angles": [{"id": "A1", "round": "first", "round_no": 1, "rank": 1, "label": "L1", "axis": "x",
                         "summary": "S1", "foregrounds": "f", "gives_up": "g", "desk_id": "a-1"},
                        {"id": "A2", "round": "first", "round_no": 1, "rank": 2, "label": "L2", "axis": "x",
                         "summary": "S2", "foregrounds": "f", "gives_up": "g"},
                        {"id": "A3", "round": "variant", "round_no": 2, "rank": 1, "label": "L3", "axis": "x",
                         "summary": "S3", "foregrounds": "f", "gives_up": "g"}],
             "angle": {"chosen": "A3"},
             "children": [
                 {"id": "s.g1", "unit": "paragraph", "position": "opening", "role": "definition",
                  "goal": "g1", "status": "done", "children": [
                      {"id": "s.g1.n1", "unit": "sentence", "role": "claim", "goal": "n1", "status": "goal-set"}]},
                 {"id": "s.g2", "unit": "paragraph", "position": "body", "goal": "g2", "status": "angles-proposed",
                  "takeaway": {"text": "T2", "motivation": "M"},
                  "angle_rounds": [
                      {"round": 1, "kind": "explore", "angles": [
                          {"id": "r1b", "round": 1, "rank": 2, "label": "b", "summary": "sb", "serves_takeaway": "x"},
                          {"id": "r1a", "round": 1, "rank": 1, "label": "a", "summary": "sa", "serves_takeaway": "y"}]},
                      {"round": 2, "kind": "variants", "base": "r1a", "feedback": "shorter", "angles": [
                          {"id": "r2a", "round": 2, "rank": 1, "label": "c", "summary": "sc", "variant_of": "r1a"}]}]},
                 {"id": "s.g3", "unit": "paragraph", "position": "closing", "goal": "g3", "status": "goal-set"},
                 {"id": "s.g4", "unit": "paragraph", "position": "closing", "goal": "g4", "status": "goal-set",
                  "file": "tex/sec/method.tex"}]},
    "revisions": {"r1234": {"id": "r1234", "unit": "paragraph", "goal": "revised", "status": "done",
                            "file": "tex/sec/intro.tex", "anchor": "Second paragraph."}},
    "ledger": {"s.g1": {"entries": [{"id": "x"}], "rounds": 2, "deliveries": []}},
}


def run_cli(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(list(argv))
    return code, out.getvalue()


def add_tree(top, doc="demo", tree=None):
    helpers.write(os.path.join(top, "writing", doc, "tree.json"), json.dumps(tree or ENGINE_TREE))
    helpers.write(os.path.join(top, "tex", "sec", "method.tex"), METHOD)
    with open(os.path.join(top, "tex", "main.tex"), "w") as handle:
        handle.write("\\documentclass{article}\n\\begin{document}\n\\input{sec/intro}\n\\input{sec/method}\n\\end{document}\n")


class HeadingLineTest(unittest.TestCase):
    def test_any_level_short_titles_and_markup_are_found(self):
        text = ("% \\section{Method}\n\\chapter{The  Method}\n\\section[Short]{A Long \\emph{Title}}\n"
                "\\subsection*{Results \\& Discussion}\n")
        self.assertEqual(goals._heading_line(text, "The Method"), 2)
        self.assertEqual(goals._heading_line(text, "Short"), 3)
        self.assertEqual(goals._heading_line(text, "A long title"), 3)
        self.assertEqual(goals._heading_line(text, "Results & Discussion"), 4)
        self.assertIsNone(goals._heading_line(text, "Method"))
        self.assertIsNone(goals._heading_line(text, ""))


class GoalTreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project, self.data, self.top = helpers.make_project(self.tmp.name)
        add_tree(self.top)
        git(self.top, "add", "-A")
        git(self.top, "commit", "-q", "-m", "tree")
        self.project["writing_root"] = self.top

    def tearDown(self):
        self.tmp.cleanup()

    def published_goals(self):
        directory, _ = bundle.current_bundle(self.data, "demo")
        with open(os.path.join(directory, "goals.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def test_publish_lists_the_goal_trees_with_marker_places(self):
        manifest = helpers.publish(self.project, self.data)
        self.assertEqual(manifest["goals"], {"docs": 1, "nodes": 7})
        doc = self.published_goals()["docs"][0]
        self.assertEqual((doc["doc"], doc["roots"]), ("demo", ["s", "r1234"]))
        nodes = doc["nodes"]
        self.assertEqual(nodes["s"]["children"], ["s.g1", "s.g2", "s.g3", "s.g4"])
        self.assertEqual(nodes["s.g1"]["children"], ["s.g1.n1"])
        self.assertEqual(nodes["s.g1.n1"]["parent"], "s.g1")
        # marker lines, found in the bundle's sources (paths relative to the LaTeX root)
        self.assertEqual(nodes["s"]["source"], {"file": "sec/method.tex", "line": 1, "text": True})
        self.assertEqual(nodes["s.g1"]["source"], {"file": "sec/method.tex", "line": 3, "text": True})
        self.assertEqual(nodes["s.g2"]["source"], {"file": "sec/method.tex", "line": 6, "text": False})
        self.assertEqual(nodes["s.g3"]["source"]["text"], False)          # marker at the end of the file
        self.assertIsNone(nodes["s.g4"]["source"])                         # no marker yet
        # where the unwritten paragraph will go: under its parent's heading
        self.assertEqual(nodes["s.g4"]["planned"], {"file": "sec/method.tex", "line": 2, "how": "heading"})
        self.assertIsNone(nodes["s.g3"]["planned"])                        # it has a marker
        # a revised paragraph is found by its anchor
        self.assertEqual(nodes["r1234"]["source"], {"file": "sec/intro.tex", "line": 5, "text": True})
        self.assertNotIn("ledger", doc)

    def test_planned_place_of_an_unwritten_node(self):
        tree = json.loads(json.dumps(ENGINE_TREE))
        kids = tree["root"]["children"]
        kids[3]["after"] = "The method has one step."                     # s.g4: after that paragraph
        kids.append({"id": "s.g5", "unit": "paragraph", "goal": "g5", "status": "goal-set"})   # inherits the file
        kids.append({"id": "s.g6", "unit": "paragraph", "goal": "g6", "status": "goal-set", "file": "tex/sec/none.tex"})
        tree["root"]["heading"] = "Not in the file"
        add_tree(self.top, tree=tree)
        git(self.top, "add", "-A")
        git(self.top, "commit", "-q", "-m", "tree 2")
        helpers.publish(self.project, self.data)
        nodes = self.published_goals()["docs"][0]["nodes"]
        self.assertEqual(nodes["s.g4"]["planned"], {"file": "sec/method.tex", "line": 4, "how": "after"})
        self.assertEqual(nodes["s.g5"]["planned"], {"file": "sec/method.tex", "line": 8, "how": "end"})
        self.assertEqual(nodes["s.g6"]["planned"], {"file": "sec/none.tex", "line": None, "how": "missing"})
        self.assertIsNone(nodes["r1234"]["planned"])

    def test_angle_rounds_from_both_tree_shapes(self):
        helpers.publish(self.project, self.data)
        nodes = self.published_goals()["docs"][0]["nodes"]
        flat = nodes["s"]["rounds"]
        self.assertEqual([(r["round"], r["kind"]) for r in flat], [(1, "explore"), (2, "variants")])
        self.assertEqual([a["id"] for a in flat[0]["angles"]], ["A1", "A2"])
        self.assertEqual(flat[0]["angles"][0]["desk_id"], "a-1")
        schema = nodes["s.g2"]["rounds"]
        self.assertEqual([a["id"] for a in schema[0]["angles"]], ["r1a", "r1b"])   # sorted by rank
        self.assertEqual((schema[1]["base"], schema[1]["feedback"]), ("r1a", "shorter"))
        self.assertEqual(nodes["s.g2"]["takeaway"]["text"], "T2")

    def test_old_engine_trees_without_round_numbers(self):
        tree = json.loads(json.dumps(ENGINE_TREE))
        for a in tree["root"]["angles"]:
            del a["round_no"], a["rank"]
        rounds = goals._rounds(tree["root"])
        self.assertEqual([[a["id"] for a in r["angles"]] for r in rounds], [["A1", "A2"], ["A3"]])
        self.assertEqual([a["rank"] for a in rounds[0]["angles"]], [1, 2])

    def test_plan_only_refresh_rereads_the_trees_and_never_writes_the_project(self):
        helpers.publish(self.project, self.data)
        tree = json.loads(json.dumps(ENGINE_TREE))
        tree["root"]["children"][2]["status"] = "angles-proposed"
        add_tree(self.top, tree=tree)
        add_tree(self.top, doc="other", tree=dict(tree, doc="other"))
        before = git(self.top, "status", "--porcelain")
        _, manifest = bundle.refresh_bundle(self.project, self.data)
        bundle.activate(self.data, "demo", manifest["bundle_id"])
        trees = self.published_goals()
        self.assertEqual([d["doc"] for d in trees["docs"]], ["demo", "other"])
        self.assertEqual(trees["docs"][0]["nodes"]["s.g3"]["status"], "angles-proposed")
        self.assertEqual(git(self.top, "status", "--porcelain"), before)

    def test_a_broken_tree_is_skipped_with_an_error(self):
        helpers.write(os.path.join(self.top, "writing", "bad", "tree.json"), "{not json")
        helpers.publish(self.project, self.data)
        trees = self.published_goals()
        self.assertEqual([d["doc"] for d in trees["docs"]], ["demo"])
        self.assertTrue(trees["errors"] and "bad" in trees["errors"][0])

    def test_writing_root_is_resolved_from_the_config(self):
        cfg = helpers.make_config(self.tmp.name, {"demo": {"latex_root": "project/tex", "main": "main.tex",
                                                           "writing_root": "project"}})
        entry = cfg.project("demo")
        self.assertEqual(entry["writing_root"], self.top)


class EngineRoundTripTest(unittest.TestCase):
    """The commands src/engine.js runs: `angles add` with round, rank and ref,
    then, after reviewers act in the page, `angles status` for the waiting units."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.project, cls.data, cls.top = helpers.make_project(cls.tmp.name)
        add_tree(cls.top)
        git(cls.top, "add", "-A")
        git(cls.top, "commit", "-q", "-m", "tree")
        cls.project["writing_root"] = cls.top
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
        unit = goals.unit("demo", "s.g2")
        self.assertEqual(unit, "goal:demo:s.g2")
        ids = [self.post(unit, "Point to the page: say the details follow", 1, 1, "r1a"),
               self.post(unit, "List the details: name them in one sentence", 1, 2, "r1b")]
        self.assertEqual(self.status(unit), [{"unit": unit, "chosen": False, "comments": []}])
        ann = Client(self.base)
        ann.login("Ann Lee")
        _, record, _ = ann.call("/api/p/demo/angles/{}/choose".format(unit), {"id": ids[1]})
        self.assertEqual(record["proposals"][1]["ref"], "r1b")
        row = self.status(unit)[0]
        # the fields the engine's CHOICES schema requires, and how applyChoices matches its angle
        self.assertEqual({k: row[k] for k in ("unit", "chosen", "proposal", "proposed_by", "edited", "ref", "round", "comments")},
                         {"unit": unit, "chosen": True, "proposal": ids[1], "proposed_by": "Claude", "edited": False,
                          "ref": "r1b", "round": 1, "comments": []})
        self.assertEqual(row["statement"], "List the details: name them in one sentence")
        self.assertEqual(row["chosen_by"], "Ann Lee")
        # an edit by the reviewer makes it the user's own angle for the engine
        ann.call("/api/p/demo/angles/{}/edit".format(unit), {"id": ids[1], "statement": "List the two details"})
        row = self.status(unit)[0]
        self.assertEqual((row["edited"], row["statement"]), (True, "List the two details"))

    def test_comments_on_a_goal_node_come_back_without_claude_messages(self):
        unit = goals.unit("demo", "s.g3")
        self.post(unit, "Close with a summary", 1, 1, "A1")
        ann = Client(self.base)
        ann.login("Ann Lee")
        status, thread, _ = ann.call("/api/p/demo/comments", {"anchor": {"type": "goal", "doc": "demo", "node": "s.g3"},
                                                              "text": "like A1 but end on the formula"})
        self.assertEqual(status, 200)
        st = store.Store(self.data, "demo")
        st.reply(thread["id"], store.CLAUDE, "Noted.")
        st.reply(thread["id"], "Bob", "and keep it short")
        other = ann.call("/api/p/demo/comments", {"anchor": {"type": "goal", "doc": "demo", "node": "s.g1"}, "text": "elsewhere"})[1]
        rows = self.status(unit, goals.unit("demo", "s.g1"))
        self.assertEqual(rows[0]["comments"], [{"id": thread["id"], "author": "Ann Lee",
                                                "text": "like A1 but end on the formula\n\nand keep it short"}])
        self.assertEqual([c["id"] for c in rows[1]["comments"]], [other["id"]])
        st.set_status(thread["id"], "Ann Lee", "resolved")
        self.assertEqual(self.status(unit)[0]["comments"], [])
        code, out = run_cli("--data", self.data, "comments", "list", "demo")
        self.assertIn("goal demo:s.g3", out)

    def test_goal_trees_and_goal_anchors_over_http(self):
        ann = Client(self.base)
        ann.login("Ann Lee")
        status, trees, _ = ann.call("/api/p/demo/goals")
        self.assertEqual(status, 200)
        self.assertEqual(trees["docs"][0]["nodes"]["s.g1"]["source"]["line"], 3)
        status, _, _ = ann.call("/api/p/demo/comments", {"anchor": {"type": "goal", "doc": "../x", "node": "s"}, "text": "x"})
        self.assertEqual(status, 400)
        self.assertEqual(Client(self.base).call("/api/p/demo/goals")[0], 401)

    def test_bad_round_or_rank_is_refused(self):
        code, _ = run_cli("--data", self.data, "angles", "add", "demo", "goal:demo:s", "x", "--rank", "0")
        self.assertEqual(code, 1)
        with self.assertRaises(store.StoreError):
            store.Store(self.data, "demo").propose_angle("goal:demo:s", "Claude", "x", round="two")


if __name__ == "__main__":
    unittest.main()
