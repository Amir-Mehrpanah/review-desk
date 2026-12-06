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
                           "old_spans": [[[0, 3]]], "new_spans": [[[0, 3]]], "removed": [[2, 0, "two"]]}])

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


def _para(tag, i, n, marker=None):
    return ("\\paragraph{%s %d.}\n" % (tag, i) + ("%% plan: %s\n" % marker if marker else "")
            + "".join("%s text %d line %d.\n" % (tag, i, k) for k in range(n)))


# a section rewritten wholesale, as git's default diff shows it: one hunk (its blank and
# \paragraph lines repeat among the changed ones). The new text has plan markers.
HEAD_M = ("\\section{Methods}\\label{sec:m}\nOld opening one.\nOld opening two.\n"            # lines 1-4
          + "".join("\n" + _para("Old", i, 4) for i in range(8)))                          # Old 0: 5-10, ...
OPENING_M = "\\section{Methods}\n\\label{sec:m}\n% plan: m-p1\nNew opening.\n"               # lines 1-5
WORK_M = OPENING_M + "".join("\n" + _para("New", i, 3, "m-p%d" % (i + 2)) for i in range(3))   # New 0: 6-11, 1: 12-17, 2: 18-22


def shape(pieces):
    return [(h["kind"], h["start"], h["count"], h["old_start"], len(h["old"])) for h in pieces]


def content(pieces):
    """The pieces' old and new lines but blank ones, in any order."""
    return sorted((tuple(x for x in h["old"] if x.strip()), tuple(x for x in h["new"] if x.strip())) for h in pieces)


def assert_independent(case, old, new):
    """Each piece of hunks(old, new) commits alone (applied to old) and discards alone
    (reversed on new); then the other pieces, as computed before, still apply (their
    places moved by the lines the first one added or removed) and give the rest, and
    the hunks of what is left are those pieces again, up to blank lines (git may
    pair a blank line of one paragraph with another's once the texts differ less)."""
    pieces = diff.hunks(old, new)
    for k, piece in enumerate(pieces):
        grow = piece["count"] - len(piece["old"])
        others = [dict(h, old_start=h["old_start"] + (grow if j > k else 0)) for j, h in enumerate(pieces) if j != k]
        head = diff.apply_hunks(old, new, [piece])                       # commit this piece
        case.assertEqual(diff.apply_hunks(head, new, others), new, k)
        case.assertEqual(content(diff.hunks(head, new)), content(others), k)
        others = [dict(h, start=h["start"] - (grow if j > k else 0)) for j, h in enumerate(pieces) if j != k]
        work = diff.apply_hunks(new, old, [diff.reverse(piece)])         # discard this piece
        case.assertEqual(diff.apply_hunks(old, work, others), work, k)
        case.assertEqual(diff.apply_hunks(work, old, [diff.reverse(h) for h in others]), old, k)
        case.assertEqual(content(diff.hunks(old, work)), content(others), k)


class UnitsTest(unittest.TestCase):
    def test_a_paragraph_with_its_head_and_the_blank_lines_after_it(self):
        text = ["\\section{A}\\label{sec:a}", "% plan: a-p1", "Text one.", "Text two.", "", "",
                "\\paragraph{B.}", "Text three.", "\\paragraph{C.}", "% plan: a-p2", "Text four.",
                "% a comment after text", "% plan: a-p3", "Text five."]
        units = diff.Units(text)
        self.assertEqual(units.of, [0, 0, 0, 0, 0, 0, 1, 1, 2, 2, 2, 2, 3, 3])
        self.assertEqual(units.names[0], {"heading": {"\\section{A}"}, "marker": {"a-p1"}, "label": {"sec:a"}})
        self.assertEqual(units.names[2]["marker"], {"a-p2"})
        self.assertEqual(units.span(9), (8, 11))


