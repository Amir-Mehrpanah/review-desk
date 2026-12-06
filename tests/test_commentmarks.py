import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from reviewdesk import anchor, commentmarks
from tests import helpers

TEX = helpers.tex_bin()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def at(text, words, main=False):
    """check() for the first occurrence of each of `words`."""
    out = commentmarks.check(text, [text.index(w) for w in words], main=main)
    return {w: out[text.index(w)] for w in words}


class Check(unittest.TestCase):
    def test_safe_places(self):
        text = ("First words here.\n\nNext paragraph, then \\emph{Stressed} and~\\cite{k} or \\cite{k} too.\n"
                "\\section{Head} After the heading.\n\\item[x] Item text \\textcolor{red}{x} Plain\n"
                "line %\nJoined by a spaced comment.")
        for word, verdict in at(text, ["First", "words", "Next", "Stressed", "\\cite{k} or", "\\cite{k} too", "After",
                                       "text", "Plain", "Joined", "Head"]).items():
            self.assertIsNone(verdict, word)

    def test_unsafe_places(self):
        text = ("Mid-word ab here $x + y$ and \\(z\\) \\cite{key} \\label{lab} \\markboth{Mk}{} \\title{Ti}\n"
                "\\begin{verbatim}\nverb\n\\end{verbatim}\n\\begin{equation}\nqq\n\\end{equation}\n"
                "% a comment\nend%\nGlued \\foo Arg \\emph{x}y \\begin{minipage}{3cm} Mini \\end{minipage}"
                " \\footnote[2]{n} \\item[Opt] word{Grp\\verb|vv|")
        out = at(text, ["ord", "x + y", "z\\)", "key", "lab", "Mk", "Ti", "verb\n", "qq", "a comment",
                        "Glued", "Arg", "y \\begin", "Mini", "[2]", "Opt", "Grp", "vv", "\\label", "$x", "{Grp",
                        "-word", "abel"])
        for word, verdict in out.items():
            self.assertIsNotNone(verdict, word)
        self.assertEqual(out["x + y"], "in math")
        self.assertEqual(out["key"], "in an argument of \\cite")
        self.assertIn("elsewhere", out["Mk"])
        self.assertIn("elsewhere", out["Ti"])
        self.assertEqual(out["verb\n"], "in a verbatim environment")
        self.assertIn("comment", out["Glued"])
        self.assertIn("\\foo", out["Arg"])
        self.assertIn("command name", out["abel"])

    def test_preamble_of_main(self):
        text = "\\documentclass{article}\nPre\n\\begin{document}\nBody\n\\end{document}\nAfter\n"
        out = at(text, ["Pre", "Body", "After"], main=True)
        self.assertEqual((out["Pre"], out["Body"]), ("in the preamble", None))
        self.assertIsNotNone(out["After"])

    def test_end_places(self):
        text = ("Ends here.\nA word, \\emph{stressed} and~\\cite{k} too.\\footnote{Note.} x\n"
                "\\subsection{Between Scale and Capacity}\n\\paragraph{Run.} \\LaTeX is {\\bf bold} \\emph{a}. $m$ q%\nz\n")
        ends = lambda *ws: commentmarks.check_ends(text, [text.index(w) + len(w) for w in ws])
        word = lambda w, k=0: text.index(w) + len(w) + k
        got = ends("here.", "word,", "\\cite{k}", "\\footnote{Note.}",
                   "Capacity", "Capacity}", "Run.}", "{\\bf bold}", "bold")
        want = [word("here."), word("word,"), word("\\cite{k}"),
                word("\\footnote{Note.}"), word("Capacity"), word("Capacity"), word("Run."), word("bold", 1), word("bold", 1)]
        self.assertEqual([g[0] for g in got.values()], want)   # after a text command's brace; inside a title's
        self.assertTrue(all(g[1] is None for g in got.values()))
        # after a font text command's brace (`\emph{stressed} and`) its italic correction kern would be
        # followed by the mark, which changes the line: no end mark there, inside or after the brace
        for w in ("stressed", "\\emph{stressed}"):
            where, reason = ends(w)[text.index(w) + len(w)]
            self.assertEqual((where, reason), (None, "right after the closing brace of \\emph (its italic correction)"))
        for w in ("\\LaTeX", "q", "End", "wor"):
            where, reason = ends(w)[text.index(w) + len(w)]
            self.assertIsNone(where, w)
            self.assertTrue(reason, w)

    def test_no_end_mark_right_after_display_math(self):
        # TeX drops the space after a display; an end mark there would keep it (the next line moves)
        text = "Text $$x$$\nAfter display \\[ y \\]\nMore text $z$ end\n"
        got = commentmarks.check_ends(text, [text.index(w) + len(w) for w in ("$$x$$", "\\]", "$z$")])
        self.assertEqual(list(got.values()), [(None, "not right after typeset text")] * 2 +
                         [(text.index("$z$") + 3, None)])

    def test_end_places_before_closing_punctuation_braces_label_and_comments(self):
        text = ("An \\emph{italic}. A \\emph{y}) (paren) word.\\label{lab} b \\footnote{n}, final% c\n\n"
                "x% c\n  \\end{quote} y% c\nz w% c\n  \\label{b}\nlast")
        word = lambda w, k=0: text.index(w) + len(w) + k
        got = commentmarks.check_ends(text, [word(w) for w in ("italic", "y", "paren", "word.", "\\footnote{n}", "final", "x",
                                                                 "z w", "last")])
        self.assertEqual([g for g in got.values()],
                         [(word("italic"), None),            # `\emph{x}.`: inside the brace, so no `}.` in the word
                          (None, "right after the closing brace of \\emph (its italic correction)"),   # before `)`
                          (word("paren"), None), (word("word."), None), (word("\\footnote{n}"), None),
                          (word("final"), None), (word("x"), None), (word("z w"), None),
                          (word("last"), None)])     # before % and a \\label on the next line; the file's end
        where, reason = commentmarks.check_ends(text, [word("y%") - 1])[word("y%") - 1]   # the next line goes on with the word
        self.assertIsNone(where)

    def test_marks_only_in_prose(self):
        # an allow-list: paragraphs, the items of the three lists, headings; no other environment
        # (a tabular's rules: a mark after \\midrule starts a cell, and the next rule's \\noalign breaks)
        text = ("\\begin{figure}Fig words \\caption{Cap words}\\end{figure}\n\\begin{adjustbox}{w}Adj\\end{adjustbox}\n"
                "\\begin{tabular}{ll}\\toprule Head & Cell \\\\ \\midrule Body & Data \\\\\n\\cmidrule(lr){1-2}\n"
                "Last & Row \\\\ \\hline\n\\end{tabular}\n\\begin{theorem} Thm words\\end{theorem}\n"
                "\\begin{quote} Quoted words\\end{quote}\nNote\\footnote{Foot words} and \\begin{array}{c} Arr \\end{array}\n"
                "\\section{Title words}\n\\begin{itemize}\n\\item Item words\n\\end{itemize}\nProse words\n")
        refused = ["Fig", "Cap", "Adj", "Head", "Cell", "Body", "Data", "Last", "Row", "Thm", "Quoted", "Foot", "Arr"]
        allowed = ["Title", "words\n\\end{itemize}", "Prose", "and"]
        got = at(text, refused + allowed)
        self.assertEqual([w for w in refused if got[w] is None], [])
        self.assertEqual({w: got[w] for w in allowed}, {w: None for w in allowed})
        self.assertIn("tabular environment (not prose)", got["Body"])
        self.assertEqual(got["Foot"], "in a footnote (not prose)")
        ends = commentmarks.check_ends(text, [text.index(w) + len(w) for w in ("Cell", "Data", "Row", "Prose")])
        self.assertEqual([where is None for where, _ in ends.values()], [True, True, True, False])

    def test_no_start_mark_at_the_start_of_an_items_text(self):
        # microtype's \leftprotrusion (added to \item, and to each paragraph in a list) reads the
        # first token of the text to set its letter into the margin; a mark there hides the letter
        text = ("\\begin{enumerate}\n\\item The first\n\\item[Term] Then more \\item \\textbf{Bold} b\n"
                "\\item One\n\n  Second paragraph\\par Third one\n\\end{enumerate}\n\nAfter the list\n")
        refused = ["The", "Then", "Bold", "One", "Second", "Third"]
        allowed = ["first", "more", "paragraph", "After"]
        got = at(text, refused + allowed)
        self.assertEqual({w: got[w] for w in allowed}, {w: None for w in allowed})
        for w in refused:
            self.assertIn("leftprotrusion", got[w] or "", w)
        ends = commentmarks.check_ends(text, [text.index(w) + len(w) for w in ("The", "Then")])
        self.assertTrue(all(reason is None for _, reason in ends.values()))   # an end mark may go after the word

    def test_files_read_where_the_text_is_not_prose_get_no_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = {"main.tex": "\\documentclass{article}\n\\input{defs}\n\\begin{document}\n"
                                 "\\begin{table}\\input{tab/t}\\end{table}\n\\input{chap}\n% \\input{gone}\n\\end{document}\n",
                     "defs.tex": "Def text\n", "tab/t.tex": "\\input{tab/rows}\n", "tab/rows.tex": "A & B\n",
                     "chap.tex": "\\input{sub}\n", "sub.tex": "Sub text\n", "gone.tex": "Gone\n"}
            for name, text in files.items():
                helpers.write(os.path.join(tmp, name), text)
            out = commentmarks.excluded_files(tmp, list(files), "main.tex")
            self.assertEqual(sorted(out), ["defs.tex", "tab/rows.tex", "tab/t.tex"])
            self.assertIn("in the preamble", out["defs.tex"])
            made = commentmarks.instrument(tmp, tmp, "main.tex", [], {}.get, files=list(files))
            self.assertEqual(sorted({made["words"]["files"][f]["file"] for f, _, _ in made["words"]["words"]}),
                             ["gone.tex", "sub.tex"])

    def test_word_end(self):
        text = "a \\emph{phrase here} and \\cite{k}, x$^2$-fold line\\\\ next word% c\nhyphen~\\ref{x} end.\\par"
        ends = {w: text[text.index(w):commentmarks.word_end(text, text.index(w))]
                for w in ("phrase", "here", "\\cite", "x$", "line", "word", "hyphen", "end")}
        self.assertEqual(ends, {"phrase": "phrase", "here": "here", "\\cite": "\\cite{k},", "x$": "x$^2$-fold",
                                "line": "line", "word": "word", "hyphen": "hyphen", "end": "end."})


