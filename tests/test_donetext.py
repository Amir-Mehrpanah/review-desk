"""Done paragraphs (donetext.py): a change on disk sends a done node to trial; a desk save
keeps it done and refreshes its fingerprint; unchanged stays done; other statuses are
untouched; a done node without a fingerprint gets one."""
import os
import shutil
import tempfile
import unittest

from reviewdesk import donetext, plantree

CH = "\n".join([
    "\\section{Intro}\\label{sec:intro}",
    "% plan: c-p1",
    "First paragraph.",
    "",
    "% plan: c-p2",
    "Second paragraph.",
    "",
    "% plan: c-p3",
    "Third paragraph.",
    "",
])


def plan_file(node_id, parent, status, extra=()):
    head = ["---", "plan: " + node_id, "project: t"] + (["parent: " + parent] if parent else []) + [
        "status: " + status, "title: " + node_id] + list(extra) + ["---", "", "# " + node_id, ""]
    return "\n".join(head)


class DoneTextFixture:
    """The shared setup: a tex dir with one chapter of marked paragraphs, a plan dir, a data dir."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.tex = os.path.join(self.tmp, "tex")
        self.plans = os.path.join(self.tmp, "plans")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.tex)
        os.makedirs(self.plans)
        self.write(CH)
        files = {
            "00-doc": plan_file("00-doc", None, "live"),
            "c": plan_file("c", "00-doc", "trial"),
            "c-p1": plan_file("c-p1", "c", "done", ["place: marker"]),
            "c-p2": plan_file("c-p2", "c", "done", ["place: marker"]),
            "c-p3": plan_file("c-p3", "c", "trial", ["place: marker"]),
        }
        for node_id, text in files.items():
            with open(os.path.join(self.plans, node_id + ".md"), "w") as handle:
                handle.write(text)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def write(self, text):
        with open(os.path.join(self.tex, "ch.tex"), "w") as handle:
            handle.write(text)

    def read(self, name):
        try:
            with open(os.path.join(self.tex, name)) as handle:
                return handle.read()
        except FileNotFoundError:
            return None

    def statuses(self):
        return {i: n["status"] for i, n in plantree.load(self.plans)["nodes"].items()}

    def check(self):
        return donetext.check(self.data, "t", self.plans, ["ch.tex"], self.read)


class DoneTextTest(DoneTextFixture, unittest.TestCase):
    def test_done_node_without_fingerprint_gets_one_and_unchanged_stays_done(self):
        self.assertEqual(self.check(), [])
        store = donetext.load(self.data, "t")
        self.assertEqual(sorted(store), ["c-p1", "c-p2"])
        self.assertEqual(store["c-p1"], donetext.fingerprint("First paragraph."))
        self.assertEqual(self.check(), [])
        self.assertEqual(self.statuses()["c-p1"], "done")
        self.assertEqual(self.statuses()["c-p2"], "done")

    def test_disk_change_sends_done_to_trial(self):
        self.check()
        self.write(CH.replace("First paragraph.", "First paragraph, rewritten by an agent."))
        self.assertEqual(self.check(), ["c-p1"])
        self.assertEqual(self.statuses()["c-p1"], "trial")
        self.assertEqual(self.statuses()["c-p2"], "done")
        self.assertNotIn("c-p1", donetext.load(self.data, "t"))

    def test_trailing_whitespace_is_no_change(self):
        self.check()
        self.write(CH.replace("First paragraph.", "First paragraph.   "))
        self.assertEqual(self.check(), [])
        self.assertEqual(self.statuses()["c-p1"], "done")

    def test_desk_save_keeps_done_and_refreshes(self):
        self.check()
        new = CH.replace("Second paragraph.", "Second paragraph, by the reviewer.")
        self.write(new)
        got = donetext.refresh_on_desk_save(self.data, "t", "ch.tex", CH, new, self.statuses())
        self.assertEqual(got, ["c-p2"])
        self.assertEqual(donetext.load(self.data, "t")["c-p2"],
                         donetext.fingerprint("Second paragraph, by the reviewer."))
        self.assertEqual(self.check(), [])
        self.assertEqual(self.statuses()["c-p2"], "done")

    def test_desk_save_over_an_agent_change_does_not_hide_it(self):
        self.check()
        agent = CH.replace("Second paragraph.", "Second paragraph, by an agent.")
        new = agent.replace("by an agent", "by an agent and the reviewer")
        self.write(new)
        self.assertEqual(donetext.refresh_on_desk_save(self.data, "t", "ch.tex", agent, new, self.statuses()), [])
        self.assertEqual(self.check(), ["c-p2"])
        self.assertEqual(self.statuses()["c-p2"], "trial")

    def test_non_done_untouched(self):
        self.check()
        self.write(CH.replace("Third paragraph.", "Third paragraph, changed."))
        self.assertEqual(self.check(), [])
        self.assertEqual(self.statuses()["c-p3"], "trial")
        self.assertNotIn("c-p3", donetext.load(self.data, "t"))

    def test_record_sets_the_fingerprint(self):
        donetext.record(self.data, "t", "c-p1", "Other text.")
        self.assertEqual(donetext.load(self.data, "t")["c-p1"], donetext.fingerprint("Other text."))
        self.assertEqual(self.check(), ["c-p1"])


if __name__ == "__main__":
    unittest.main()
