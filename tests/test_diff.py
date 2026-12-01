import os
import subprocess
import tempfile
import unittest
from unittest import mock

from reviewdesk import diff, repo, server
from tests import helpers
from tests.helpers import Client, git

OLD = "one\ntwo\nthree\nfour\n"


class HunksTest(unittest.TestCase):
    def test_unchanged_text_has_no_hunks(self):
        self.assertEqual(diff.hunks(OLD, OLD), [])

    def test_modified_line(self):
        self.assertEqual(diff.hunks(OLD, "one\nTWO\nthree\nfour\n"),
                         [{"kind": "modified", "start": 2, "count": 1, "old_start": 2, "old": ["two"], "new": ["TWO"],
                           "old_spans": [[[0, 3]]], "new_spans": [[[0, 3]]]}])

    def test_added_lines(self):
        self.assertEqual(diff.hunks(OLD, "one\ntwo\nnew a\nnew b\nthree\nfour\n"),
                         [{"kind": "added", "start": 3, "count": 2, "old_start": 3, "old": [], "new": ["new a", "new b"]}])

    def test_deleted_lines(self):
        self.assertEqual(diff.hunks(OLD, "one\nfour\n"),
                         [{"kind": "deleted", "start": 2, "count": 0, "old_start": 2, "old": ["two", "three"], "new": []}])
        self.assertEqual(diff.hunks(OLD, "one\ntwo\nthree\n")[0]["start"], 4)   # at the end: one past the last line

    def test_several_hunks_in_order(self):
        kinds = [(h["kind"], h["start"]) for h in diff.hunks(OLD, "zero\none\ntwo\nTHREE\n")]
        self.assertEqual(kinds, [("added", 1), ("modified", 4)])

    def test_new_file_is_all_added(self):
        self.assertEqual(diff.hunks(None, "a\nb\n"),
                         [{"kind": "added", "start": 1, "count": 2, "old_start": 1, "old": [], "new": ["a", "b"]}])
        self.assertEqual(diff.hunks(None, ""), [])

    def test_missing_final_newline_counts_no_extra_line(self):
        self.assertEqual(diff.hunks("a\nb", "a\nb\n"), [])


def git_diff_headers(old, new):
    """The @@ headers of `git diff --no-index -U0` of two texts, run directly."""
    with tempfile.TemporaryDirectory() as tmp:
        a, b = os.path.join(tmp, "a"), os.path.join(tmp, "b")
        for path, text in ((a, old), (b, new)):
            with open(path, "w") as handle:
                handle.write(text)
        out = subprocess.run(["git", "diff", "--no-index", "-U0", "--no-color", a, b],
                             stdout=subprocess.PIPE, check=False).stdout.decode()
    return [line.split(" @@")[0] + " @@" for line in out.splitlines() if line.startswith("@@")]


def header(hunk):
    """A hunk -> the @@ header git prints for it."""
    o, n = len(hunk["old"]), hunk["count"]
    a = hunk["old_start"] - (1 if o == 0 else 0)
    c = hunk["start"] - (1 if n == 0 else 0)
    part = lambda s, k: str(s) if k == 1 else "{},{}".format(s, k)
    return "@@ -{} +{} @@".format(part(a, o), part(c, n))


