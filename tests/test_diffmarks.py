import os
import shutil
import tempfile
import unittest

from reviewdesk import anchor, commentmarks, diff, diffmarks
from tests import helpers
from tests import test_commentmarks
from tests.test_commentmarks import FIXTURE, TEX, TexCase

TEXT = "Intro line.\nThe new words here, \\emph{fine}.\nEnd $x$ text.\n"


def words_of(text, placed):
    """commentmarks.Words for `text` (file a.tex): `placed` {word: (page, x0, x1, y)} by the word's
    text (x1 None: no end mark); the other words have no marks."""
    spans = commentmarks._word_spans(text, False)
    marks = []
    for k, (s, e, _end) in enumerate(spans):
        at = placed.get(text[s:e])
        if at:
            page, x0, x1, y = at
            marks.append([2 * k, page, x0, y, 8, 3])
            if x1 is not None:
                marks.append([2 * k + 1, page, x1, y, 8, 3])
    return commentmarks.Words({"files": [{"file": "a.tex", "base": anchor.text_id(text)}],
                               "words": [[0, s, e] for s, e, _ in spans], "marks": marks})


def run(old, new, words, published=None, line_map=None, name="a.tex"):
    hunks = diff.hunks(old, new)
    changes = [diff.changes(h, diff.lines(new)) for h in hunks]
    return diffmarks.places(changes, words, name, new if published is None else published, new, line_map)


class Places(unittest.TestCase):
    PLACED = {"Intro": (1, 10, 30, 700), "line.": (1, 33, 50, 700), "The": (1, 10, 25, 688),
              "new": (1, 28, 45, 688), "words": (1, 48, 70, 688), "here,": (1, 73, 95, 688),
              "\\emph{fine}.": (1, 98, 120, 688), "End": (1, 10, 25, 676), "text.": (1, 60, 80, 676)}

    def test_added_words_from_start_to_end_mark(self):
        old = TEXT.replace("new words", "words")
        self.assertEqual(run(old, TEXT, words_of(TEXT, self.PLACED)),
                         [[{"kind": "added", "page": 1, "x0": 28, "x1": 45, "y": 688, "down": 3}]])

    def test_removed_text_at_the_word_before_else_after(self):
        old = TEXT.replace("new words", "new old words")
        self.assertEqual(run(old, TEXT, words_of(TEXT, self.PLACED)),
                         [[{"kind": "removed", "page": 1, "x": 45, "y": 688, "up": 8, "down": 3, "text": "old"}]])
        # no end mark on the word before: the start of the word after
        placed = dict(self.PLACED, new=(1, 28, None, 688))
        self.assertEqual(run(old, TEXT, words_of(TEXT, placed))[0][0]["x"], 48)
        # a deleted paragraph: after the last word above it
        new = TEXT + "\nLast.\n"
        old = TEXT + "\nGone para.\n\nLast.\n"
        self.assertEqual([(m["x"], m["y"], m["text"]) for m in run(old, new, words_of(new, self.PLACED))[0]],
                         [(80, 676, "Gone para.")])

    def test_not_drawn_where_not_exact(self):
        # a word with no end mark, a word broken across two lines, math (no word mark)
        old = TEXT.replace("here,", "there,").replace("$x$ text", "$y$ text")
        placed = dict(self.PLACED, **{"here,": (1, 73, None, 688), "\\emph{fine}.": (1, 98, 20, 676)})
        new = TEXT.replace("fine", "good")
        words = words_of(new, dict(placed, **{"\\emph{good}.": (1, 98, 20, 676)}))
        got = run(old.replace("fine", "nice"), new, words)
        self.assertEqual([m["kind"] for m in got[0]], ["removed"])   # only `there`, after `words`: no added word
        self.assertEqual(got[0][0]["x"], 70)
        # the build compiled another text: nothing
        old = TEXT.replace("new words", "words")
        self.assertEqual(run(old, TEXT, words_of(TEXT, self.PLACED), published=old), [[]])

    def test_saved_lines_through_the_line_map(self):
        # the build had TEXT; the saved file has a new first line, then TEXT edited
        built = TEXT
        saved = "% new\n" + TEXT.replace("new words", "new fresh words")
        line_map = anchor.line_map(built, saved)   # the edited line is not the build's: nothing there
        hunks = diff.hunks(TEXT, saved)
        changes = [diff.changes(h, diff.lines(saved)) for h in hunks]
        self.assertEqual(diffmarks.places(changes, words_of(built, self.PLACED), "a.tex", built, saved, line_map),
                         [[], []])
        saved = "% new\n" + TEXT
        old = "% new\n" + TEXT.replace("Intro line.\n", "")   # line 2 added, and the build has it as line 1
        hunks = diff.hunks(old, saved)
        changes = [diff.changes(h, diff.lines(saved)) for h in hunks]
        got = diffmarks.places(changes, words_of(built, self.PLACED), "a.tex", built, saved, anchor.line_map(built, saved))
        self.assertEqual([(m["x0"], m["x1"]) for m in got[0]], [(10, 30), (33, 50)])


@unittest.skipUnless(TEX, helpers.NO_TEX)
class Build(TexCase):
    """In a real build an added word's underline runs exactly under its typeset box."""

    def test_underline_under_the_typeset_word(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        source, marked = os.path.join(tmp, "source"), os.path.join(tmp, "marked")
        helpers.write(os.path.join(source, "main.tex"), FIXTURE)
        shutil.copytree(source, marked)
        pins = commentmarks.instrument(marked, source, "main.tex", [], None, files=["main.tex"])
        pdf = self.compile(marked, "pdflatex")
        words = commentmarks.Words(commentmarks.read_words(os.path.join(marked, "main.rdword"), pins))
        old = FIXTURE.replace("Unindented words", "Unindented")
        got = run(old, FIXTURE, words, name="main.tex")
        box = test_commentmarks.Build.boxes(self, pdf)["words,"]
        [mark] = [m for marks in got for m in marks]
        self.assertEqual(mark["kind"], "added")
        self.assertAlmostEqual(mark["x0"], box[0], delta=0.1)
        self.assertAlmostEqual(mark["x1"], box[2], delta=0.1)
        # a removed word: right after the typeset word before its place
        [mark] = [m for marks in run(FIXTURE.replace("Unindented words", "Unindented old words"), FIXTURE, words,
                                     name="main.tex") for m in marks]
        self.assertEqual((mark["kind"], mark["text"]), ("removed", "old"))
        self.assertAlmostEqual(mark["x"], test_commentmarks.Build.boxes(self, pdf)["Unindented"][2], delta=0.1)


if __name__ == "__main__":
    unittest.main()