class Instrument(unittest.TestCase):
    def test_marks_at_comment_ends_in_the_copy_only_and_skips_what_moved(self):
        with tempfile.TemporaryDirectory() as tmp:
            disk, copy = os.path.join(tmp, "disk"), os.path.join(tmp, "copy")
            text = "\\documentclass{article}\n\\begin{document}\nOne two \\cite{k} three $x$.\n\\end{document}\n"
            for d in (disk, copy):
                helpers.write(os.path.join(d, "main.tex"), text)
            base = anchor.text_id(text)
            thread = lambda i, word: {"id": "c-%d" % i, "status": "open", "anchor": {
                "type": "source", "file": "main.tex", "line": 3, "base": base,
                "start": text.index(word), "end": text.index(word) + len(word)}}
            threads = [thread(0, "two"), thread(1, "\\cite{k}"), thread(2, "x"), thread(3, "wo"), thread(4, "On"),
                       dict(thread(5, "One"), status="removed")]
            out = commentmarks.instrument(copy, disk, "main.tex", threads, {base: text}.get)
            self.assertEqual(out["ids"], {0: "c-0", 1: "c-1"})
            self.assertEqual({s["id"]: s["reason"] for s in out["skipped"]},
                             {"c-2": "in math", "c-3": "another comment ends at the same place",
                              "c-4": "not at a word's end (before `e`)"})
            with open(os.path.join(copy, "main.tex")) as handle:
                marked = handle.read()
            self.assertIn("One two\\rdpm{0} \\cite{k}\\rdpm{1} three", marked)
            self.assertTrue(marked.startswith("\\makeatletter\\input{rdpins.tex}\\makeatother\\documentclass"))
            with open(os.path.join(disk, "main.tex")) as handle:
                self.assertEqual(handle.read(), text)
            self.assertEqual(out["originals"]["main.tex"], text.encode())
            self.assertEqual(out["made"]["c-0"], {"file": "main.tex", "line": 3, "base": base,
                                                  "start": text.index("two"), "end": text.index("two") + 3})

    def test_a_comment_on_a_heading_ends_inside_its_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = "\\documentclass{article}\n\\begin{document}\n\\subsection{Between Scale and Capacity}\nText.\n\\end{document}\n"
            for d in ("disk", "copy"):
                helpers.write(os.path.join(tmp, d, "main.tex"), text)
            line = "\\subsection{Between Scale and Capacity}"
            t = {"id": "c-0", "status": "open", "anchor": {"type": "source", "file": "main.tex", "line": 3,
                                                          "base": anchor.text_id(text), "start": text.index(line),
                                                          "end": text.index(line) + len(line)}}
            out = commentmarks.instrument(os.path.join(tmp, "copy"), os.path.join(tmp, "disk"), "main.tex", [t],
                                          {anchor.text_id(text): text}.get)
            self.assertEqual(out["ids"], {0: "c-0"})
            with open(os.path.join(tmp, "copy", "main.tex")) as handle:
                self.assertIn("Capacity\\rdpm{0}}\n", handle.read())

    def test_word_marks_with_their_source_spans(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = "\\documentclass{article}\n\\begin{document}\nOne \\emph{two} $x$ three.\n\\end{document}\n"
            for d in ("disk", "copy"):
                helpers.write(os.path.join(tmp, d, "main.tex"), text)
            out = commentmarks.instrument(os.path.join(tmp, "copy"), os.path.join(tmp, "disk"), "main.tex", [], {}.get,
                                          files=["main.tex"])
            self.assertEqual(out["words"]["files"], [{"file": "main.tex", "base": anchor.text_id(text)}])
            self.assertEqual([text[s:e] for _, s, e in out["words"]["words"]], ["One", "two", "three."])
            with open(os.path.join(tmp, "copy", "main.tex")) as handle:
                # `two` has no end mark: after \\emph's brace comes its italic correction
                self.assertIn("\\rdw{0}One\\rdw{1} \\emph{\\rdw{2}two} $x$ \\rdw{4}three.\\rdw{5}\n", handle.read())

    def test_copy_that_differs_from_disk_gets_no_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = "\\documentclass{article}\n\\begin{document}\nOne two.\n\\end{document}\n"
            helpers.write(os.path.join(tmp, "disk", "main.tex"), text)
            helpers.write(os.path.join(tmp, "copy", "main.tex"), text.replace("One", "%% chapter build: One"))
            t = {"id": "c-0", "status": "open", "anchor": {"type": "source", "file": "main.tex", "line": 3,
                                                          "base": anchor.text_id(text), "start": text.index("two"), "end": text.index("two") + 3}}
            out = commentmarks.instrument(os.path.join(tmp, "copy"), os.path.join(tmp, "disk"), "main.tex", [t], {}.get,
                                          files=["main.tex"])
            self.assertEqual((out["ids"], out["words"]["words"]), ({}, []))
            self.assertIn("not the file on disk", out["skipped"][0]["reason"])

    def test_mark_for_needs_the_same_range_of_the_same_text(self):
        data = {"marks": {"c-1": {"file": "a.tex", "line": 2, "base": "b" * 40, "start": 5, "end": 9,
                                  "page": 1, "x": 10.0, "y": 20.0, "up": 8.0, "down": 3.0}}}
        t = {"id": "c-1", "anchor": {"type": "source", "file": "a.tex", "base": "b" * 40, "start": 5, "end": 9}}
        self.assertEqual(commentmarks.mark_for(data, t), {"page": 1, "x": 10.0, "y": 20.0, "up": 8.0, "down": 3.0})
        self.assertIsNone(commentmarks.mark_for(data, dict(t, anchor=dict(t["anchor"], base="c" * 40))))
        self.assertIsNone(commentmarks.mark_for(data, dict(t, anchor=dict(t["anchor"], start=6))))
        self.assertIsNone(commentmarks.mark_for(data, dict(t, id="c-2")))


class Select(unittest.TestCase):
    """A PDF selection -> its source range, by the word marks it holds."""
    TEXT = "Alpha beta $x+y$ gamma \\emph{delta}.\nNext line here.\n"

    def words(self, ends=True):
        text = self.TEXT
        spans = [(text.index(w), text.index(w) + len(w)) for w in ("Alpha", "beta", "gamma", "delta", "Next", "line", "here.")]
        # line 1 at y 700: Alpha 10-30, beta 35-50, [x+y 55-70], gamma 75-95, delta 100-120 (no end mark);
        # line 2 at y 688: Next 10-30, line 35-50, here. 55-75
        xs = [(10, 30), (35, 50), (75, 95), (100, None), (10, 30), (35, 50), (55, 75)]
        marks = []
        for k, (x0, x1) in enumerate(xs):
            y = 700 if k < 4 else 688
            marks.append([2 * k, 1, x0, y, 8, 3])
            if x1 is not None and ends:
                marks.append([2 * k + 1, 1, x1, y, 8, 3])
        data = {"files": [{"file": "a.tex", "base": anchor.text_id(text)}], "words": [[0, s, e] for s, e in spans],
                "marks": marks}
        return commentmarks.Words(data)

    def pick(self, a, b=None, words=None):
        p = lambda xy: {"page": 1, "x": xy[0], "y": xy[1]}
        got = (words or self.words()).select(p(a), p(b or a), {"a.tex": self.TEXT}.get)
        return self.TEXT[got["start"]:got["end"]] if "error" not in got else got["error"]

    def test_a_click_on_a_word_gives_that_word(self):
        self.assertEqual(self.pick((40, 702)), "beta")
        self.assertEqual(self.pick((12, 690)), "Next")
        self.assertEqual(self.pick((60, 686)), "here.")

    def test_a_selection_runs_from_its_first_word_to_its_last(self):
        self.assertEqual(self.pick((15, 702), (45, 702)), "Alpha beta")
        self.assertEqual(self.pick((45, 702), (20, 690)), "beta $x+y$ gamma \\emph{delta}.\nNext")
        self.assertEqual(self.pick((20, 690), (45, 702)), "beta $x+y$ gamma \\emph{delta}.\nNext")   # either way round

    def test_an_edge_without_a_word_mark_extends_outward(self):
        self.assertEqual(self.pick((60, 702)), "$x+y$")                    # a click on math: what lies between the words
        self.assertEqual(self.pick((60, 702), (80, 702)), "$x+y$ gamma")   # starts in math: back to beta's end
        self.assertEqual(self.pick((40, 702), (62, 702)), "beta $x+y$")    # ends in math: on to gamma's start
        self.assertEqual(self.pick((110, 702)), "delta}.")                 # no end mark: on to the next word's start
        # before a line's first word: from the word before (delta, with no end mark: from its start)
        self.assertEqual(self.pick((5, 690), (20, 690)), "delta}.\nNext")

    def test_no_word_no_range(self):
        self.assertEqual(self.pick((32, 702)), "no word there")            # a space
        self.assertIn("no marked line", self.pick((40, 600)))              # below the text (a figure, a margin)
        self.assertIn("no marked line", self.pick((40, 702), (40, 600)))
        other = self.words()
        other.files.append({"file": "b.tex", "base": "0" * 40})
        other.words[-1][0] = 1
        self.assertEqual(self.pick((40, 702), (60, 686), words=other), "the selection spans two source files")


FIXTURE = r"""\documentclass[11pt]{article}
\usepackage[a6paper,margin=1cm]{geometry}
\usepackage{amsthm}
\usepackage[hidelinks]{hyperref}
\usepackage{microtype}
\usepackage{booktabs}
\newtheorem{theorem}{Theorem}
\begin{document}
\section{A heading}
The first paragraph after a heading has no indent, and its words are long enough
to be hyphenated: incomprehensibilities, internationalization, electroencephalography.
A citation~\cite{a} and another \cite{b}, an \emph{emphasised phrase} and a
footnote\footnote{With some text in it.} in the middle.

\paragraph{Run-in.} The text after a run-in heading starts on its line.
\begin{itemize}
\item An item with words that wrap onto a second line of the narrow page.
\item[Label] Another item with a label.
\item The text of an item that starts with a T, which microtype sets into the margin.

To start a second paragraph in the item.
\end{itemize}
\begin{quote}
Quoted text, set narrower than the rest.
\end{quote}
An \emph{italic}. A word.\label{lab} and a final%
\par
\noindent Unindented words, a line\\ broken by hand, then $a+b$ math and
some text joined%
to its next line by a comment. A display
\[ a = b \]
and the text after it, then \emph{italic} words.
\begin{theorem}[Name] A theorem's words in italics.\end{theorem}
\begin{center}
\begin{tabular}{ll}\toprule Cell one & cell two \\ \midrule
cell three & cell four \\
\cmidrule(lr){1-2}
cell five & cell six \\ \bottomrule
\end{tabular}
\end{center}
\begin{thebibliography}{9}\bibitem{a} A.\bibitem{b} B.\end{thebibliography}
\end{document}
"""


class TexCase(unittest.TestCase):
    """Compiling a document with and without marks (no tests of its own; test_linemarks.py uses it too)."""

    def every_word(self, d, names):
        threads, texts = [], {}
        for name in names:
            with open(os.path.join(d, name)) as handle:
                text = handle.read()
            texts[anchor.text_id(text)] = text
            for m in commentmarks.WORD_START.finditer(text):
                threads.append({"id": "c-%d" % len(threads), "status": "open", "anchor": {
                    "type": "source", "file": name, "line": text.count("\n", 0, m.start()) + 1,
                    "base": anchor.text_id(text), "start": m.start(), "end": commentmarks.word_end(text, m.start())}})
        return threads, texts.get

    def compile(self, d, engine, texbuild=False):
        env = dict(os.environ, PATH=TEX + os.pathsep + os.environ["PATH"])
        if texbuild:
            command = [[sys.executable, os.path.join(ROOT, "reviewdesk", "texbuild.py"), "--engine", engine, "main.tex"]]
        else:
            command = [[engine, "-interaction=nonstopmode", "main.tex"]] * 2
        for c in command:
            proc = subprocess.run(c, cwd=d, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(proc.returncode, 0, proc.stdout.decode(errors="replace")[-2000:])
        return os.path.join(d, "main.pdf")

    def text(self, pdf, *args):
        return subprocess.run(["pdftotext"] + list(args) + [pdf, "-"], stdout=subprocess.PIPE, check=True).stdout

    def pages(self, pdf):
        out = subprocess.run(["pdfinfo", pdf], stdout=subprocess.PIPE, check=True).stdout.decode()
        return int(re.search(r"^Pages:\s+(\d+)", out, re.M).group(1))


@unittest.skipUnless(TEX, helpers.NO_TEX)
class Build(TexCase):
    """Word marks at every word of a document and comment marks at every word's end
    change nothing typeset; each sits where pdftotext's word starts or ends, and a
    selection in the PDF maps back to its source words."""

    def same_with_and_without(self, source, names, engine, texbuild=False):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        plain, marked = os.path.join(tmp, "plain"), os.path.join(tmp, "marked")
        shutil.copytree(source, plain)
        shutil.copytree(source, marked)
        threads, blob = self.every_word(marked, names)
        made = commentmarks.instrument(marked, source, "main.tex", threads, blob, files=names)
        self.assertGreater(len(made["ids"]), 20)
        self.assertGreater(len(made["words"]["words"]), 20)
        a, b = self.compile(plain, engine, texbuild), self.compile(marked, engine, texbuild)
        self.assertEqual(self.text(a), self.text(b), engine)
        self.assertEqual(self.text(a, "-bbox").replace(a.encode(), b""), self.text(b, "-bbox").replace(b.encode(), b""), engine)
        self.assertEqual(self.pages(a), self.pages(b))
        data = commentmarks.read(os.path.join(marked, "main.rdpin"), made, b)
        words = commentmarks.read_words(os.path.join(marked, "main.rdword"), made)
        return made, data, words, b

    def boxes(self, pdf):
        """pdftotext's words of page 1: {word: (x0, y0, x1, y1)} in PDF points from the bottom left."""
        bbox = self.text(pdf, "-bbox").decode()
        height = float(re.search(r'<page width="[\d.]+" height="([\d.]+)"', bbox).group(1))
        page = bbox.split("</page>")[0]
        return {m.group(5): (float(m.group(1)), height - float(m.group(4)), float(m.group(3)), height - float(m.group(2)))
                for m in re.finditer(r'xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)<', page)}

    def test_fixture_unchanged_and_marks_at_word_starts_and_ends(self):
        source = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, source)
        helpers.write(os.path.join(source, "main.tex"), FIXTURE)
        for engine in ("pdflatex", "lualatex"):
            made, data, words, pdf = self.same_with_and_without(source, ["main.tex"], engine)
            self.assertEqual(sorted(data["marks"]), sorted(made["ids"].values()), engine)   # every mark typeset once, placed
            check = commentmarks.verify(pdf, data)
            self.assertEqual((check["checked"], check["off"]), (len(made["ids"]), []), engine)
            starts = {m[0] // 2: m for m in words["marks"] if m[0] % 2 == 0}
            ends = {m[0] // 2: m for m in words["marks"] if m[0] % 2}
            self.assertEqual(len(starts), len(words["words"]), engine)   # every word typeset once
            # the positions read back: the word's start and end, on its baseline; the line's middle in its box
            box = self.boxes(pdf)
            quoted = next(i for i, (_, s, _e) in enumerate(words["words"]) if FIXTURE.startswith("Unindented", s))
            x0, y0, x1, y1 = box["Unindented"]
            self.assertAlmostEqual(starts[quoted][2], x0, delta=0.1)
            self.assertAlmostEqual(ends[quoted][2], x1, delta=0.1)
            b, page, x, y, up, down = starts[quoted]
            self.assertLess(abs(y - y0), 4)
            self.assertTrue(y0 <= y + (up - down) / 2 <= y1, (y, up, down, y0, y1))
            tid = next(t for t, m in data["marks"].items() if FIXTURE.startswith("Unindented", m["start"]))
            self.assertAlmostEqual(data["marks"][tid]["x"], x1, delta=0.1)
            # a click on a word, and a selection, in the PDF -> the source words
            index = commentmarks.Words(words)
            mid = lambda w: {"page": 1, "x": (box[w][0] + box[w][2]) / 2, "y": (box[w][1] + box[w][3]) / 2}
            pick = lambda a, b: index.select(mid(a), mid(b), {"main.tex": FIXTURE}.get)
            got = lambda a, b: FIXTURE[pick(a, b)["start"]:pick(a, b)["end"]]
            self.assertEqual(got("Unindented", "Unindented"), "Unindented")
            self.assertEqual(got("Unindented", "words,"), "Unindented words,")
            self.assertEqual(got("emphasised", "emphasised"), "emphasised")
            self.assertEqual(got("+", "+"), "$a+b$")   # math has no word mark: what lies between the words around it
            self.assertEqual(got("italic.", "italic."), "italic")   # `\emph{italic}.`: just the word, no `}.`
            self.assertEqual(got("final", "final"), "final")       # before a % comment that ends the paragraph

    def test_example_paper_unchanged(self):
        source = os.path.join(ROOT, "examples", "paper")
        made, data, words, _ = self.same_with_and_without(
            source, ["main.tex", "sections/intro.tex", "sections/method.tex", "sections/related.tex"], "pdflatex", texbuild=True)
        self.assertEqual(len(data["marks"]), len(made["ids"]))
        self.assertEqual(len([m for m in words["marks"] if m[0] % 2 == 0]), len(words["words"]))


if __name__ == "__main__":
    unittest.main()
