import io
import json
import os
import shutil
import tempfile
import unittest

from reviewdesk import anchor, hooks, journal


class HooksTest(unittest.TestCase):
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d)
        self.root = os.path.join(self.d, "tex")
        os.makedirs(self.root)
        self.file = os.path.join(self.root, "a.tex")
        self.env = {"REVIEW_DESK_DATA": os.path.join(self.d, "data"), "REVIEW_DESK_PROJECT": "p",
                    "REVIEW_DESK_ROOT": self.root, "REVIEW_DESK_THREAD": "t1"}

    def write(self, text):
        with open(self.file, "w") as h:
            h.write(text)

    def run_hook(self, which, **data):
        out = io.StringIO()
        import contextlib
        with contextlib.redirect_stdout(out):
            hooks.main([which], io.StringIO(json.dumps(dict(data, cwd=self.d))), self.env)
        return json.loads(out.getvalue()) if out.getvalue() else None

    def denied(self, **data):
        out = self.run_hook("pre", **data)
        return bool(out and out["hookSpecificOutput"]["permissionDecision"] == "deny")

    def test_write_existing_denied_new_allowed(self):
        self.write("x")
        self.assertTrue(self.denied(tool_name="Write", tool_input={"file_path": self.file}))
        self.assertFalse(self.denied(tool_name="Write", tool_input={"file_path": self.file + "2"}))
        self.assertFalse(self.denied(tool_name="Write", tool_input={"file_path": "/tmp/zz-none"}))

    def test_bash(self):
        for cmd in ("sed -i s/a/b/ {f}", "echo hi > {f}", "cat x >> {f}", "tee {f} < x", "mv x {f}",
                    "rm {f}", "python3 -c \"open('{f}','w').write('x')\"", "perl -pi -e s/a/b/ {f}",
                    "sed -i s/a/b/ tex/a.tex"):
            self.assertTrue(self.denied(tool_name="Bash", tool_input={"command": cmd.format(f=self.file)}), cmd)
        for cmd in ("cat {f}", "grep x {f} 2>&1", "sed -n 1p {f} > /dev/null", "echo hi > /tmp/o", "ls {f}"):
            self.assertFalse(self.denied(tool_name="Bash", tool_input={"command": cmd.format(f=self.file)}), cmd)

    def test_read_allowed(self):
        self.assertFalse(self.denied(tool_name="Read", tool_input={"file_path": self.file}))

    def edit(self, tool, args, new_text, uid="u1"):
        self.run_hook("pre", tool_name=tool, tool_input=args, tool_use_id=uid)
        self.write(new_text)
        self.run_hook("post", tool_name=tool, tool_input=args, tool_use_id=uid)
        return journal.Journal(self.env["REVIEW_DESK_DATA"], "p").entries("a.tex")

    def test_edit_recorded(self):
        self.write("one two one")
        args = {"file_path": self.file, "old_string": "two", "new_string": "2!"}
        entries = self.edit("Edit", args, "one 2! one")
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e["ops"], [[4, 3, "2!"]])
        self.assertEqual(e["by"], {"kind": "session", "thread": "t1"})
        self.assertEqual((e["before"], e["after"]), (anchor.text_id("one two one"), anchor.text_id("one 2! one")))

    def test_replace_all_and_multiedit(self):
        self.write("ab ab")
        args = {"file_path": self.file, "old_string": "ab", "new_string": "c", "replace_all": True}
        e = self.edit("Edit", args, "c c")[0]
        self.assertEqual(e["ops"], [[0, 2, "c"], [3, 2, "c"]])
        self.write("x y")
        args = {"file_path": self.file, "edits": [{"old_string": "x", "new_string": "yy"},
                                                  {"old_string": "yy y", "new_string": "z"}]}
        entries = self.edit("MultiEdit", args, "z", "u2")
        self.assertEqual(entries[1]["by"], {"kind": "external"})        # "c c" -> "x y", unseen
        self.assertEqual([e["ops"] for e in entries[2:]], [[[0, 1, "yy"]], [[0, 4, "z"]]])

    def test_mismatch_records_the_diff_as_external(self):
        self.write("one two")
        args = {"file_path": self.file, "old_string": "two", "new_string": "2"}
        got = self.edit("Edit", args, "other text")
        self.assertEqual([e["by"] for e in got], [{"kind": "external"}])
        self.assertEqual(journal.apply_ops("one two", got[0]["ops"]), "other text")

    def test_two_sessions_stashing_the_same_text_never_journal_backwards(self):
        t0 = "one two three"
        self.write(t0)
        log = journal.Journal(self.env["REVIEW_DESK_DATA"], "p")
        self.edit("Edit", {"file_path": self.file, "old_string": "one", "new_string": "1"}, "1 two three", "seed")
        t0 = "1 two three"
        a = {"file_path": self.file, "old_string": "three", "new_string": "three and ANCHOR"}
        b = {"file_path": self.file, "old_string": "two", "new_string": "2"}
        self.run_hook("pre", tool_name="Edit", tool_input=a, tool_use_id="ua")     # both stash t0
        self.run_hook("pre", tool_name="Edit", tool_input=b, tool_use_id="ub")
        t1 = "1 two three and ANCHOR"
        t2 = "1 2 three and ANCHOR"
        self.write(t1)
        self.run_hook("post", tool_name="Edit", tool_input=a, tool_use_id="ua")
        self.write(t2)                                   # B's edit landed on A's text
        self.run_hook("post", tool_name="Edit", tool_input=b, tool_use_id="ub")
        entries = log.entries("a.tex")
        ids = [anchor.text_id(x) for x in (t0, t1, t2)]
        self.assertEqual(entries[-1]["after"], ids[2])
        pairs = [(e["before"], e["after"]) for e in entries]
        self.assertNotIn((ids[1], ids[0]), pairs)         # no backwards entry
        self.assertEqual(entries[-1]["before"], ids[1])
        chain = log.chain("a.tex", ids[1], ids[2])
        start = t1.index("ANCHOR")
        mapped = journal.map_through(start, start + 6, chain)
        self.assertEqual(t2[mapped[0]:mapped[1]], "ANCHOR")


if __name__ == "__main__":
    unittest.main()
