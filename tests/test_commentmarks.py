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
                                       "Item", "Plain", "Joined"]).items():
            self.assertIsNone(verdict, word)

    def test_unsafe_places(self):
        text = ("Mid-word ab here $x + y$ and \\(z\\) \\cite{key} \\label{lab} \\section{Title} \\caption{Cap}\n"
                "\\begin{verbatim}\nverb\n\\end{verbatim}\n\\begin{equation}\nqq\n\\end{equation}\n"
                "% a comment\nend%\nGlued \\foo Arg \\emph{x}y \\begin{minipage}{3cm} Mini \\end{minipage}"
                " \\footnote[2]{n} \\item[Opt] word{Grp\\verb|vv|")
        out = at(text, ["ord", "x + y", "z\\)", "key", "lab", "Title", "Cap", "verb\n", "qq", "a comment",
                        "Glued", "Arg", "y \\begin", "Mini", "[2]", "Opt", "Grp", "vv", "\\label", "$x", "{Grp",
                        "-word", "abel"])
        for word, verdict in out.items():
            self.assertIsNotNone(verdict, word)
        self.assertEqual(out["x + y"], "in math")
        self.assertEqual(out["key"], "in an argument of \\cite")
        self.assertIn("contents", out["Title"])
        self.assertIn("contents", out["Cap"])
        self.assertEqual(out["verb\n"], "in a verbatim environment")
        self.assertIn("comment", out["Glued"])
        self.assertIn("\\foo", out["Arg"])
        self.assertIn("command name", out["abel"])

    def test_preamble_of_main(self):
        text = "\\documentclass{article}\nPre\n\\begin{document}\nBody\n\\end{document}\nAfter\n"
        out = at(text, ["Pre", "Body", "After"], main=True)
        self.assertEqual((out["Pre"], out["Body"]), ("in the preamble", None))
        self.assertIsNotNone(out["After"])


class Instrument(unittest.TestCase):
    def test_marks_in_the_copy_only_and_skips_what_moved(self):
        with tempfile.TemporaryDirectory() as tmp:
            disk, copy = os.path.join(tmp, "disk"), os.path.join(tmp, "copy")
            text = "\\documentclass{article}\n\\begin{document}\nOne two \\cite{k} three $x$.\n\\end{document}\n"
            for d in (disk, copy):
                helpers.write(os.path.join(d, "main.tex"), text)
            base = anchor.text_id(text)
            thread = lambda i, word: {"id": "c-%d" % i, "status": "open", "anchor": {
                "type": "source", "file": "main.tex", "line": 3, "base": base,
                "start": text.index(word), "end": text.index(word) + len(word)}}
            threads = [thread(0, "two"), thread(1, "\\cite{k}"), thread(2, "x$"), thread(3, "wo"),
                       dict(thread(4, "One"), status="removed")]
            out = commentmarks.instrument(copy, disk, "main.tex", threads, {base: text}.get)
            self.assertEqual(out["ids"], ["c-0", "c-1"])
            self.assertEqual(sorted(s["id"] for s in out["skipped"]), ["c-2", "c-3"])
            with open(os.path.join(copy, "main.tex")) as handle:
                marked = handle.read()
            self.assertIn("One \\rdpm{0}two \\rdpm{1}\\cite{k}", marked)
            self.assertTrue(marked.startswith("\\makeatletter\\input{rdpins.tex}\\makeatother\\documentclass"))
            with open(os.path.join(disk, "main.tex")) as handle:
                self.assertEqual(handle.read(), text)
            self.assertEqual(out["originals"]["main.tex"], text.encode())
            self.assertEqual(out["made"]["c-0"], {"file": "main.tex", "line": 3, "base": base,
                                                  "start": text.index("two"), "end": text.index("two") + 3})

    def test_copy_that_differs_from_disk_gets_no_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = "\\documentclass{article}\n\\begin{document}\nOne two.\n\\end{document}\n"
            helpers.write(os.path.join(tmp, "disk", "main.tex"), text)
            helpers.write(os.path.join(tmp, "copy", "main.tex"), text.replace("One", "%% chapter build: One"))
            t = {"id": "c-0", "status": "open", "anchor": {"type": "source", "file": "main.tex", "line": 3,
                                                          "base": anchor.text_id(text), "start": text.index("two"), "end": text.index("two") + 3}}
            out = commentmarks.instrument(os.path.join(tmp, "copy"), os.path.join(tmp, "disk"), "main.tex", [t], {}.get)
            self.assertEqual(out["ids"], [])
            self.assertIn("not the file on disk", out["skipped"][0]["reason"])

    def test_mark_for_needs_the_same_range_of_the_same_text(self):
        data = {"marks": {"c-1": {"file": "a.tex", "line": 2, "base": "b" * 40, "start": 5, "end": 9,
                                  "page": 1, "x": 10.0, "y": 20.0}}}
        t = {"id": "c-1", "anchor": {"type": "source", "file": "a.tex", "base": "b" * 40, "start": 5, "end": 9}}
        self.assertEqual(commentmarks.mark_for(data, t), {"page": 1, "x": 10.0, "y": 20.0})
        self.assertIsNone(commentmarks.mark_for(data, dict(t, anchor=dict(t["anchor"], base="c" * 40))))
        self.assertIsNone(commentmarks.mark_for(data, dict(t, anchor=dict(t["anchor"], start=6))))
        self.assertIsNone(commentmarks.mark_for(data, dict(t, id="c-2")))


