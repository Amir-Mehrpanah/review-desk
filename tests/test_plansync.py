"""Plan sync (plansync.py): a new heading, a new paragraph, a split, a move, a
merge, a delete and two markers on one paragraph, each brought into the plan
tree; a dry run that writes nothing; a second run with nothing to do."""
import json
import os
import shutil
import tempfile
import unittest

from reviewdesk import plansync, plantree

MAIN = "\\documentclass{article}\n\\begin{document}\n\\input{ch}\n\\end{document}\n"
CH = "\n".join([
    "\\section{Intro}\\label{sec:intro}",
    "% plan: c-p1",
    "First paragraph.",
    "",
    "Second paragraph.",
    "",
    "\\subsection{Scope}",
    "\\label{sec:scope}",
    "% plan: c-p2",
    "Third paragraph.",
    "",
])


def plan_file(node_id, parent, status="trial", extra=(), body=""):
    head = ["---", "plan: " + node_id, "project: t"] + (["parent: " + parent] if parent else []) + [
        "status: " + status, "title: " + node_id] + list(extra) + ["---", "", "# " + node_id, "", body, ""]
    return "\n".join(head)


class PlanSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.tex = os.path.join(self.tmp, "tex")
        self.plans = os.path.join(self.tmp, "plans")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.tex)
        os.makedirs(self.plans)
        self.write("main.tex", MAIN)
        self.write("ch.tex", CH)
        files = {
            "00-doc": plan_file("00-doc", None, "live"),
            "c": plan_file("c", "00-doc", "trial", body="**Source:** `ch.tex`, label `sec:intro`."),
            "c-p1": plan_file("c-p1", "c", "done", ["place: marker"]),
            "c-p2": plan_file("c-p2", "c", "trial", ["place: marker"]),
            "c-task": plan_file("c-task", "c", "backlog", ["place: marker"]),   # not written yet: kept
        }
        for node_id, text in files.items():
            with open(os.path.join(self.plans, node_id + ".md"), "w") as handle:
                handle.write(text)
        with open(os.path.join(self.plans, "c-p2.goal.json"), "w") as handle:
            json.dump({"status": "written"}, handle)
        self.entry = {"id": "t", "latex_root": self.tex, "main": "main.tex", "plan_dir": self.plans, "plan_sync": {}}

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def write(self, name, text):
        with open(os.path.join(self.tex, name), "w") as handle:
            handle.write(text)

    def read(self, name):
        with open(os.path.join(self.tex, name)) as handle:
            return handle.read()

    def nodes(self):
        return plantree.load(self.plans)["nodes"]

    def sync(self, **kw):
        return plansync.run(self.entry, self.data, **kw)

    def test_dry_run_writes_nothing_and_lists_the_changes(self):
        before = sorted(os.listdir(self.plans)), self.read("ch.tex")
        got = self.sync(dry_run=True)
        self.assertEqual((sorted(os.listdir(self.plans)), self.read("ch.tex")), before)
        self.assertFalse(os.path.exists(plansync.status_path(self.data, "t")))
        self.assertEqual(got["changes"], self.sync()["changes"])   # the same list, then made
        self.assertEqual(len(got["changes"]), 4, got)   # c-s1, c-p3, c-p2 moved, c-s1 rolled up to trial

    def test_edit_text_states_the_marker_edits_exactly(self):
        text = "a\r\nb\nc\nd"
        ops = [("insert", 2, "x-p1"), ("delete", 3, "c-p1"), ("delete", 4, "d-p1"), ("insert", 1, "y-p1")]
        new, steps = plansync.edit_text(text, ops)
        self.assertEqual(new, "% plan: y-p1\r\na\r\n% plan: x-p1\nb")
        self.assertEqual(steps, [[0, 0, "% plan: y-p1\r\n"], [3, 0, "% plan: x-p1\n"], [4, 2, ""], [6, 2, ""]])
        out = text
        for start, length, repl in reversed(steps):
            out = out[:start] + repl + out[start + length:]
        self.assertEqual(out, new)
        self.assertEqual([s[2] for s in steps if s[1] == 0], ["% plan: y-p1\r\n", "% plan: x-p1\n"])
        self.assertEqual(plansync.edit_text("only", [("delete", 1, "i")]), ("", [[0, 4, ""]]))

    def test_the_sync_write_is_journaled_with_exact_ops(self):
        from reviewdesk import anchor, journal
        before = self.read("ch.tex")
        self.sync()
        after = self.read("ch.tex")
        got = journal.Journal(self.data, "t").entries("ch.tex")
        self.assertTrue(got)
        self.assertEqual([e["by"]["kind"] for e in got], ["desk"] * len(got))
        self.assertEqual((got[0]["before"], got[-1]["after"]), (anchor.text_id(before), anchor.text_id(after)))
        text = before
        for entry in got:
            text = journal.apply_ops(text, entry["ops"])
        self.assertEqual(text, after)

    def test_new_heading_new_paragraph_and_move(self):
        got = self.sync()
        nodes = self.nodes()
        # the subsection without a node: c-s1 under c, placed by its label
        self.assertEqual(nodes["c-s1"]["parent"], "c")
        self.assertEqual(nodes["c-s1"]["source"], {"file": "ch.tex", "label": "sec:scope"})
        self.assertEqual(nodes["c-s1"]["status"], "trial")   # made draft, rolled up: its child c-p2 is trial
        # the paragraph without a marker: c-p3 and its marker above it
        self.assertEqual(nodes["c-p3"]["parent"], "c")
        self.assertIn("% plan: c-p3\nSecond paragraph.", self.read("ch.tex"))
        # the paragraph under the subsection moves there, its status kept
        self.assertEqual(nodes["c-p2"]["parent"], "c-s1")
        self.assertEqual(nodes["c-p2"]["status"], "trial")
        self.assertEqual(nodes["c-task"]["status"], "backlog")   # a backlog node without a marker stays
        self.assertEqual(self.sync()["changes"], [], "a second run has nothing to do")
        last = plansync.status(self.entry, self.data)
        self.assertEqual((last["state"], last["changes"]), ("ok", []))
        self.assertEqual(len(got["changes"]), 4)

    def test_split_merge_delete_and_two_markers(self):
        self.sync()
        text = self.read("ch.tex")
        # split: the third paragraph in two; merge: the first two in one; delete: none here yet
        text = text.replace("Third paragraph.", "Third paragraph,\n\nits second half.")
        text = text.replace("First paragraph.\n\n% plan: c-p3\n", "First paragraph.\n% plan: c-p3\n")
        self.write("ch.tex", text)
        got = self.sync()
        nodes = self.nodes()
        self.assertEqual(nodes["c-s1-p1"]["parent"], "c-s1")            # the split's second half
        self.assertIn("% plan: c-s1-p1\nits second half.", self.read("ch.tex"))
        self.assertNotIn("c-p3", nodes)                                  # the merged-away paragraph's node
        self.assertNotIn("% plan: c-p3", self.read("ch.tex"))
        archive = os.path.join(self.plans, ".archive")
        with open(os.path.join(archive, "c-p3.md")) as handle:
            fields = plantree.split_front_matter(handle.read())[0]
        self.assertEqual((fields["status"], fields["archived_status"]), ("stale", "draft"))
        self.assertTrue(any("c-p3 archived" in c for c in got["changes"]), got)
        # delete: the paragraph of c-p2 (it has goal data); two markers: c-p1's paragraph gets a second one
        text = self.read("ch.tex").replace("% plan: c-p2\nThird paragraph,\n", "")
        text = text.replace("% plan: c-p1\n", "% plan: c-p1\n% plan: c-extra\n")
        self.write("ch.tex", text)
        with open(os.path.join(self.plans, "c-extra.md"), "w") as handle:
            handle.write(plan_file("c-extra", "c", "trial", ["place: marker"]))
        got = self.sync()
        nodes = self.nodes()
        self.assertNotIn("c-p2", nodes)
        self.assertTrue(os.path.isfile(os.path.join(archive, "c-p2.md")))
        self.assertTrue(os.path.isfile(os.path.join(archive, "c-p2.goal.json")))   # nothing deleted
        self.assertNotIn("c-extra", nodes)
        self.assertNotIn("% plan: c-extra", self.read("ch.tex"))
        self.assertEqual(nodes["c-p1"]["status"], "done")
        self.assertEqual(self.sync()["changes"], [])
        # undo: the deleted paragraph back with its marker takes its node back from the archive
        self.write("ch.tex", self.read("ch.tex").replace("its second half.", "its second half.\n\n% plan: c-p2\nBack.", 1))
        self.sync()
        nodes = self.nodes()
        self.assertEqual((nodes["c-p2"]["parent"], nodes["c-p2"]["status"]), ("c-s1", "trial"))
        self.assertTrue(os.path.isfile(os.path.join(self.plans, "c-p2.goal.json")))

    def test_heading_without_label_and_a_moved_label(self):
        self.write("ch.tex", CH + "\n\\subsection{Limits}\nFourth.\n")
        self.sync()
        nodes = self.nodes()
        self.assertEqual(nodes["c-s2"]["title"], "Limits")
        self.assertEqual(nodes["c-s2"]["place"], "heading")
        placed = plantree.resolve_sources(plantree.load(self.plans), lambda n: self.read(n) if os.path.isfile(
            os.path.join(self.tex, n)) else None, files=["main.tex", "ch.tex"], main="main.tex")["nodes"]
        self.assertEqual(placed["c-s2"]["source"]["how"], "heading")
        self.assertEqual(placed["c-s2-p1"]["parent"], "c-s2")
        # the heading gone: its node archived once its paragraph's node has moved away with it... both go
        self.write("ch.tex", CH)
        got = self.sync()
        self.assertNotIn("c-s2", self.nodes(), got)

    def test_a_heading_takes_the_one_parent_of_its_paragraphs(self):
        # a node placed at no heading whose paragraphs are all in one section: that section's node, not a new one
        with open(os.path.join(self.plans, "c-x.md"), "w") as handle:
            handle.write(plan_file("c-x", "00-doc", "done"))
        with open(os.path.join(self.plans, "c-x-p1.md"), "w") as handle:
            handle.write(plan_file("c-x-p1", "c-x", "done", ["place: marker"]))
        self.write("ch.tex", CH + "\n\\section{Other}\n% plan: c-x-p1\nFifth.\n\nSixth.\n")
        got = self.sync()
        nodes = self.nodes()
        self.assertEqual(nodes["c-x-p1"]["parent"], "c-x")
        self.assertEqual(nodes["c-x-p2"]["parent"], "c-x")      # the unmarked paragraph goes there too
        self.assertFalse(any("Other" in c for c in got["changes"]), got)

    def test_a_new_section_whose_paragraphs_are_all_done_is_done(self):
        with open(os.path.join(self.plans, "c-p2.md"), "w") as handle:
            handle.write(plan_file("c-p2", "c", "done", ["place: marker"]))
        dry = self.sync(dry_run=True)["changes"]
        self.assertIn("c-s1: status draft -> done (roll-up of its children)", dry)
        self.assertEqual(self.sync()["changes"], dry)
        self.assertEqual(self.nodes()["c-s1"]["status"], "done")
        self.assertEqual(self.sync()["changes"], [])

    def test_archiving_the_last_trial_child_makes_the_parent_done(self):
        with open(os.path.join(self.plans, "c-task.md"), "w") as handle:
            handle.write(plan_file("c-task", "c", "done"))       # placed by no marker: stays
        self.write("ch.tex", "\\section{Intro}\\label{sec:intro}\n% plan: c-p1\nFirst paragraph.\n")
        got = self.sync()["changes"]
        self.assertIn("c-p2 archived, status stale (its marker is gone)", got)
        self.assertIn("c: status trial -> done (roll-up of its children)", got)
        nodes = self.nodes()
        self.assertNotIn("c-p2", nodes)                          # the trial child archived
        self.assertEqual(nodes["c"]["status"], "done")
        self.assertEqual(self.sync()["changes"], [])

    def test_settings(self):
        self.assertIsNone(plansync.settings({}))
        self.assertEqual(plansync.settings({}, required=False)["removed_status"], "stale")
        with self.assertRaises(plansync.PlanSyncError):
            plansync.settings({"plan_sync": {"removed_status": "dropped"}})
        with self.assertRaises(plansync.PlanSyncError):
            plansync.settings({"plan_sync": {"level": ["section"]}})
        with self.assertRaises(plansync.PlanSyncError):
            plansync.run(dict(self.entry, plan_sync=None), self.data)
        self.assertIsNone(plansync.status(dict(self.entry, plan_sync=None), self.data))
        self.assertEqual(plansync.status(self.entry, self.data)["state"], "never")

    def test_excluded_files_are_left_alone(self):
        self.entry["plan_sync"] = {"exclude": ["ch.tex"]}
        self.assertEqual(self.sync()["changes"], [])
        self.assertEqual(self.read("ch.tex"), CH)


if __name__ == "__main__":
    unittest.main()
