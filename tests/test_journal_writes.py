"""Every write the desk makes to a source file records its exact edit operations (journal.py)."""
import os
import shlex
import subprocess
import sys
import tempfile
import unittest

from reviewdesk import anchor, diff, journal, merge, planmarks, repo, source
from tests import helpers
from tests.test_commit import PATH, SourceCase


def blob(text):
    return anchor.text_id(text)


class MergeOpsTest(unittest.TestCase):
    def check(self, base, mine, theirs):
        got = merge.merge(base, mine, theirs)
        self.assertEqual(journal.apply_ops(theirs, got["ops"]), got["written"])
        return got

    def test_ops_turn_the_disk_into_what_is_written(self):
        base = "a\n\nb\n\nc\n"
        got = self.check(base, "a\n\nB\n\nc\n", "A\n\nb\n\nc\n")
        self.assertEqual(got["written"], "A\n\nB\n\nc\n")
        self.assertEqual(got["ops"], [[3, 1, "B"]])
        self.assertEqual(self.check(base, base, "A\n\nb\n\nc\n")["ops"], [])
        self.assertEqual(self.check(base, "a\n\nb\n\nc\n\nd\n", "a\n\nb\n\nc\n\ne\n")["ops"][0][1], 0)  # both add: an insertion
        self.check(base, "a\n\nX\n\nc\n", "a\n\nY\n\nc\n")                                    # a conflict: the disk's kept


class HunkOpsTest(unittest.TestCase):
    def test_ops_are_the_edits_of_the_hunks(self):
        head, work = "a\nb\nc\nd\n", "A\nb\nc\nD\n"
        for hunks in (diff.hunks(head, work), diff.hunks(head, work)[:1]):
            text, ops = diff.apply_hunks_ops(head, work, hunks)
            self.assertEqual(journal.apply_ops(head, ops), text)
        self.assertEqual(diff.apply_hunks_ops(head, work, diff.hunks(head, work))[1], [[0, 2, "A\n"], [6, 2, "D\n"]])
        text, ops = diff.apply_hunks_ops("a\nb", "a\nb\nc\n", diff.hunks("a\nb", "a\nb\nc\n"))   # a last line gains "\n"
        self.assertEqual(journal.apply_ops("a\nb", ops), text)

    def test_marker_op(self):
        text = "x\n\ny\n"
        op = planmarks.marker_op(text, 3, "n-p1")
        self.assertEqual(journal.apply_ops(text, [op]), planmarks.insert_marker(text, 3, "n-p1"))
        self.assertEqual(op, [3, 0, "% plan: n-p1\n"])


