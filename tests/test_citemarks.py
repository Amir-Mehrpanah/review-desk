import os
import re
import shutil
import subprocess
import tempfile
import unittest

from reviewdesk import citemarks, grounding
from tests import helpers

TEX = helpers.tex_bin()


class MarkText(unittest.TestCase):
    def test_marks_after_each_cite_counting_all_on_the_line(self):
        ids = []
        out = citemarks.mark_text("a \\cite{x} b \\nocite{y} c \\citep[p.~3]{z,w}. % \\cite{q}\nnext", "f.tex", ids)
        self.assertEqual(out.split("\n")[0],
                         "a \\cite{x}\\rdcm{0} b \\nocite{y} c \\citep[p.~3]{z,w}\\rdcm{1}. % \\cite{q}")
        # nth counts every grounding.CITE match on the line, as grounding.py does
        self.assertEqual(ids, [("f.tex", 1, 0), ("f.tex", 1, 2)])

    def test_skips_verbatim_and_escaped_percent(self):
        ids = []
        text = "50\\% \\cite{a}\n\\begin{verbatim}\n\\cite{b}\n\\end{verbatim}\n\\cite{c}"
        out = citemarks.mark_text(text, "f.tex", ids)
        self.assertIn("\\cite{a}\\rdcm{0}", out)
        self.assertIn("\n\\cite{b}\n", out)
        self.assertEqual([i[1] for i in ids], [1, 5])

    def test_multicite_not_marked(self):
        ids = []
        citemarks.mark_text("\\parencites{a}{b}", "f.tex", ids)
        self.assertEqual(ids, [])

    def test_project_macros_and_definitions_not_marked(self):
        ids = []
        out = citemarks.mark_text("\\citeddotsgraphic{w}{x} \\newcommand{\\d}[1]{\\citenum{#1}} \\citet{k}", "f.tex", ids)
        self.assertEqual(ids, [("f.tex", 1, 2)])
        self.assertTrue(out.endswith("\\citet{k}\\rdcm{0}"))

    def test_lines_unchanged_in_number(self):
        text = "x\n\\cite{a} \\cite{b}\n\ny"
        self.assertEqual(citemarks.mark_text(text, "f.tex", []).count("\n"), text.count("\n"))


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
