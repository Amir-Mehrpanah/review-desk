import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from reviewdesk import citemarks, grounding
from tests import helpers

TEX = helpers.tex_bin()


class MarkText(unittest.TestCase):
    def test_marks_after_each_cite_counting_all_on_the_line(self):
        ids = {}
        out = citemarks.mark_text("a \\cite{x} b \\nocite{y} c \\citep[p.~3]{z,w}. % \\cite{q}\nnext", "f.tex", ids)
        self.assertEqual(out.split("\n")[0],
                         "a \\cite{x}\\rdcm{0} b \\nocite{y} c \\citep[p.~3]{z,w}\\rdcm{1}. % \\cite{q}")
        # nth counts every grounding.CITE match on the line, as grounding.py does
        self.assertEqual(ids, {0: ("f.tex", 1, 0), 1: ("f.tex", 1, 2)})

    def test_skips_verbatim_and_escaped_percent(self):
        ids = {}
        text = "50\\% \\cite{a}\n\\begin{verbatim}\n\\cite{b}\n\\end{verbatim}\n\\cite{c}"
        out = citemarks.mark_text(text, "f.tex", ids)
        self.assertIn("\\cite{a}\\rdcm{0}", out)
        self.assertIn("\n\\cite{b}\n", out)
        self.assertEqual([i[1] for i in ids.values()], [1, 5])

    def test_multicite_not_marked(self):
        ids = {}
        citemarks.mark_text("\\parencites{a}{b}", "f.tex", ids)
        self.assertEqual(ids, {})

    def test_project_macros_and_definitions_not_marked(self):
        ids = {}
        out = citemarks.mark_text("\\citeddotsgraphic{w}{x} \\newcommand{\\d}[1]{\\citenum{#1}} \\citet{k}", "f.tex", ids)
        self.assertEqual(ids, {0: ("f.tex", 1, 2)})
        self.assertTrue(out.endswith("\\citet{k}\\rdcm{0}"))

    def test_lines_unchanged_in_number(self):
        text = "x\n\\cite{a} \\cite{b}\n\ny"
        self.assertEqual(citemarks.mark_text(text, "f.tex", {}).count("\n"), text.count("\n"))


@unittest.skipUnless(TEX, helpers.NO_TEX)
class Build(unittest.TestCase):
    def build(self, body, engine="pdflatex"):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(d, "main.tex"), "w") as h:
            h.write("\\documentclass{article}\\usepackage{graphicx}\n\\begin{document}\n" + body +
                    "\n\\begin{thebibliography}{9}\\bibitem{a} A.\\bibitem{b} B.\\bibitem{c} C."
                    "\\end{thebibliography}\n\\end{document}\n")
        marked = citemarks.instrument(d, "main.tex", ["main.tex"])
        self.assertIn("main.tex", marked["originals"])
        env = dict(os.environ, PATH=TEX + os.pathsep + os.environ["PATH"])
        for _ in range(2):
            subprocess.run([engine, "-interaction=nonstopmode", "main.tex"], cwd=d, env=env,
                           stdout=subprocess.DEVNULL, check=True)
        pdf = os.path.join(d, "main.pdf")
        data = citemarks.read(os.path.join(d, "main.rdcite"), marked["ids"], pdf)
        return data, citemarks.verify(pdf, data), pdf

    def test_positions_are_the_label_ends(self):
        for engine in ("pdflatex", "lualatex"):
            data, check, pdf = self.build("Some text \\cite{a} more.\\newpage\nPara \\cite{b} end.", engine)
            self.assertEqual(data["unplaced"], 0)
            self.assertEqual([(m["line"], m["page"]) for m in data["marks"]], [(3, 1), (4, 2)])
            bbox = subprocess.run(["pdftotext", "-bbox", pdf, "-"], stdout=subprocess.PIPE, check=True).stdout.decode()
            words = re.findall(r'xMax="([\d.]+)" yMax="[\d.]+">(\[\d\])<', bbox)[:2]   # in-text labels
            for m, (x, _) in zip(data["marks"], words):
                self.assertAlmostEqual(m["x"], float(x), delta=0.1)
            self.assertEqual((check["off"], check["unusual"]), ([], []))

    def test_rotated_and_scaled(self):
        for engine in ("pdflatex", "lualatex"):
            data, check, _ = self.build("Plain \\cite{a} x.\n\n\\scalebox{0.5}{Scaled \\cite{b} x}\n\n"
                                        "\\rotatebox{90}{Rotated \\cite{c} x}", engine)
            self.assertEqual(len(data["marks"]), 3)
            self.assertEqual((check["checked"], check["off"], check["unusual"]), (3, [], []), engine)

    def test_object_stream_scan_is_the_page_walk(self):
        """The marks read from the object streams are those pypdf finds on the pages."""
        for engine in ("pdflatex", "lualatex"):
            _, _, pdf = self.build("Plain \\cite{a} x.\\newpage\n\\rotatebox{90}{Rotated \\cite{b} x}", engine)
            key = citemarks._stat_key(pdf)
            scanned = citemarks._scanned(*key)
            self.assertIsNotNone(scanned, engine)
            self.assertEqual(scanned, citemarks._walked(*key), engine)
            self.assertEqual(len(scanned), 2, engine)

    def test_without_object_streams_the_pages_are_walked(self):
        data, check, pdf = self.build("\\pdfobjcompresslevel=0 Plain \\cite{a} x.\\newpage\nMore \\cite{b} x.")
        self.assertIsNone(citemarks._scanned(*citemarks._stat_key(pdf)))
        self.assertEqual((len(data["marks"]), data["unplaced"]), (2, 0))
        self.assertEqual((check["off"], check["unusual"]), ([], []))

    def test_a_mark_the_scan_misses_is_read_from_the_pages(self):
        _, _, pdf = self.build("Plain \\cite{a} x \\cite{b}.", "lualatex")
        key = citemarks._stat_key(pdf)
        walked = citemarks._walked(*key)
        missing = dict(walked)
        missing.pop(("rdcm", 2))
        with mock.patch.object(citemarks, "_scanned", return_value=missing):
            self.assertEqual(sorted(citemarks.annotations(pdf)), [1])   # nothing wanted: the scan's
            self.assertEqual(citemarks.annotations(pdf, want=[1, 2]),
                             {k: rect[:2] for (kind, k), rect in walked.items() if kind == "rdcm"})


