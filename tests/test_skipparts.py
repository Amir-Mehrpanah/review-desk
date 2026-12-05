import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest

from reviewdesk import bundle, compile, skipparts
from tests import helpers

TEX_BIN = helpers.tex_bin()
TEX_PATH = [TEX_BIN] if TEX_BIN else []

MAIN = """\\documentclass{book}
\\input{includes/macros}
\\begin{document}
\\input{front}
\\mainmatter
\\input{chapters/intro}
% \\input{chapters/old}
\\include{chapters/two}
\\end{document}
"""


class SkipParts(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        files = {"main.tex": MAIN, "front.tex": "Front", "includes/macros.tex": "",
                 "chapters/intro.tex": "Intro \\input{chapters/intro/part}", "chapters/intro/part.tex": "Part",
                 "chapters/two.tex": "Two"}
        for name, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(self.d, name)) or self.d, exist_ok=True)
            with open(os.path.join(self.d, name), "w") as h:
                h.write(text)

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w") as h:
            h.write(text)

    def test_missing_lists_new_cites_and_refs_but_not_what_the_full_build_left_undefined(self):
        self.write("chapters/intro/part.tex", "See \\cite[p.~2]{old,new} and \\cref{sec:a,sec:b}, \\ref{TODO}. % \\cite{gone}")
        self.write("main.bbl", "\\entry{old}{article}{}\n")
        self.write("main.aux", "\\newlabel{sec:a}{{1}{1}}\n")
        self.write("main.log", "LaTeX Warning: Reference `TODO' on page 1 undefined on input line 3.\n")
        self.assertEqual(skipparts.missing(self.d, "main.tex", ["chapters/intro.tex"]), {"cites": ["new"], "labels": ["sec:b"]})
        self.write("main.bbl", "\\entry{old}{article}{}\n\\entry{new}{article}{}\n")
        self.write("main.aux", "\\newlabel{sec:a}{{1}{1}}\n\\newlabel{sec:b}{{2}{1}}\n")
        self.assertEqual(skipparts.missing(self.d, "main.tex", ["chapters/intro.tex"]), {"cites": [], "labels": []})

    def test_missing_reads_the_unit_from_the_source_and_the_outputs_from_the_full_build(self):
        full = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, full)
        self.write("chapters/intro/part.tex", "See \\cite{old,new}.")
        self.write("main.bbl", "\\entry{old}{article}{}\n\\entry{new}{article}{}\n")   # a local build's: not read
        with open(os.path.join(full, "main.bbl"), "w") as h:
            h.write("\\entry{old}{article}{}\n")
        self.assertEqual(skipparts.missing(self.d, "main.tex", ["chapters/intro.tex"], outputs=full), {"cites": ["new"], "labels": []})

    def test_bib_tool_is_the_full_builds(self):
        self.assertIsNone(skipparts.bib_tool(self.d, "main.tex"))
        self.write("main.aux", "\\citation{x}\n\\bibdata{refs}\n")
        self.assertEqual(skipparts.bib_tool(self.d, "main.tex"), "bibtex")
        self.write("main.run.xml", "<cmdline>\n<binary>biber</binary>\n</cmdline>")
        self.assertEqual(skipparts.bib_tool(self.d, "main.tex"), "biber")

    def test_the_page_learns_from_the_publish_log_that_a_skip_parts_build_runs_in_full(self):
        log = os.path.join(self.d, "b.log")
        self.write("b.log", "publish: skipping parts: references/references.bib changed since the last full build; "
                            "reran biber on the full build's citations (9.8 s)\n")
        self.assertIsNone(compile.full_build_reason(log))
        self.write("b.log", "publish: skipping parts: 1 citation (new) new since the last full build; running the full build instead\n"
                            "publish: copying a to b\n")
        self.assertEqual(compile.full_build_reason(log), "1 citation (new) new since the last full build")

    def test_undefined_reads_the_keys_and_labels_a_log_reports(self):
        self.write("main.log", "LaTeX Warning: Citation 'a:b' on page 3 undefined on input line 2.\n"
                               "LaTeX Warning: Reference `sec:x' on page 4 undefined on input line 9.\n")
        self.assertEqual(skipparts.undefined(os.path.join(self.d, "main.log")), {"a:b", "sec:x"})
        self.assertEqual(skipparts.undefined(os.path.join(self.d, "none.log")), set())

    def test_bib_changed_names_the_bib_files_that_differ_from_the_full_builds(self):
        full = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, full)
        os.makedirs(os.path.join(self.d, "refs"))
        self.write("refs/a.bib", "@book{x, year={1993}}")
        self.assertEqual(skipparts.bib_changed(full, self.d), ["refs/a.bib"])
        os.makedirs(os.path.join(full, "refs"))
        shutil.copy(os.path.join(self.d, "refs/a.bib"), os.path.join(full, "refs/a.bib"))
        self.assertEqual(skipparts.bib_changed(full, self.d), [])

    def test_a_local_builds_outputs_in_the_project_never_replace_the_builds(self):
        from reviewdesk import bundle
        build = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, build)
        with open(os.path.join(build, "main.bbl"), "w") as h:
            h.write("fresh")
        self.write("main.bbl", "stale")
        self.write("main.aux", "stale")
        self.write("fig.pdf", "%PDF figure")
        for mirror in (False, True):
            bundle.copy_tree(self.d, build, mirror=mirror, skip=bundle.STALE_OUTPUTS)
            with open(os.path.join(build, "main.bbl")) as h:
                self.assertEqual(h.read(), "fresh")
            self.assertFalse(os.path.exists(os.path.join(build, "main.aux")))
            self.assertTrue(os.path.exists(os.path.join(build, "fig.pdf")))

    def test_units_are_the_body_inputs_not_comments_or_preamble(self):
        self.assertEqual(skipparts.units(MAIN), [(3, "front.tex"), (5, "chapters/intro.tex"), (7, "chapters/two.tex")])

    def test_configured_names_units_and_refuses_anything_else(self):
        self.assertEqual(skipparts.configured(self.d, "main.tex", None), [])
        self.assertEqual(skipparts.configured(self.d, "main.tex", ["chapters/two", "./front.tex"]), ["chapters/two.tex", "front.tex"])
        for wrong in (["chapters/intro/part.tex"], ["includes/macros.tex"], ["chapters/old.tex"]):
            with self.assertRaises(ValueError):   # nested, preamble, commented out: no top-level part
                skipparts.configured(self.d, "main.tex", wrong)
        self.assertEqual(skipparts.kept(self.d, "main.tex", ["chapters/two.tex"]), ["front.tex", "chapters/intro.tex"])

    def test_missing_reads_every_kept_unit(self):
        self.write("chapters/two.tex", "\\cite{two}")
        self.write("chapters/intro/part.tex", "\\cite{intro}")
        self.assertEqual(skipparts.missing(self.d, "main.tex", ["front.tex", "chapters/intro.tex"])["cites"], ["intro"])
        self.assertEqual(skipparts.missing(self.d, "main.tex", ["chapters/intro.tex", "chapters/two.tex"])["cites"], ["intro", "two"])

    def test_restrict_keeps_line_count_and_comments_out_the_skipped_units(self):
        original = skipparts.restrict(self.d, "main.tex", ["front.tex", "chapters/two.tex"])
        self.assertEqual(original.decode(), MAIN)
        out = open(os.path.join(self.d, "main.tex")).read().split("\n")
        self.assertEqual(len(out), len(MAIN.split("\n")))
        self.assertTrue(out[3].startswith("%") and out[7].startswith("%"))
        self.assertEqual(out[5], "\\input{chapters/intro}")
        self.assertEqual(out[1], "\\input{includes/macros}")

    def test_restrict_refuses_an_unknown_unit(self):
        with self.assertRaises(ValueError):
            skipparts.restrict(self.d, "main.tex", ["chapters/none.tex"])


