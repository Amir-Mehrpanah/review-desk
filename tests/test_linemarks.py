import os
import re
import shutil
import subprocess
import tempfile
import unittest

from reviewdesk import anchor, commentmarks, linemarks
from tests import helpers
from tests.test_commentmarks import FIXTURE, ROOT, TexCase


def marked_at(text, main=False):
    """places() as {line: {kind: the text from the mark to the line's end, or before it}}."""
    out = {}
    for line, at in linemarks.places(text, main=main).items():
        out[line] = {k: (text[o:text.find("\n", o) if "\n" in text[o:] else len(text)] if k == "start"
                         else text[text.rfind("\n", 0, o) + 1:o]) for k, o in at.items()}
    return out


class Places(unittest.TestCase):
    def test_first_safe_word_start_and_last_safe_word_end(self):
        text = ("\\section{Head}\n\\label{sec:a}\nPlain words here.\n\\paragraph{Run.} After it, \\cite{k}\n"
                "$x$ then text $y$\nglued%\nword \\label{z}\n\\emph{all} \\textbf{bold}\n\n"
                "\\begin{equation}\na=b\n\\end{equation}\n\\foo arg text\n")
        got = marked_at(text)
        self.assertEqual(got[3], {"start": "Plain words here.", "end": "Plain words here."})
        self.assertEqual(got[1], {"start": "Head}", "end": "\\section{Head"})              # a heading: inside its title
        self.assertEqual(got[4], {"start": "Run.} After it, \\cite{k}", "end": "\\paragraph{Run.} After it, \\cite{k}"})
        self.assertEqual(got[5], {"start": "then text $y$", "end": "$x$ then text $y$"})  # never in math
        self.assertEqual(got[6], {"start": "glued%"})                                 # % joins the next line: no end
        self.assertEqual(got[7], {"end": "word"})                                     # joined to `glued`: no start
        self.assertEqual(got[8], {"start": "all} \\textbf{bold}"})   # no end after a font command's brace
        self.assertEqual(got[13], {"start": "text"})                                  # `arg text` may be \foo's arguments: no end
        for line in (2, 9, 10, 11, 12, 14):   # a label, blank, math
            self.assertNotIn(line, got, line)

    def test_preamble_of_main_has_no_marks(self):
        text = "\\documentclass{article}\nPre text\n\\begin{document}\nBody text\n\\end{document}\n"
        self.assertEqual(sorted(linemarks.places(text, main=True)), [4])


class Instrument(unittest.TestCase):
    def test_line_and_comment_marks_go_into_the_original_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            disk, copy = os.path.join(tmp, "disk"), os.path.join(tmp, "copy")
            text = "\\documentclass{article}\n\\begin{document}\nOne two.\n\\label{x}\nThree four\n\\end{document}\n"
            for d in (disk, copy):
                helpers.write(os.path.join(d, "main.tex"), text)
            base = anchor.text_id(text)
            thread = {"id": "c-0", "status": "open", "anchor": {"type": "source", "file": "main.tex", "line": 3,
                                                               "base": base, "start": text.index("One"), "end": text.index("One") + 3}}
            pins = commentmarks.instrument(copy, disk, "main.tex", [thread], {base: text}.get)
            lines = linemarks.instrument(copy, disk, "main.tex", ["main.tex"], pins)
            self.assertEqual(list(lines["ids"].values()), [("main.tex", 3, "start"), ("main.tex", 3, "end"),
                                            ("main.tex", 5, "start"), ("main.tex", 5, "end")])
            with open(os.path.join(copy, "main.tex")) as handle:
                marked = handle.read()
            self.assertEqual(marked, "\\makeatletter\\input{rdpins.tex}\\makeatother"
                                     "\\makeatletter\\input{rdlines.tex}\\makeatother\\documentclass{article}\n"
                                     "\\begin{document}\n\\rdlm{0}One\\rdpm{0} two.\\rdle{1}\n\\label{x}\n"
                                     "\\rdlm{2}Three four\\rdle{3}\n\\end{document}\n")
            self.assertEqual(lines["originals"]["main.tex"], text.encode())
            with open(os.path.join(disk, "main.tex")) as handle:
                self.assertEqual(handle.read(), text)

    def test_copy_that_differs_from_disk_gets_no_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = "\\documentclass{article}\n\\begin{document}\nOne two.\n\\end{document}\n"
            helpers.write(os.path.join(tmp, "disk", "main.tex"), text)
            helpers.write(os.path.join(tmp, "copy", "main.tex"), text.replace("One", "%% chapter build: One"))
            pins = commentmarks.instrument(os.path.join(tmp, "copy"), os.path.join(tmp, "disk"), "main.tex", [], None)
            out = linemarks.instrument(os.path.join(tmp, "copy"), os.path.join(tmp, "disk"), "main.tex", ["main.tex"], pins)
            self.assertEqual(out["ids"], {})