class GitHunksTest(unittest.TestCase):
    EDITS = [
        (OLD, "one\nTWO\nthree\nfour\n"),
        (OLD, "zero\none\ntwo\nTHREE\n"),
        (OLD, "one\nfour\nfive\nsix\n"),
        ("a\nb\nc\nd\ne\nf\ng\n", "a\nB\nc\nnew\nd\nf\ng\nh\n"),
        ("}\n\\begin{x}\n}\n\\end{x}\n}\n", "}\n\\begin{x}\nmid\n}\n\\end{x}\n}\n"),
        ("x\ny\n", ""),
    ]

    def test_hunks_match_git_diff(self):
        for old, new in self.EDITS:
            got = diff.hunks(old, new)
            self.assertEqual([header(h) for h in got], git_diff_headers(old, new), (old, new))
            for h in got:                  # the lines are the texts' own lines at those places
                self.assertEqual(h["old"], diff.lines(old)[h["old_start"] - 1:h["old_start"] - 1 + len(h["old"])])
                self.assertEqual(h["new"], diff.lines(new)[h["start"] - 1:h["start"] - 1 + h["count"]])

    def test_difflib_when_git_cannot_run(self):
        with mock.patch.object(diff.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertEqual([(h["kind"], h["start"]) for h in diff.hunks(OLD, "zero\none\ntwo\nTHREE\n")],
                             [("added", 1), ("modified", 4)])


class SpansTest(unittest.TestCase):
    def test_one_word_in_a_long_line(self):
        old = "In this chapter we show that the gradient of the loss is bounded by a constant times the norm."
        new = old.replace("bounded", "controlled")
        hunk, = diff.hunks(old + "\n", new + "\n")
        (o,), (n,) = hunk["old_spans"], hunk["new_spans"]
        self.assertEqual([old[a:b] for a, b in o], ["bounded"])
        self.assertEqual([new[a:b] for a, b in n], ["controlled"])

    def test_insertion_marks_only_the_new_words(self):
        old, new = ["The second paragraph."], ["\\paragraph{Ours.} The second paragraph."]
        o, n = diff.spans(old, new)
        self.assertEqual(o, [[]])
        self.assertEqual([new[0][a:b] for a, b in n[0]], ["\\paragraph{Ours.} "])

    def test_spans_per_line_and_utf16(self):
        o, n = diff.spans(["a b", "c d"], ["a B", "\U0001F600 x d"])
        self.assertEqual(o, [[[2, 3]], [[0, 1]]])
        self.assertEqual(n, [[[2, 3]], [[0, 4]]])     # the emoji is two UTF-16 units

    def test_added_and_deleted_hunks_have_no_spans(self):
        for h in diff.hunks(OLD, "one\nfour\nfive\n"):
            self.assertEqual("old_spans" in h, h["kind"] == "modified", h)


class EndpointTest(unittest.TestCase):
    """GET /api/p/P/diff?path=&base= against the source repository."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.project, cls.data, cls.top = helpers.make_project(cls.tmp.name)
        cls.first = git(cls.top, "rev-parse", "HEAD")
        # a second project commit: the base below; then an uncommitted edit that is built
        helpers.write(cls.top + "/tex/sec/intro.tex", helpers.INTRO.replace("First", "The first"))
        helpers.write(cls.top + "/tex/sec/new.tex", "fresh\nlines\n")
        git(cls.top, "add", "-A")
        git(cls.top, "commit", "-q", "-m", "second")
        helpers.write(cls.top + "/tex/sec/intro.tex", helpers.INTRO.replace("First", "The first") + "Third.\n")
        helpers.publish(cls.project, cls.data)
        cls.cfg = helpers.make_config(cls.tmp.name, {"demo": {k: v for k, v in cls.project.items() if k != "id"}},
                                      cls.data)
        cls.server, cls.base = server.start_in_thread(cls.data, config=cls.cfg)
        cls.client = Client(cls.base)
        cls.client.login("Ann Lee")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path, base=None):
        query = "path=" + path + ("&base=" + base if base is not None else "")
        return self.client.call("/api/p/demo/diff?" + query)

    def test_head_is_the_projects_commit_so_uncommitted_lines_show(self):
        status, body, _ = self.get("sec/intro.tex")
        self.assertEqual(status, 200)
        self.assertEqual(body["rev"], git(self.top, "rev-parse", "HEAD"))
        self.assertEqual([(h["kind"], h["start"], h["new"]) for h in body["hunks"]], [("added", 6, ["Third."])])

    def test_older_base_shows_the_modified_line(self):
        status, body, _ = self.get("sec/intro.tex", self.first[:10])
        self.assertEqual(status, 200)
        self.assertEqual(body["rev"], self.first)
        kinds = [(h["kind"], h["old"], h["new"]) for h in body["hunks"]]
        self.assertEqual(kinds[0], ("modified", ["First paragraph."], ["The first paragraph."]))
        self.assertEqual(self.get("sec/intro.tex", "HEAD~1")[1]["rev"], self.first)

    def test_file_missing_at_base_is_all_added(self):
        body = self.get("sec/new.tex", self.first)[1]
        self.assertTrue(body["new_file"])
        self.assertEqual(body["hunks"], [{"kind": "added", "start": 1, "count": 2, "old_start": 1, "old": [],
                                          "new": ["fresh", "lines"]}])

    def test_saved_edit_shows_and_maps_to_published_lines(self):
        loaded = self.client.call("/api/p/demo/file?path=main.tex")[1]
        self.assertEqual(self.client.call("/api/p/demo/file", {"path": "main.tex", "text": "% top\n" + loaded["text"],
                                                               "base_sha": loaded["sha"]})[0], 200)
        body = self.get("main.tex")[1]
        self.assertEqual([(h["kind"], h["start"]) for h in body["hunks"]], [("added", 1)])
        self.assertEqual(body["line_map"][:3], [0, 0, 1])

    def test_bad_revisions_are_refused(self):
        for bad in ("--output=/tmp/x", "-p", "HEAD;rm", "a..b", "$(id)", "no-such-branch", "HEAD~999"):
            status, body, _ = self.get("sec/intro.tex", bad.replace(";", "%3B").replace("$", "%24"))
            self.assertEqual(status, 400, bad)
        self.assertEqual(self.get("../outside.tex")[0], 404)
        with self.assertRaises(repo.RepoError):
            repo.Repo(self.data, "demo").resolve("-n1")


if __name__ == "__main__":
    unittest.main()