BIB = """@article{alpha, author={Ann Alpha}, title={The first title}, journal={J. One}, year={2001}}
@book{beta, author={Bob Beta}, title={A book}, publisher={Pub}, year={1999}}
@article{gamma, author={Gil Gamma}, title={Not cited yet}, journal={J. Two}, year={2010}}
"""
PREAMBLE = {"bibtex": ("\\documentclass{book}\n", "\\bibliographystyle{plain}\n\\bibliography{refs/refs}\n"),
            "biber": ("\\documentclass{book}\n\\usepackage[backend=biber]{biblatex}\n\\addbibresource{refs/refs.bib}\n",
                      "\\printbibliography\n")}


@unittest.skipUnless(TEX_BIN and shutil.which("pdftotext"), "no TeX or no pdftotext")
class Reruns(unittest.TestCase):
    def test_one_pass_unless_a_label_moved_then_its_new_number_and_skipped_parts_still_resolve(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        src = os.path.join(tmp, "proj")
        helpers.write(os.path.join(src, "main.tex"), "\\documentclass{book}\n\\usepackage{hyperref}\n\\usepackage{cleveref}\n"
                      "\\begin{document}\n\\input{a}\n\\input{b}\n\\end{document}\n")
        helpers.write(os.path.join(src, "b.tex"), "\\chapter{B}\\section{Bee}\\label{sec:b}\n")
        helpers.write(os.path.join(src, "a.tex"), "\\chapter{A}\\section{One}\\subsection{X}\\section{Two}"
                      "\\subsection{Y}\\label{sec:m} See \\cref{sec:m} and \\cref{sec:b}.\n")
        project = {"id": "t", "main": "main.tex", "latex_root": src,
                   "build": {"work_dir": os.path.join(tmp, "build"), "engine": "pdflatex", "commands": "auto", "path": TEX_PATH,
                             "skip": ["b.tex"]}}
        with contextlib.redirect_stderr(io.StringIO()):
            bundle.run_build(project, src)
            self.assertEqual(bundle.run_build(project, src, level="skip")["passes"], 1)   # nothing moved
            helpers.write(os.path.join(src, "a.tex"), "\\chapter{A}\\section{One}\\subsection{X}\\subsection{Y}"
                          "\\label{sec:m} See \\cref{sec:m} and \\cref{sec:b}.\n\\section{Two}\n")
            out = bundle.run_build(project, src, level="skip")
        text = " ".join(subprocess.run(["pdftotext", out["pdf"], "-"], stdout=subprocess.PIPE).stdout.decode().split())
        self.assertIn("See section 1.1.2 and section 2.1.", text)
        self.assertNotIn("Bee", text)   # b.tex skipped, its label from the full build
        self.assertEqual(out["passes"], 2)
        self.assertEqual(len(out["commands"]), 2)
        with open(os.path.join(project["build"]["work_dir"], "build.log"), "rb") as h:
            self.assertNotIn(b"multiply defined", h.read())


@unittest.skipUnless(TEX_BIN, helpers.NO_TEX)
@unittest.skipUnless(TEX_BIN and shutil.which("latexmk", path=TEX_BIN) and shutil.which("rsync"), "no latexmk beside pdflatex, or no rsync")
class BibFastPath(unittest.TestCase):
    """A changed .bib: the skip-parts build reruns the full build's bibliography tool, and its
    .bbl is the one a real full build writes; a key new to the kept parts still builds in full."""

    def project(self, tool):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        src = os.path.join(tmp, "proj")
        head, tail = PREAMBLE[tool]
        files = {"main.tex": head + "\\begin{document}\n\\input{chapters/a}\n\\input{chapters/b}\n" + tail + "\\end{document}\n",
                 "chapters/a.tex": "\\chapter{A}\\label{ch:a} See \\cite{alpha} and \\cite{beta}.\n",
                 "chapters/b.tex": "\\chapter{B} Back to Chapter~\\ref{ch:a} and \\cite{beta}.\n",
                 "refs/refs.bib": BIB}
        for name, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(src, name)), exist_ok=True)
            with open(os.path.join(src, name), "w") as h:
                h.write(text)
        project = {"id": "t", "main": "main.tex", "latex_root": src,
                   "build": {"work_dir": os.path.join(tmp, "build"), "engine": "pdflatex", "commands": "auto", "path": TEX_PATH,
                             "skip": ["chapters/b.tex"]}}
        return project, src

    def build(self, project, src, level="normal"):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            out = bundle.run_build(project, src, level=level)
        return out, said.getvalue()

    def check(self, tool):
        project, src = self.project(tool)
        self.build(project, src)
        def bbl(d):
            with open(os.path.join(project["build"]["work_dir"], d, "main.bbl"), encoding="utf-8") as h:
                return h.read()
        self.assertIn("The first title", bbl("src"))
        with open(os.path.join(src, "refs/refs.bib"), "w") as h:
            h.write(BIB.replace("The first title", "An edited title").replace("year={1999}", "year={2000}"))
        out, said = self.build(project, src, "skip")
        self.assertEqual(out["skipped"], ["chapters/b.tex"], said)
        self.assertIn("reran {} on the full build's citations".format(tool), said)
        fast = bbl("skip-src")
        self.assertIn("An edited title", fast)
        self.build(project, src)          # the real full build with the edited .bib
        self.assertEqual(fast, bbl("src"))
        # a key new to the kept parts: numbering changes, so the full build
        with open(os.path.join(src, "chapters/a.tex"), "a") as h:
            h.write("And \\cite{gamma}.\n")
        out, said = self.build(project, src, "skip")
        self.assertEqual((out["level"], out["skipped"]), ("normal", None))
        self.assertIn("skipping parts: 1 citation (gamma) new since the last full build; running the full build instead", said)

    def test_bibtex(self):
        self.check("bibtex")

    def test_a_citation_the_passes_leave_undefined_builds_in_full(self):
        """A key the full build's .bbl names but does not define for these parts (here a
        commented-out entry; with biblatex, an entry of another refsection) passes the
        check before the build; the pass reports it undefined, so the full build runs."""
        project, src = self.project("bibtex")
        self.build(project, src)
        with open(os.path.join(project["build"]["work_dir"], "src", "main.bbl"), "a") as h:
            h.write("% \\bibitem{ghost}\n")
        with open(os.path.join(src, "chapters/a.tex"), "a") as h:
            h.write("And \\cite{ghost}.\n")
        out, said = self.build(project, src, "skip")
        self.assertIn("skipping parts: 1 undefined without the skipped parts (ghost); running the full build instead", said)
        self.assertEqual((out["level"], out["skipped"]), ("normal", None))

    @unittest.skipUnless(os.environ.get("REVIEW_DESK_SLOW_TESTS") == "1", "slow: set REVIEW_DESK_SLOW_TESTS=1 to run")
    @unittest.skipUnless(TEX_BIN and shutil.which("biber", path=TEX_BIN), "no biber beside pdflatex")
    def test_biber(self):
        self.check("biber")


if __name__ == "__main__":
    unittest.main()