def mark(page, x, top, bottom):
    return [page, x, top, bottom]


# two pages; the text block of each: left 72, top 700, bottom 100
DATA = {"version": 1, "pages": {str(p): [72.0, 700.0, 100.0] for p in (21, 22, 23, 24)}, "files": {"a.tex": {
    "2": {"start": mark(21, 72, 650, 638), "end": mark(21, 300, 650, 638)},
    # lines 23-31: a paragraph at the top of page 22 (line 22 a \label, line 32 blank)
    **{str(n): {"start": mark(22, 80, 700 - 12 * (n - 23), 688 - 12 * (n - 23)),
                "end": mark(22, 400, 700 - 12 * (n - 23), 688 - 12 * (n - 23))} for n in range(23, 32)},
    "33": {"start": mark(22, 72, 580, 568)},
    # lines 40-42: a paragraph across the page break
    "40": {"start": mark(21, 90, 124, 112), "end": mark(21, 400, 124, 112)},
    "41": {"start": mark(21, 72, 112, 100), "end": mark(22, 200, 700, 688)},
    "42": {"start": mark(22, 210, 700, 688), "end": mark(22, 330, 688, 676)},
    # lines 50-51: from the bottom of page 22 over page 23 (no mark on it: a long display) to page 24
    "50": {"start": mark(22, 72, 124, 112)},
    "51": {"end": mark(24, 150, 700, 688)},
}}}


def hunk(kind, start, count):
    return {"kind": kind, "start": start, "count": count}


class Bars(unittest.TestCase):
    def test_hunk_ending_in_a_blank_line_has_one_bar_on_its_own_lines(self):
        # the defect: SyncTeX put the blank line 32 back on page 21, and the bar covered most of it
        self.assertEqual(linemarks.bars([hunk("added", 23, 10)], DATA, "a.tex"),
                         [[{"page": 22, "left": 72.0, "top": 700, "bottom": 592, "tick": False}]])

    def test_hunk_across_a_page_break_has_a_bar_on_each_page(self):
        self.assertEqual(linemarks.bars([hunk("modified", 40, 3)], DATA, "a.tex"), [[
            {"page": 21, "left": 72.0, "top": 124, "bottom": 100.0, "tick": False},
            {"page": 22, "left": 72.0, "top": 700.0, "bottom": 676, "tick": False}]])

    def test_middle_page_without_marks_gets_its_whole_text_block(self):
        self.assertEqual(linemarks.bars([hunk("modified", 50, 2)], DATA, "a.tex"), [[
            {"page": 22, "left": 72.0, "top": 124, "bottom": 100.0, "tick": False},
            {"page": 23, "left": 72.0, "top": 700.0, "bottom": 100.0, "tick": False},
            {"page": 24, "left": 72.0, "top": 700.0, "bottom": 688, "tick": False}]])

    def test_deletion_is_a_tick_at_the_line_after_it(self):
        self.assertEqual(linemarks.bars([hunk("deleted", 33, 0)], DATA, "a.tex"),
                         [[{"page": 22, "left": 72.0, "top": 580, "bottom": 580, "tick": True}]])

    def test_hunk_without_a_marked_line_is_a_tick_at_the_next_marked_line(self):
        self.assertEqual(linemarks.bars([hunk("modified", 22, 1), hunk("added", 32, 1)], DATA, "a.tex"), [
            [{"page": 22, "left": 72.0, "top": 700, "bottom": 700, "tick": True}],
            [{"page": 22, "left": 72.0, "top": 580, "bottom": 580, "tick": True}]])
        self.assertEqual(linemarks.bars([hunk("added", 52, 2)], DATA, "a.tex"), [[]])   # no marked line after it
        self.assertEqual(linemarks.bars([hunk("added", 2, 1)], DATA, "other.tex"), [[]])

    def test_saved_lines_use_the_exact_line_map_only(self):
        # saved line 2 is new (no built line), saved 3 is built line 2, saved 4 is new again
        line_map = [0, 0, 0, 2, 0] + list(range(4, 45))
        self.assertEqual(linemarks.bars([hunk("added", 2, 1), hunk("modified", 2, 3)], DATA, "a.tex", line_map), [
            [{"page": 21, "left": 72.0, "top": 650, "bottom": 650, "tick": True}],
            [{"page": 21, "left": 72.0, "top": 650, "bottom": 638, "tick": False}]])