class SourceWritesTest(SourceCase):
    def entries(self):
        return journal.Journal(self.data, "demo").entries(PATH)

    def read(self):
        with open(self.file, encoding="utf-8") as handle:
            return handle.read()

    def save(self, text, steps, sha=None):
        sha = sha or self.client.call("/api/p/demo/file?path=" + PATH)[1]["sha"]
        return self.client.call("/api/p/demo/file", {"path": PATH, "text": text, "base_sha": sha, "steps": steps})

    def test_editor_save_records_each_step(self):
        before = self.read()
        new = "% top\n" + before.replace("Third.", "Third!")
        i = before.index("Third.") + len("% top\n")
        status, out, _ = self.save(new, [[[0, 0, "% top\n"]], [[i + 5, 1, "!"]]])
        self.assertEqual(status, 200, out)
        got = self.entries()
        self.assertEqual([e["by"]["kind"] for e in got], ["editor", "editor"])
        self.assertEqual(got[0]["before"], blob(before))
        self.assertEqual(got[0]["ops"], [[0, 0, "% top\n"]])
        self.assertEqual(got[0]["after"], got[1]["before"])
        self.assertEqual(got[1]["after"], blob(new))
        self.assertEqual(self.read(), new)

    def test_steps_that_do_not_make_the_text_refuse_the_save(self):
        before = self.read()
        for steps in (None, [], [[[0, 0, "% other\n"]]], [[[999999, 0, "x"]]]):
            status, out, _ = self.save("% top\n" + before, steps)
            self.assertEqual(status, 409, (steps, out))
            self.assertEqual(self.read(), before)
        self.assertEqual(self.entries(), [])

    def test_a_break_save_records_the_diff_as_external_and_places_comments(self):
        from reviewdesk import store
        before = self.read()
        st = store.Store(self.data, "demo")
        st.put_blob(before)
        i = before.index("Third.")
        t = st.add_thread("Ann", anchor.make(before, PATH, before[:i].count("\n") + 1, before[:i].count("\n") + 1,
                                             "Third.", ch=0), "hi")
        sha = self.client.call("/api/p/demo/file?path=" + PATH)[1]["sha"]
        new = "% top\n" + before
        status, out, _ = self.client.call("/api/p/demo/file", {"path": PATH, "text": new, "base_sha": sha,
                                                              "steps": [], "break": True})
        self.assertEqual(status, 200, out)
        self.assertEqual(self.read(), new)
        got = self.entries()
        self.assertEqual([(e["before"], e["after"], e["by"]) for e in got],
                         [(blob(before), blob(new), {"kind": "external"})])
        self.assertEqual(got[0]["ops"], [[0, 0, "% top\n"]])
        self.assertEqual(st.place(t, new)["status"], "moved")

    def test_offsets_are_utf16_units(self):
        before = self.read()
        self.assertEqual(self.save("\U0001F600" + before, [[[0, 0, "\U0001F600"]]])[0], 200)
        new = "\U0001F600" + before + "!"
        # after the emoji, offset 2 + len(before) in UTF-16, len(before) + 1 in characters
        self.assertEqual(self.save(new, [[[len(before) + 2, 0, "!"]]])[0], 200)
        self.assertEqual(self.entries()[1]["ops"], [[len(before) + 1, 0, "!"]])
        self.assertEqual(self.save("x" + new, [[[1, 0, "x"]]])[0], 409)    # offset 1 is inside the pair: refused
        self.assertEqual(self.read(), new)

    def test_merged_save_records_what_the_merge_applied_to_the_disk(self):
        base = self.read()
        sha = self.client.call("/api/p/demo/file?path=" + PATH)[1]["sha"]
        disk = base.replace("Third.", "Third, on disk.")
        helpers.write(self.file, disk)
        mine = base.replace("First paragraph, edited.", "First paragraph, mine.")
        j = base.index("edited.")
        status, out, _ = self.client.call("/api/p/demo/file", {
            "path": PATH, "text": mine, "base_sha": sha, "base": base, "steps": [[[j, 7, "mine."]]]})
        self.assertEqual(status, 200, out)
        written = self.read()
        self.assertIn("mine.", written)
        self.assertIn("on disk.", written)
        got = self.entries()
        self.assertEqual(len(got), 2)               # the unseen disk write, then the save merged onto it
        self.assertEqual((got[0]["before"], got[0]["after"], got[0]["by"]["kind"]),
                         (blob(base), blob(disk), "external"))
        self.assertEqual((got[1]["before"], got[1]["after"], got[1]["by"]["kind"]),
                         (blob(disk), blob(written), "editor"))
        self.assertEqual(journal.apply_ops(disk, got[1]["ops"]), written)

    def test_discard_records_its_ops_as_the_desk(self):
        body = self.hunks()
        before = self.read()
        status, out, _ = self.client.call("/api/p/demo/discard", {"path": PATH, "hunk": body["hunks"][0],
                                                                  "sha": body["sha"]})
        self.assertEqual(status, 200, out)
        got = self.entries()
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["before"], got[0]["after"], got[0]["by"]["kind"]),
                         (blob(before), blob(self.read()), "desk"))
        self.assertEqual(journal.apply_ops(before, got[0]["ops"]), self.read())
        body = self.hunks()
        status, out, _ = self.client.call("/api/p/demo/discard", {"path": PATH, "all": True, "sha": body["sha"]})
        self.assertEqual(status, 200, out)
        last = self.entries()[-1]
        self.assertEqual(last["after"], blob(self.read()))
        self.assertEqual(last["by"]["kind"], "desk")
        self.assertEqual(self.read(), helpers.INTRO)


class ForProjectTest(unittest.TestCase):
    def test_a_source_of_the_project_journals_its_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            src = source.Source.for_project(project["latex_root"], data, "demo")
            text, sha = src.read("sec/intro.tex")
            src.save("sec/intro.tex", "Z" + text.decode(), sha, steps=[[[0, 0, "Z"]]])
            got = journal.Journal(data, "demo").entries("sec/intro.tex")
            self.assertEqual((got[0]["ops"], got[0]["by"]), ([[0, 0, "Z"]], {"kind": "desk"}))