BBOX = (b'<page width="100.0" height="200.0">\n<word xMin="10.0" yMin="20.0" xMax="30.0" yMax="30.0">[1]</word>\n'
        b'</page>\n')


class SharedWords(unittest.TestCase):
    """pdftotext -bbox runs once per version of a PDF for all the checks of a build."""
    def setUp(self):
        citemarks._words.cache_clear()
        self.addCleanup(citemarks._words.cache_clear)
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        self.pdf = os.path.join(d, "doc.pdf")
        with open(self.pdf, "wb") as h:
            h.write(b"%PDF-1.5 one")
        self.calls = []

        def run(command, **kwargs):
            self.calls.append(command)
            return subprocess.CompletedProcess(command, 0, stdout=BBOX)
        for target, value in ((citemarks.subprocess, run), (citemarks.shutil, lambda name: "/usr/bin/" + name)):
            patch = mock.patch.object(target, "run" if target is citemarks.subprocess else "which", value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_one_run_for_every_check(self):
        from reviewdesk import commentmarks, linemarks
        cite = {"marks": [{"file": "f.tex", "line": 1, "nth": 0, "page": 1, "x": 30.0, "y": 172.0, "size": 10}]}
        self.assertEqual(citemarks.verify(self.pdf, cite)["off"], [])
        pin = {"marks": {"c-1": {"file": "f.tex", "line": 1, "page": 1, "x": 30.0, "y": 172.0}}}
        self.assertEqual(commentmarks.verify(self.pdf, pin)["off"], [])
        lines = {"files": {"f.tex": {"1": {"start": [1, 10.0, 180.0, 170.0], "end": [1, 30.0, 180.0, 170.0]}}}}
        self.assertEqual(linemarks.verify(self.pdf, lines), {"checked": 2, "off": []})
        self.assertEqual(citemarks.pdf_words(self.pdf), [[(10.0, 170.0, 30.0, 180.0, "[1]")]])
        self.assertEqual(len(self.calls), 1)

    def test_a_changed_pdf_is_read_again(self):
        citemarks.pdf_words(self.pdf)
        with open(self.pdf, "wb") as h:
            h.write(b"%PDF-1.5 changed")
        citemarks.pdf_words(self.pdf)
        self.assertEqual(len(self.calls), 2)

    def test_no_pdf_no_words(self):
        self.assertIsNone(citemarks.pdf_words(self.pdf + ".missing"))
        self.assertEqual(self.calls, [])


class Join(unittest.TestCase):
    def test_record_gets_its_marks(self):
        text = "Claim one \\cite{a}. Claim two \\cite{a}.\n"
        rec = {"file": "f.tex", "key": "a", "line": 1, "anchor": "Claim two \\cite{a}", "claim": "Claim two",
               "verdict": "grounded"}
        marks = {"marks": [{"file": "f.tex", "line": 1, "nth": 0, "page": 1, "x": 10, "y": 20, "size": 10},
                           {"file": "f.tex", "line": 1, "nth": 1, "page": 1, "x": 50, "y": 20, "size": 10}]}
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "g.json")
            import json
            json.dump({"citations": [rec]}, open(path, "w"))
            out = grounding.load(path, ["f.tex"], lambda n: text, marks=marks)
            self.assertEqual(out["citations"][0]["at"], [{"page": 1, "x": 50, "y": 20, "size": 10}])
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