@helpers.needs_tex("lualatex")
class Build(TexCase):
    """Line marks on every line, together with a comment mark at every word's end and
    the word marks, all in the same original text (as bundle.py builds), change nothing
    typeset; each sits at a word's start or end, a bar covers its lines, and a selection
    in the PDF maps back to its source words."""

    def same_with_and_without(self, source, names, engine, texbuild=False):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        plain, marked = os.path.join(tmp, "plain"), os.path.join(tmp, "marked")
        shutil.copytree(source, plain)
        shutil.copytree(source, marked)
        threads, blob = self.every_word(marked, names)
        pins = commentmarks.instrument(marked, source, "main.tex", threads, blob, files=names)
        made = linemarks.instrument(marked, source, "main.tex", names, pins)
        self.assertGreater(len(made["ids"]), 20)
        self.assertGreater(len(pins["ids"]), 20)
        self.assertGreater(len(pins["words"]["words"]), 20)
        a, b = self.compile(plain, engine, texbuild), self.compile(marked, engine, texbuild)
        self.assertEqual(self.text(a), self.text(b), engine)
        self.assertEqual(self.text(a, "-bbox").replace(a.encode(), b""), self.text(b, "-bbox").replace(b.encode(), b""), engine)
        self.assertEqual(self.pages(a), self.pages(b))
        data = linemarks.read(os.path.join(marked, "main.rdlin"), made, b)
        self.assertEqual(data["placed"], len(made["ids"]), engine)   # every mark typeset once, placed
        check = linemarks.verify(b, data)
        self.assertEqual((check["checked"], check["off"]), (len(made["ids"]), []), engine)
        # the comment and word marks sharing places with the line marks: each still typeset once, exact
        pinned = commentmarks.read(os.path.join(marked, "main.rdpin"), pins, b)
        self.assertEqual(sorted(pinned["marks"]), sorted(pins["ids"].values()), engine)   # every comment mark placed
        check = commentmarks.verify(b, pinned)
        self.assertEqual((check["checked"], check["off"]), (len(pins["ids"]), []), engine)
        words = commentmarks.read_words(os.path.join(marked, "main.rdword"), pins)
        self.assertEqual(len([m for m in words["marks"] if m[0] % 2 == 0]), len(pins["words"]["words"]), engine)
        return made, data, b, pinned, words

    def test_fixture_unchanged_and_marks_at_word_starts_and_ends(self):
        source = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, source)
        # word ends right before a \label, a %, after a closing brace
        text = FIXTURE.replace("\\begin{thebibliography}", "A sentence ending in a label.\\label{lab:a}\n"
                               "Some {\\bfseries bold words}\nan \\emph{emphasis}.\nended before a comment%\n\n"
                               "next {group end}%\n\n\\begin{thebibliography}")
        helpers.write(os.path.join(source, "main.tex"), text)
        for engine in ("pdflatex", "lualatex"):
            _made, data, pdf, pinned, wordmarks = self.same_with_and_without(source, ["main.tex"], engine)
            self.word_positions_and_selection(text, pdf, pinned, wordmarks, engine)
            lines = data["files"]["main.tex"]
            for words in ("label.", "bold words", "emphasis}.", "a comment%", "group end"):
                n = text[:text.index(words)].count("\n") + 1
                self.assertIn("end", lines[str(n)], (engine, words))
            # every page has its text block, with a line mark on it or not
            self.assertEqual(sorted(data["pages"], key=int), [str(p) for p in range(1, self.pages(pdf) + 1)], engine)
            # the first paragraph, lines 10-14 (14 blank): one bar from its first line's top to its last line's bottom
            bbox = self.text(pdf, "-bbox").decode()
            height = float(re.search(r'<page width="[\d.]+" height="([\d.]+)"', bbox).group(1))
            box = lambda word: [float(v) for v in re.search(
                r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">%s<' % re.escape(word), bbox).groups()]
            middle = lambda word: height - (box(word)[1] + box(word)[3]) / 2   # y up
            [bar] = linemarks.bars([hunk("added", 10, 5)], data, "main.tex")[0]
            self.assertEqual((bar["page"], bar["tick"]), (1, False), engine)
            inside = [bar["bottom"] < middle(w) < bar["top"] for w in ("heading", "The", "middle.", "Run-in.")]
            self.assertEqual(inside, [False, True, True, False], (engine, bar))

    def word_positions_and_selection(self, text, pdf, pinned, words, engine):
        """The word and comment marks read back at the word's start and end, on its baseline; a
        click on a word, and a selection, in the PDF -> the source words."""
        starts = {m[0] // 2: m for m in words["marks"] if m[0] % 2 == 0}
        ends = {m[0] // 2: m for m in words["marks"] if m[0] % 2}
        self.assertEqual(len(starts), len(words["words"]), engine)   # every word typeset once
        box = self.boxes(pdf)
        quoted = next(i for i, (_, s, _e) in enumerate(words["words"]) if text.startswith("Unindented", s))
        x0, y0, x1, y1 = box["Unindented"]
        self.assertAlmostEqual(starts[quoted][2], x0, delta=0.1)
        self.assertAlmostEqual(ends[quoted][2], x1, delta=0.1)
        b, page, x, y, up, down = starts[quoted]
        self.assertLess(abs(y - y0), 4)
        self.assertTrue(y0 <= y + (up - down) / 2 <= y1, (y, up, down, y0, y1))
        tid = next(t for t, m in pinned["marks"].items() if text.startswith("Unindented", m["start"]))
        self.assertAlmostEqual(pinned["marks"][tid]["x"], x1, delta=0.1)
        index = commentmarks.Words(words)
        mid = lambda w: {"page": 1, "x": (box[w][0] + box[w][2]) / 2, "y": (box[w][1] + box[w][3]) / 2}
        pick = lambda a, b: index.select(mid(a), mid(b), {"main.tex": text}.get)
        got = lambda a, b: text[pick(a, b)["start"]:pick(a, b)["end"]]
        self.assertEqual(got("Unindented", "Unindented"), "Unindented", engine)
        self.assertEqual(got("Unindented", "words,"), "Unindented words,", engine)
        self.assertEqual(got("emphasised", "emphasised"), "emphasised", engine)
        self.assertEqual(got("+", "+"), "$a+b$", engine)   # math has no word mark: what lies between the words around it
        self.assertEqual(got("italic.", "italic."), "italic", engine)   # `\emph{italic}.`: just the word, no `}.`
        self.assertEqual(got("final", "final"), "final", engine)       # before a % comment that ends the paragraph

    def test_example_paper_unchanged(self):
        self.same_with_and_without(os.path.join(ROOT, "examples", "paper"),
                                   ["main.tex", "sections/intro.tex", "sections/method.tex", "sections/related.tex"],
                                   "pdflatex", texbuild=True)


if __name__ == "__main__":
    unittest.main()
