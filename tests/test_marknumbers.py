"""Mark numbers are per file: an edit changes the marked copy of the file edited only, and no
.aux line (bundle._mark, citemarks.mark_key)."""
import os
import shutil
import subprocess
import tempfile
import unittest

from reviewdesk import anchor, bundle
from tests import helpers

TEX_BIN = helpers.tex_bin()

MAIN = ("\\documentclass{article}\n\\usepackage{hyperref}\n\\begin{document}\n"
        "\\section{The Start}\\label{sec:start}\nOpening words \\cite{k} of the main file.\n\n"
        "\\input{a}\n\\input{b}\n"
        "\\section{The Main End}\\label{sec:end}\nClosing words \\cite{k}, see \\nameref{sec:b}.\n"
        "\\begin{thebibliography}{9}\\bibitem{k} K.\\end{thebibliography}\n\\end{document}\n")
A = ("\\section{First Part}\\label{sec:a}\nSome words in the first part \\cite{k}.\n\n"
     "\\subsection{Later in A}\\label{sec:a2}\nMore words here.\n")
B = "\\section{Second Part}\\label{sec:b}\nWords of the second part \\cite{k} with a comment.\n"
EDIT = ("Some words in", "Some more words in")


class MarkNumbers(unittest.TestCase):
    def mark(self, root, src, work, comments):
        """The build copy `src` of `root`, marked as a build marks it: {name: bytes}."""
        bundle.copy_tree(root, src, mirror=True)
        bundle._mark({"work_dir": work}, src, root, "main.tex", comments, True)
        out = {}
        for name in ("main.tex", "a.tex", "b.tex"):
            with open(os.path.join(src, name), "rb") as handle:
                out[name] = handle.read()
        return out

    def project(self, tmp):
        root = os.path.join(tmp, "project")
        for name, text in (("main.tex", MAIN), ("a.tex", A), ("b.tex", B)):
            helpers.write(os.path.join(root, name), text)
        start = B.index("comment")
        thread = {"id": "c-0", "status": "open", "anchor": {
            "type": "source", "file": "b.tex", "line": 2, "base": anchor.text_id(B), "start": start, "end": start + 7}}
        return root, ([thread], {anchor.text_id(B): B}.get)

    def test_an_inserted_word_leaves_the_other_files_marked_copies_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, comments = self.project(tmp)
            src, work = os.path.join(tmp, "src"), os.path.join(tmp, "work")
            before = self.mark(root, src, work, comments)
            self.assertIn(b"\\rdpm{", before["b.tex"])
            for name, data in before.items():   # every kind of mark in every file
                for macro in (b"\\rdw{", b"\\rdlm{", b"\\rdle{", b"\\rdcm{"):
                    self.assertIn(macro, data, name)
            helpers.write(os.path.join(root, "a.tex"), A.replace(*EDIT))
            after = self.mark(root, src, work, comments)
            self.assertNotEqual(before["a.tex"], after["a.tex"])
            self.assertEqual(before["main.tex"], after["main.tex"])
            self.assertEqual(before["b.tex"], after["b.tex"])

    @unittest.skipUnless(TEX_BIN, helpers.NO_TEX)
    def test_an_inserted_word_changes_no_aux_line(self):
        """The marks' numbers stay out of the .aux (nameref's heading titles), so a text edit
        that renumbers the marks of later headings needs no second pass."""
        env = dict(os.environ, PATH=TEX_BIN + os.pathsep + os.environ["PATH"])
        with tempfile.TemporaryDirectory() as tmp:
            root, comments = self.project(tmp)
            auxes = []
            for text in (A, A.replace(*EDIT)):
                helpers.write(os.path.join(root, "a.tex"), text)
                src = os.path.join(tmp, "src")
                shutil.rmtree(src, ignore_errors=True)
                marked = self.mark(root, src, os.path.join(tmp, "work"), comments)
                self.assertIn(b"\\section{\\rdlm{", marked["a.tex"])
                subprocess.run(["pdflatex", "-interaction=nonstopmode", "main.tex"], cwd=src, env=env,
                               stdout=subprocess.DEVNULL, check=True)
                with open(os.path.join(src, "main.aux")) as handle:
                    auxes.append(handle.read())
            self.assertIn("\\newlabel{sec:a2}{{2.1}{1}{Later in A}", auxes[0])
            self.assertNotIn("\\rd", auxes[0])
            self.assertEqual(auxes[0], auxes[1])


if __name__ == "__main__":
    unittest.main()