class SourceDirectTest(unittest.TestCase):
    def test_no_journal_no_steps_needed(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            src = source.Source.at(project["latex_root"])
            text, sha = src.read("sec/intro.tex")
            self.assertTrue(src.save("sec/intro.tex", text.decode() + "x", sha)["changed"])
            src.journal = journal.Journal(data, "demo")
            sha = src.read("sec/intro.tex")[1]
            with self.assertRaises(repo.Conflict):
                src.save("sec/intro.tex", "y", sha)
            self.assertTrue(src.save("sec/intro.tex", "y", sha, steps=[[[0, len(text) + 1, "y"]]])["changed"])
            self.assertEqual(src.journal.entries("sec/intro.tex")[0]["by"], {"kind": "desk"})


class EditCommandTest(unittest.TestCase):
    def test_edit_applies_exact_ops_and_journals_them(self):
        import contextlib
        import io
        import json
        from reviewdesk import cli
        with tempfile.TemporaryDirectory() as tmp:
            project, data, top = helpers.make_project(tmp)
            cfg = helpers.make_config(tmp, {"demo": {k: v for k, v in project.items() if k != "id"}}, data)
            file = "sec/intro.tex"
            full = project["latex_root"] + "/" + file
            before = open(full, encoding="utf-8").read()

            def run(ops, *extra):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                    code = cli.main(["--config", cfg.path, "edit", "demo", file, "--ops", json.dumps(ops)] + list(extra))
                return code, buf.getvalue()

            code, out = run([[0, 0, "X"]], "--thread", "t1")
            self.assertEqual(code, 0)
            self.assertEqual(open(full, encoding="utf-8").read(), "X" + before)
            entry = journal.Journal(data, "demo").entries(file)[-1]
            self.assertEqual((entry["before"], entry["after"], entry["ops"]), (blob(before), blob("X" + before), [[0, 0, "X"]]))
            self.assertEqual(entry["by"], {"kind": "session", "thread": "t1"})
            self.assertEqual(json.loads(out)["sha"], blob("X" + before))
            self.assertEqual(run([[0, 0, "Y"]], "--base", blob(before))[0], 1)       # not the blob now
            self.assertEqual(run([[10 ** 6, 0, "Y"]])[0], 1)                         # out of range
            self.assertEqual(open(full, encoding="utf-8").read(), "X" + before)
            self.assertEqual(len(journal.Journal(data, "demo").entries(file)), 1)


if __name__ == "__main__":
    unittest.main()


WFSTORE = os.path.expanduser("~/.claude/skills/orchestrator/workflows/wfstore.py")


@unittest.skipUnless(os.path.isfile(WFSTORE), "the writing-loop engine is not installed")
class WfstoreInsertTest(SourceCase):
    """wfstore.py insert hands its exact ops to WFSTORE_EDIT_CMD (the desk's edit command), which journals them."""

    def insert(self, env=None):
        full = dict(os.environ, **(env or {}))
        full.pop("WFSTORE_EDIT_CMD", None) if env is None else None
        return subprocess.run([sys.executable, WFSTORE, "insert", self.file, "--line", "Inserted line."],
                              env=full, capture_output=True, text=True)

    def test_edit_command_journals_the_insert(self):
        before = open(self.file, encoding="utf-8").read()
        cmd = " ".join(shlex.quote(a) for a in [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "review-desk"),
                                                "--config", self.cfg.path, "edit", "demo", "--ops", "-", "--thread", "t1"])
        done = self.insert({"WFSTORE_EDIT_CMD": cmd})
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        after = open(self.file, encoding="utf-8").read()
        self.assertIn("Inserted line.", after)
        got = journal.Journal(self.data, "demo").entries(PATH)
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["before"], got[0]["after"], got[0]["by"]), (blob(before), blob(after), {"kind": "session", "thread": "t1"}))
        self.assertEqual(journal.apply_ops(before, got[0]["ops"]), after)

    def test_recorded_offset_is_the_real_insertion_point_when_text_repeats(self):
        before = "x\n\n\nInserted line.\n"
        with open(self.file, "w", encoding="utf-8") as handle:
            handle.write(before)
        cmd = " ".join(shlex.quote(a) for a in [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "review-desk"),
                                                "--config", self.cfg.path, "edit", "demo", "--ops", "-", "--thread", "t1"])
        done = self.insert({"WFSTORE_EDIT_CMD": cmd})
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        got = journal.Journal(self.data, "demo").entries(PATH)
        self.assertEqual(got[0]["ops"], [[len(before), 0, "\nInserted line.\n"]])

    def test_failing_command_fails_the_insert(self):
        before = open(self.file, encoding="utf-8").read()
        done = self.insert({"WFSTORE_EDIT_CMD": "false"})
        self.assertEqual(done.returncode, 1)
        self.assertIn("WFSTORE_EDIT_CMD failed", done.stdout)
        self.assertEqual(open(self.file, encoding="utf-8").read(), before)

    def test_without_the_variable_it_writes_directly(self):
        done = self.insert()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Inserted line.", open(self.file, encoding="utf-8").read())
        self.assertEqual(journal.Journal(self.data, "demo").entries(PATH), [])