class SplitTest(unittest.TestCase):
    """A git hunk -> one piece per unit (diff.py's docstring)."""

    def test_a_section_rewritten_wholesale_is_one_git_hunk_and_one_piece_per_unit(self):
        self.assertEqual(len(diff._git_ranges(diff.lines(HEAD_M), diff.lines(WORK_M))), 1)
        pieces = diff.hunks(HEAD_M, WORK_M)
        self.assertEqual(shape(pieces),
                         [("modified", 1, 5, 1, 4),                      # the section's opening: same heading
                          ("added", 6, 6, 5, 0), ("added", 12, 6, 5, 0), ("added", 18, 5, 5, 0),   # new nodes
                          ] + [("deleted", 23, 0, 5 + 6 * i, 6) for i in range(7)]                 # old paragraphs
                         + [("deleted", 23, 0, 47, 5)])
        self.assertEqual(pieces[1]["new"][:2], ["\\paragraph{New 0.}", "% plan: m-p2"])
        self.assertEqual(pieces[4]["old"][0], "\\paragraph{Old 0.}")
        for piece in pieces:                                             # no piece holds two plan nodes' places
            self.assertLessEqual(sum(line.startswith("% plan:") for line in piece["new"]), 1)

    def test_each_piece_commits_and_discards_alone(self):
        assert_independent(self, HEAD_M, WORK_M)
        assert_independent(self, HEAD_M.replace("Old opening one.", "New opening."), WORK_M)
        assert_independent(self, E2E_HEAD, E2E_WORK)

    def test_a_new_paragraph_before_an_edited_one(self):
        self.assertEqual(len(diff._git_ranges(diff.lines(E2E_HEAD), diff.lines(E2E_WORK))), 1)
        added, modified = diff.hunks(E2E_HEAD, E2E_WORK)
        self.assertEqual((added["kind"], added["start"], added["new"]), ("added", 3, ["A new paragraph.", ""]))
        self.assertEqual((modified["kind"], modified["start"], modified["old"], modified["new"]),
                         ("modified", 5, ["Second paragraph, its first line,"],
                          ["Second paragraph, its first line, edited"]))

    def test_a_blank_line_goes_with_the_paragraph_after_it(self):
        old, new = "First.\n\nSecond.\n", "First.\n\nSecond.\n\nThird, new.\n"
        self.assertEqual([(h["kind"], h["start"], h["new"]) for h in diff.hunks(old, new)],
                         [("added", 4, ["", "Third, new."])])
        assert_independent(self, "First.\n\nSecond.\n", "First, edited.\n\nSecond.\n\nThird, new.\n")

    def pieces(self, old, new):
        """split on one range over the whole texts: the rule alone, whatever git's hunks."""
        old, new = diff.lines(old), diff.lines(new)
        return diff.split(old, new, (0, len(old), 0, len(new)), diff.Units(old), diff.Units(new))

    def test_without_markers_paragraphs_pair_in_order_by_shared_words(self):
        old = "Alpha one.\nAlpha two.\n\nBeta one.\nBeta two.\n\nGamma one.\n"
        new = "Alpha one, edited.\nAlpha two.\n\nA new paragraph.\n\nBeta one.\nBeta two, edited.\n\nGamma one.\n"
        self.assertEqual([(h["kind"], h["old"][:1], h["new"][:1]) for h in self.pieces(old, new)],
                         [("modified", ["Alpha one."], ["Alpha one, edited."]),
                          ("added", [], ["A new paragraph."]),
                          ("modified", ["Beta one."], ["Beta one."])])          # Gamma is equal: no piece
        rewritten = self.pieces("P one.\n\nQ two.\n", "X three.\n\nY four.\n")   # nothing shared: by order
        self.assertEqual([(h["kind"], h["old"], h["new"]) for h in rewritten],
                         [("modified", ["P one.", ""], ["X three.", ""]), ("modified", ["Q two."], ["Y four."])])

    def test_names_pair_and_part(self):
        old = "\\paragraph{A.}\nOld a.\n\n\\paragraph{B.}\nOld b.\n"
        renamed = self.pieces(old, "\\paragraph{B.}\nNew b.\n")          # B pairs with B, A is deleted
        self.assertEqual([(h["kind"], h["old"][:1], h["new"][:1]) for h in renamed],
                         [("deleted", ["\\paragraph{A.}"], []), ("modified", ["\\paragraph{B.}"], ["\\paragraph{B.}"])])
        other = self.pieces("\\paragraph{A.}\nSame words here.\n", "\\paragraph{Z.}\nSame words here.\n")
        self.assertEqual([h["kind"] for h in other], ["added", "deleted"])   # different headings never pair
        marked = self.pieces("Some text.\n", "% plan: x-p1\nSome text, edited.\n")   # a marker added: no conflict
        self.assertEqual([h["kind"] for h in marked], ["modified"])


E2E_HEAD = "First paragraph.\n\nSecond paragraph, its first line,\nand its second line.\n"
E2E_WORK = E2E_HEAD.replace("\nSecond paragraph, its first line,",
                            "\nA new paragraph.\n\nSecond paragraph, its first line, edited")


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

    def test_removed_text_at_the_place_of_its_change(self):
        hunk, = diff.hunks("x\nthe old words here,\nand more\n", "x\nthe new words,\nand\n")
        # each old text that went, at the new text's place where its change begins
        self.assertEqual(hunk["removed"], [[2, 4, "old"], [2, 13, "here"], [3, 3, "more"]])
        o, n = diff.spans(["a b c"], ["a c"])        # spans alone: unchanged
        self.assertEqual((o, n), ([[[2, 4]]], [[]]))
        hunk, = diff.hunks("a b\n", "a  b\n")         # only whitespace went: nothing removed
        self.assertEqual(hunk["removed"], [])
        hunk, = diff.hunks("\U0001F600 x\n", "\U0001F600 y\n")
        self.assertEqual(hunk["removed"], [[1, 3, "x"]])   # UTF-16 units

    def test_changes_of_every_kind(self):
        new = "one\n  added line \nthree\n"
        added, = diff.hunks("one\nthree\n", new)
        self.assertEqual(diff.changes(added, diff.lines(new)), {"added": [[2, 2, 12]], "removed": []})
        new = "one\nTWO and\n"
        modified, = diff.hunks("one\ntwo\n", new)
        self.assertEqual(diff.changes(modified, diff.lines(new)), {"added": [[2, 0, 7]], "removed": [[2, 0, "two"]]})
        new = "one\nfour\n"
        deleted, = diff.hunks(OLD, new)   # at the end of the line above the lines removed
        self.assertEqual(diff.changes(deleted, diff.lines(new)), {"added": [], "removed": [[1, 3, "two three"]]})
        first, = diff.hunks(OLD, "three\nfour\n")
        self.assertEqual(diff.changes(first, ["three", "four"]), {"added": [], "removed": [[1, 0, "one two"]]})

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
                                          "new": ["fresh", "lines"], "bars": [],
                                          "changes": {"added": [[1, 0, 5], [2, 0, 5]], "removed": []},
                                          "word_marks": []}])

    def test_bad_revisions_are_refused(self):
        for bad in ("--output=/tmp/x", "-p", "HEAD;rm", "a..b", "$(id)", "no-such-branch", "HEAD~999"):
            status, body, _ = self.get("sec/intro.tex", bad.replace(";", "%3B").replace("$", "%24"))
            self.assertEqual(status, 400, bad)
        self.assertEqual(self.get("../outside.tex")[0], 404)
        with self.assertRaises(repo.RepoError):
            repo.Repo(self.data, "demo").resolve("-n1")


if __name__ == "__main__":
    unittest.main()