FIXTURE = r"""\documentclass[11pt]{article}
\usepackage[a6paper,margin=1cm]{geometry}
\usepackage{amsthm}
\usepackage[hidelinks]{hyperref}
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
\end{itemize}
\begin{quote}
Quoted text, set narrower than the rest.
\end{quote}
\noindent Unindented words, a line\\ broken by hand, then $a+b$ math and
some text joined%
to its next line by a comment.
\begin{theorem}[Name] A theorem's words in italics.\end{theorem}
\begin{center}
\begin{tabular}{ll} Cell one & cell two \\ cell three & cell four \end{tabular}
\end{center}
\begin{thebibliography}{9}\bibitem{a} A.\bibitem{b} B.\end{thebibliography}
\end{document}
"""


@unittest.skipUnless(TEX, helpers.NO_TEX)
class Build(unittest.TestCase):
    """Marks at every word start of a document change nothing typeset, and each
    sits where pdftotext's word starts."""

    def every_word(self, d, names):
        threads, texts = [], {}
        for name in names:
            with open(os.path.join(d, name)) as handle:
                text = handle.read()
            texts[anchor.text_id(text)] = text
            for m in re.finditer(r"(?<![^\s{~])\S", text):
                threads.append({"id": "c-%d" % len(threads), "status": "open", "anchor": {
                    "type": "source", "file": name, "line": text.count("\n", 0, m.start()) + 1,
                    "base": anchor.text_id(text), "start": m.start(), "end": m.start() + 1}})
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

    def same_with_and_without(self, source, names, engine, texbuild=False):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        plain, marked = os.path.join(tmp, "plain"), os.path.join(tmp, "marked")
        shutil.copytree(source, plain)
        shutil.copytree(source, marked)
        threads, blob = self.every_word(marked, names)
        made = commentmarks.instrument(marked, source, "main.tex", threads, blob)
        self.assertGreater(len(made["ids"]), 20)
        a, b = self.compile(plain, engine, texbuild), self.compile(marked, engine, texbuild)
        self.assertEqual(self.text(a), self.text(b), engine)
        self.assertEqual(self.text(a, "-bbox").replace(a.encode(), b""), self.text(b, "-bbox").replace(b.encode(), b""), engine)
        self.assertEqual(self.pages(a), self.pages(b))
        data = commentmarks.read(os.path.join(marked, "main.rdpin"), made, b)
        return made, data, b

    def test_fixture_unchanged_and_marks_at_word_starts(self):
        source = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, source)
        helpers.write(os.path.join(source, "main.tex"), FIXTURE)
        for engine in ("pdflatex", "lualatex"):
            made, data, pdf = self.same_with_and_without(source, ["main.tex"], engine)
            self.assertEqual(sorted(data["marks"]), sorted(made["ids"]), engine)   # every mark typeset once, placed
            check = commentmarks.verify(pdf, data)
            self.assertEqual((check["checked"], check["off"]), (len(made["ids"]), []), engine)
            # the position read back is the word's start on its baseline
            text = FIXTURE
            tid = next(t for t, m in data["marks"].items() if text[m["start"]:].startswith("Quoted"))
            bbox = self.text(pdf, "-bbox").decode()
            height = float(re.search(r'<page width="[\d.]+" height="([\d.]+)"', bbox).group(1))
            x0, y1 = (float(v) for v in re.search(r'xMin="([\d.]+)" yMin="[\d.]+" xMax="[\d.]+" yMax="([\d.]+)">Quoted<', bbox).groups())
            self.assertAlmostEqual(data["marks"][tid]["x"], x0, delta=0.1)
            self.assertLess(abs(data["marks"][tid]["y"] - (height - y1)), 4)   # the baseline, above the box's bottom

    def test_example_paper_unchanged(self):
        source = os.path.join(ROOT, "examples", "paper")
        made, data, _ = self.same_with_and_without(
            source, ["main.tex", "sections/intro.tex", "sections/method.tex", "sections/related.tex"], "pdflatex", texbuild=True)
        self.assertEqual(len(data["marks"]), len(made["ids"]))


if __name__ == "__main__":
    unittest.main()
