import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from reviewdesk import onlypart
from tests import helpers

TEX_BIN = helpers.tex_bin()

WORDS = "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor incididunt. "
FILL = "\n\n".join(WORDS * 6 for _ in range(7))

MAIN = """\\documentclass[openright]{book}
\\usepackage{amsmath}
\\input{pre}
\\begin{document}
\\frontmatter
\\INC{front}
\\tableofcontents
\\mainmatter
\\INC{chapters/one}
\\INC{chapters/two}
\\INC{chapters/three}
\\end{document}
"""
FILES = {
    "pre.tex": "\\newcommand\\thing{thing}\n",
    "front.tex": "\\chapter{Preface}\nA short preface.\n",
    "chapters/one.tex": "\\chapter{One}\\label{ch:one}\n\\section{First}\\label{sec:one}\n" + FILL +
                        "\n\\begin{equation}a=b\\label{eq:one}\\end{equation}\n"
                        "\\begin{figure}[p]\\centering\\rule{3cm}{3cm}\\caption{A float of one}\\label{fig:one}\\end{figure}\n" +
                        FILL + "\\footnote{" + WORDS * 3 + "}\n",
    "chapters/two.tex": "\\chapter{Two}\\label{ch:two}\nAs in \\cref{ch:one}.\n\\input{chapters/two/sec}\n",
    "chapters/two/sec.tex": "\\section{Second}\\label{sec:two}\nSee chapter~\\ref{ch:one}, \\eqref{eq:one} and "
                            "figure~\\ref{fig:one}.\n" + FILL +
                            "\n\\begin{equation}c=d\\label{eq:two}\\end{equation}\n"
                            "\\begin{figure}[t]\\centering\\rule{2cm}{2cm}\\caption{Two}\\label{fig:two}\\end{figure}\n" + FILL + "\n",
    "chapters/three.tex": "\\chapter{Three}\\label{ch:three}\n" + FILL + "\n",
}
FILES["chapters/two.tex"] = FILES["chapters/two.tex"].replace("\\cref", "\\ref")


def tree(d, files):
    for name, text in files.items():
        helpers.write(os.path.join(d, name), text)


def read(path):
    with open(path, encoding="utf-8", errors="replace") as h:
        return h.read()


def digest(d):
    out = {}
    for top, _, files in os.walk(d):
        for f in files:
            with open(os.path.join(top, f), "rb") as h:
                out[os.path.relpath(os.path.join(top, f), d)] = hashlib.sha1(h.read()).hexdigest()
    return out


def build_key(d, inputs):
    """The exact key of a build of directory `d`: every file's path and bytes (the probe and the
    instrumented main file included) and the build's other inputs (TeX bin, passes, command)."""
    h = hashlib.sha256(repr(inputs).encode())
    for top, dirs, files in os.walk(d):
        dirs.sort()
        h.update(b"\0dir\0%s\0" % os.path.relpath(top, d).encode())
        for f in sorted(files):
            path = os.path.join(top, f)
            with open(path, "rb") as handle:
                data = handle.read()
            h.update(b"\0%s\0%d\0" % (os.path.relpath(path, d).encode(), len(data)) + data)
    return h.hexdigest()


class Parsing(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        tree(self.d, {"a.tex": "A \\input{b}", "b.tex": "B", "c.txt": "C", "c.txt.tex": "C2", "pre.tex": ""})

    def parts(self, body, preamble=""):
        helpers.write(os.path.join(self.d, "main.tex"),
                      "\\documentclass{book}\n" + preamble + "\\begin{document}\n" + body + "\n\\end{document}\n")
        return onlypart.parts(self.d, "main.tex")

    def test_recognised_forms_and_how_names_resolve(self):
        found = self.parts("\\input{a}\n  \\include {b}  % note\n\\input{a.tex}\n\\input{c.txt}")
        self.assertEqual([(p.index, p.kind, p.file) for p in found],
                         [(1, "input", "a.tex"), (2, "include", "b.tex"), (3, "input", "a.tex"), (4, "input", "c.txt.tex")])
        self.assertEqual(found[0].files, frozenset({"a.tex", "b.tex"}))
        self.assertEqual(found[0].line, 2)

    def test_inclusions_in_a_group_an_environment_or_with_other_code_are_no_parts(self):
        found = self.parts("\\begin{figure}\n\\input{a}\n\\end{figure}\n{\n\\input{b}\n}\nText \\input{b}\n\\input{b}\\input{b}\n% \\input{gone}")
        self.assertEqual([p.index for p in found], [0])
        self.assertEqual(found[0].files, frozenset({"a.tex", "b.tex"}))

    def test_anything_unrecognised_is_unsupported(self):
        for body in ("\\input b", "\\input{\\dir/b}", "\\subfile{b}", "\\import{.}{b}", "\\subimport{.}{b}",
                     "\\InputIfFileExists{b}{}{}", "\\input{missing}", "\\include{b.tex}", "\\makeatletter\\@input{b}",
                     "\\input@path", "\\includestandalone{b}", "{\\input{a}", "\\begin{figure}", "}"):
            with self.subTest(body=body), self.assertRaises(onlypart.Unsupported):
                self.parts(body)
        helpers.write(os.path.join(self.d, "b.tex"), "\\input b")   # in a part's file as well
        with self.assertRaises(onlypart.Unsupported):
            self.parts("\\input{a}")

    def test_preamble_and_commands_with_longer_names_are_not_parts(self):
        found = self.parts("\\includegraphics{x}\\inputencoding{utf8}\n\\input{a}", preamble="\\input{pre}\n\\includeonly{a}\n")
        self.assertEqual([p.file for p in found], ["a.tex"])

    def test_plan_says_why_a_full_build_is_needed(self):
        self.parts("\\input{a}\n\\input{b}\n\\begin{figure}\\input{c.txt}\\end{figure}")
        full = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, full)
        cases = [(["a.tex"], "pdflatex", "LuaLaTeX"), (["pre.tex"], "lualatex", "no top-level part"),
                 (["main.tex"], "lualatex", "no top-level part"), (["c.txt.tex"], "lualatex", "no top-level part"),
                 (["a.tex", "b.tex"], "lualatex", "in 2 top-level parts"), (["b.tex"], "lualatex", "in 2 top-level parts"),
                 (["a.tex"], "lualatex", "no probe records"), ([], "lualatex", "no edited file")]
        for edited, engine, why in cases:
            with self.subTest(edited=edited):
                p = onlypart.plan(self.d, "main.tex", edited, full, engine)
                self.assertIsNone(p.dest)
                self.assertIn(why, p.reason)


@helpers.needs_tex("lualatex")
class Builds(unittest.TestCase):
    """Full build (instrumented) vs the edited-part build of the same edited source."""

    FULL = ["lualatex", "-interaction=nonstopmode", "main.tex"]   # run 3 times: a full build
    PASSES = 3

    @classmethod
    def setUpClass(cls):
        # the full builds made so far, by build_key: many tests build the same source in full
        cls.cache = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, cls.cache)

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.env = dict(os.environ, PATH=TEX_BIN + os.pathsep + os.environ.get("PATH", ""))

    def tex(self, cwd, command):
        subprocess.run(command, cwd=cwd, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)

    def full_build(self, src, name):
        """The instrumented full build of `src` in self.d/name: a copy of the cached build of the
        same instrumented tree when there is one."""
        d = os.path.join(self.d, name)
        shutil.copytree(src, d, ignore=shutil.ignore_patterns(onlypart.OUTPUT_DIR, "*-onlypart.tex"))
        self.assertIsNone(onlypart.instrument(d, "main.tex"))
        cached = os.path.join(self.cache, build_key(d, [TEX_BIN, self.PASSES] + self.FULL))
        if os.path.isdir(cached):
            shutil.rmtree(d)
            shutil.copytree(cached, d)
            return d
        for _ in range(self.PASSES):
            self.tex(d, self.FULL)
        shutil.copytree(d, cached)
        return d

    def source(self, inc, files=FILES, main=MAIN):
        src = os.path.join(self.d, "src")
        tree(src, dict(files, **{"main.tex": main.replace("INC", inc)}))
        return src

    def run_partial(self, src, full, edited):
        """The partial build of the edited source: (plan, its output directory, check's verdict)."""
        p = onlypart.plan(src, "main.tex", edited, full, "lualatex")
        self.assertIsNone(p.reason)
        out = os.path.join(src, onlypart.OUTPUT_DIR)
        onlypart.seed(full, out, "main.tex")
        self.tex(src, onlypart.command(p.dest, onlypart.OUTPUT_DIR, "main.tex"))
        return p, out, onlypart.check(full, out, "main.tex", p.part)

    def partial(self, src, full, edited):
        p, out, why = self.run_partial(src, full, edited)
        self.assertIsNone(why)
        return p, out

    @staticmethod
    def text(d, last=None):
        """The PDF's text in `d`, up to PDF page `last`."""
        return subprocess.run(["pdftotext"] + (["-l", str(last)] if last else []) + [os.path.join(d, "main.pdf"), "-"],
                              stdout=subprocess.PIPE).stdout.decode()

    @staticmethod
    def labels(d, keys):
        text = read(os.path.join(d, "main.aux"))
        for top, _, files in os.walk(d):   # an \include's .aux
            for f in files:
                if f.endswith(".aux") and f != "main.aux":
                    text += read(os.path.join(top, f))
        return {k: re.search(r"\\newlabel\{%s\}\{(\{[^}]*\}\{[^}]*\})" % re.escape(k), text).group(1) for k in keys}

    def edit(self, src, name, old, new):
        path = os.path.join(src, name)
        text = read(path)
        self.assertIn(old, text)
        helpers.write(path, text.replace(old, new, 1))

    def check_part(self, inc):
        src = self.source(inc)
        before = self.full_build(src, "full")
        self.edit(src, "chapters/two/sec.tex", "Lorem", "Loremx")
        kept = digest(before)
        p, out = self.partial(src, before, ["chapters/two/sec.tex"])
        self.assertEqual(p.part.name, "chapters/two")
        self.assertEqual(digest(before), kept)          # the full build's outputs are never written
        after = self.full_build(src, "after")             # the full build of the same edited source
        keys = ["ch:two", "sec:two", "eq:two", "fig:two"]
        self.assertEqual(self.labels(out, keys), self.labels(after, keys))   # numbers and page numbers
        full_rec = onlypart.records(after, "main.tex")[1][p.part.index]
        mine = onlypart.records(out, "main.tex")[1][p.part.index]
        self.assertEqual((mine[0], mine[3]), (full_rec[0], full_rec[3]))    # first and last page numbers
        self.assertGreater(mine[0], 1)
        # the parts before it run as in the full build, the parts after it are left out
        self.assertEqual(sorted(onlypart.records(out, "main.tex")[1]), list(range(1, p.part.index + 1)))
        if shutil.which("pdftotext"):   # every page up to the part's last one: the full build's
            self.assertEqual(self.text(out), self.text(after, full_rec[4]))
        log = read(os.path.join(out, "main.log"))
        self.assertNotRegex(log, r"Reference `[^']*' on page \S+ undefined")
        toc = lambda d: [l for l in read(os.path.join(d, "main.toc")).split("\n") if "{Two}" in l or "Second" in l]
        self.assertEqual(toc(out), toc(after))
        return src, before, after

    def test_input_document(self):
        src, before, _ = self.check_part("input")
        # a full build after the partial one reads only its own outputs: unchanged
        kept = digest(before)
        self.tex(before, ["lualatex", "-interaction=nonstopmode", "main.tex"])
        self.assertEqual({k: v for k, v in digest(before).items() if k.endswith((".aux", ".toc"))},
                         {k: v for k, v in kept.items() if k.endswith((".aux", ".toc"))})

    def test_include_document(self):
        self.check_part("include")

    def test_front_matter_part(self):
        src = self.source("input")
        before = self.full_build(src, "full")
        self.edit(src, "front.tex", "short", "shortx")
        p, out = self.partial(src, before, ["front.tex"])
        rec = onlypart.records(before, "main.tex")[1][p.part.index]
        self.assertEqual(onlypart.records(out, "main.tex")[1][p.part.index][0], rec[0])

    # ---- what the part reads back from the .aux: the full build's, or a full build is needed

    def needs_full(self, inc, name, old, new, why):
        """An edit of `name` whose result the one pass cannot get right: check says why."""
        src = self.source(inc)
        full = self.full_build(src, "full")
        self.edit(src, name, old, new)
        p, out, reason = self.run_partial(src, full, [name])
        self.assertIsNotNone(reason)
        self.assertIn(why, reason)
        return out

    def test_a_new_label_before_an_existing_one_needs_a_full_build(self):
        """one pass with the full build's .aux: "(??)" for the new label and the old number for
        eq:two (2.1, the full build's 2.2): its \\newlabel lines differ from the full build's"""
        for inc in ("input", "include"):   # an \\include's lines are in its own .aux
            with self.subTest(inc=inc):
                out = self.needs_full(inc, "chapters/two/sec.tex", "\n\\begin{equation}c=d",
                                      "\n\\begin{equation}x=y\\label{eq:new}\\end{equation}"
                                      "See (\\ref{eq:new}) and (\\ref{eq:two}).\n\\begin{equation}c=d",
                                      "written at shipout")
                if shutil.which("pdftotext"):
                    self.assertIn("See (??) and (2.1).", self.text(out))   # what the one pass printed
                shutil.rmtree(self.d)
                os.makedirs(self.d)

    def test_a_new_citation_needs_a_full_build(self):
        self.needs_full("input", "chapters/two/sec.tex", "See chapter", "As \\cite{newkey} says. See chapter",
                        "written at once")

    def test_a_new_contents_line_needs_a_full_build(self):
        self.needs_full("input", "chapters/two/sec.tex", "\n\\begin{equation}c=d", "\n\\section{Extra}\n\\begin{equation}c=d",
                        "written at shipout")

    def test_a_part_that_ends_elsewhere_needs_a_full_build(self):
        """one more page at the end of chapter one: the material after it moves in a full build
        (the pages of chapter two's labels, which earlier material may show), while chapter
        one's own .aux lines stay the same"""
        end = "\\footnote{" + WORDS * 3 + "}\n"
        self.needs_full("input", "chapters/one.tex", end, end + "\\clearpage A page more.\n", "counters where it ends")

    def test_a_longer_end_on_a_page_shared_with_later_material_needs_a_full_build(self):
        """chapter two's last page also holds chapter three's start: a longer last paragraph
        moves chapter three in a full build; a word that keeps the lines does not"""
        files = dict(FILES, **{"chapters/three.tex": "No page break before this part. " + WORDS})
        src = self.source("input", files)
        full = self.full_build(src, "full")
        self.assertEqual(onlypart.records(full, "main.tex")[1][3][5], 1)   # shared end
        self.edit(src, "chapters/two/sec.tex", "Lorem", "Loremx")
        self.partial(src, full, ["chapters/two/sec.tex"])
        self.edit(src, "chapters/two/sec.tex", FILL + "\n", FILL + " " + WORDS * 3 + "\n")
        reason = self.run_partial(src, full, ["chapters/two/sec.tex"])[2]
        self.assertIn("what it leaves there changed", reason or "")

    def test_the_last_part_sharing_its_last_page_with_main_file_material(self):
        """the last part: nothing left out, so the material after it (main-file material on its
        last page) ran in full; the result is exact when the .aux lines written after it are
        the full build's, and a full build is needed when they are not"""
        main = ("\\documentclass{article}\n\\begin{document}\n\\input{one}\n\\input{two}\n"
                "Closing words\\label{closing}.\n\\end{document}\n")
        src = self.source("input", {"one.tex": "One text, closing on page \\pageref{closing}.\n",
                                    "two.tex": "\\clearpage Two text.\n"}, main)
        full = self.full_build(src, "full")
        self.assertEqual(onlypart.records(full, "main.tex")[1][2][5], 1)   # shared with the closing words
        self.edit(src, "two.tex", "Two text", "Two longer text")
        p, out = self.partial(src, full, ["two.tex"])
        if shutil.which("pdftotext"):
            self.assertEqual(self.text(out), self.text(self.full_build(src, "after")))
        self.edit(src, "two.tex", "Two longer text.", "Two text." + "\n\n" + FILL + "\n\n" + FILL)
        reason = self.run_partial(src, full, ["two.tex"])[2]
        self.assertIn("material after it changed", reason or "")   # the closing label's page

    # ---- the state the part starts in: the full build's, whatever the parts before it set

    def test_the_state_left_by_the_parts_before_the_part_carries_over(self):
        """glossaries' first use, a macro and a counter defined in an earlier part, \\appendix
        and \\pagenumbering there: the part starts in the full build's state (counters restored
        from checkpoints with the earlier parts left out printed "neural network (NN)" where the
        full build prints "NN", and failed on the macro and the counter)"""
        main = ("\\documentclass{article}\n\\usepackage[acronym]{glossaries}\n\\setacronymstyle{long-short}\n"
                "\\newacronym{nn}{NN}{neural network}\n\\begin{document}\n"
                "\\input{one}\n\\input{two}\n\\input{three}\n\\end{document}\n")
        files = {"one.tex": "\\section{One}First \\gls{nn}.\\newcommand\\later{LATERMACRO}\\newcounter{thm}\n"
                            "\\appendix\\pagenumbering{roman}\n",
                 "two.tex": "\\clearpage\\section{Two}\\label{s:two}Then \\gls{nn}, \\later, "
                            "\\stepcounter{thm}THM\\thethm, on page \\thepage.\n",
                 "three.tex": "\\clearpage\\section{Three}Last.\n"}
        src = self.source("input", files, main)
        full = self.full_build(src, "full")
        self.edit(src, "two.tex", "Then", "And then")
        p, out = self.partial(src, full, ["two.tex"])
        after = self.full_build(src, "after")
        if shutil.which("pdftotext"):
            text = self.text(out)
            self.assertIn("And then NN, LATERMACRO, THM1, on page ii.", text)
            self.assertIn("A\n\nTwo", text)   # \\appendix
            self.assertEqual(text, self.text(after, onlypart.records(after, "main.tex")[1][2][4]))

    def test_a_part_that_does_not_start_on_a_page_of_its_own(self):
        """the parts before it run as in the full build: its first page, shared with the
        material before it, is the full build's"""
        files = dict(FILES, **{"chapters/three.tex": "No page break before this part. " + WORDS})
        src = self.source("input", files)
        full = self.full_build(src, "full")
        self.edit(src, "chapters/three.tex", "No page", "Nox page")
        p, out = self.partial(src, full, ["chapters/three.tex"])
        after = self.full_build(src, "after")
        self.assertEqual(onlypart.records(after, "main.tex")[1][p.part.index][2], 0)   # not fresh
        if shutil.which("pdftotext"):
            self.assertEqual(self.text(out), self.text(after))

    def test_a_part_after_main_file_material_on_its_page(self):
        """main-file material before the first part (a title, say) on that part's first page"""
        main = ("\\documentclass{article}\n\\begin{document}\nSome title words typeset first.\n"
                "\\input{one}\n\\input{two}\n\\end{document}\n")
        src = self.source("input", {"one.tex": "One text.\n", "two.tex": "\\clearpage Two text.\n"}, main)
        full = self.full_build(src, "full")
        self.edit(src, "one.tex", "One text", "One edited text")
        p, out = self.partial(src, full, ["one.tex"])
        self.assertEqual(sorted(onlypart.records(out, "main.tex")[1]), [1])   # material 0: no record; two left out
        if shutil.which("pdftotext"):
            self.assertIn("Some title words typeset first. One edited text.", self.text(out))

    def test_main_file_material_after_the_parts_is_not_the_part_s(self):
        """main-file material after the last part (a bibliography, say) follows the kept part
        at once in the partial build: its pages are not the part's (its last page is the full
        build's)"""
        main = ("\\documentclass{article}\n\\begin{document}\n\\input{one}\n\\input{two}\n"
                "\\clearpage Closing words.\\clearpage More closing words.\n\\end{document}\n")
        src = self.source("input", {"one.tex": "One text.\n", "two.tex": "\\clearpage Two text.\n"}, main)
        full = self.full_build(src, "full")
        self.edit(src, "one.tex", "One text", "One edited text")
        p, out = self.partial(src, full, ["one.tex"])
        self.assertEqual(onlypart.records(out, "main.tex")[1][1][3], 1)

    # ---- the part alone (the alone level): a preview with the full build's numbers

    def run_alone(self, src, full, edited):
        """The alone build of the edited source: (decision, its output directory, check_alone's
        verdict), or (decision, None, alone's reason)."""
        d = onlypart.decide(src, "main.tex", edited, full, "lualatex")
        self.assertIsNone(d.reason)
        counters, why = onlypart.alone(d, full, "main.tex")
        if why:
            return d, None, why
        dest = onlypart.write_alone(src, "main.tex", d, counters, "main-alone.tex")
        self.assertEqual(read(os.path.join(src, dest)).count("\n"), read(os.path.join(src, "main.tex")).count("\n"))
        out = os.path.join(src, onlypart.OUTPUT_DIR)
        onlypart.seed(full, out, "main.tex")
        self.tex(src, onlypart.command(dest, onlypart.OUTPUT_DIR, "main.tex"))
        return d, out, onlypart.check_alone(full, out, "main.tex", d.part)

    def test_the_part_alone(self):
        """only the part's pages, its numbers, page numbers and references the full build's; the
        parts before and after it never read"""
        for inc in ("input", "include"):
            with self.subTest(inc=inc):
                src = self.source(inc)
                before = self.full_build(src, "full-" + inc)
                self.edit(src, "chapters/two/sec.tex", "Lorem", "Loremx")
                d, out, why = self.run_alone(src, before, ["chapters/two/sec.tex"])
                self.assertIsNone(why)
                self.assertEqual(d.part.name, "chapters/two")
                after = self.full_build(src, "after-" + inc)
                keys = ["ch:two", "sec:two", "eq:two", "fig:two"]
                self.assertEqual(self.labels(out, keys), self.labels(after, keys))
                full_rec = onlypart.records(after, "main.tex")[1][d.part.index]
                mine = onlypart.records(out, "main.tex")[1]
                self.assertEqual(sorted(mine), [d.part.index])   # no other part read
                self.assertEqual((mine[d.part.index][0], mine[d.part.index][3]), (full_rec[0], full_rec[3]))
                self.assertEqual(mine[d.part.index][1], 1)   # the part's first page is the PDF's first
                log = read(os.path.join(out, "main.log"))
                self.assertNotIn("A short preface", log)
                self.assertNotRegex(log, r"Reference `[^']*' on page \S+ undefined")
                if shutil.which("pdftotext"):   # the full build's pages of the part
                    first, last = full_rec[1], full_rec[4]
                    full_pages = subprocess.run(["pdftotext", "-f", str(first), "-l", str(last),
                                                 os.path.join(after, "main.pdf"), "-"], stdout=subprocess.PIPE).stdout.decode()
                    self.assertEqual(self.text(out), full_pages)
                shutil.rmtree(src)

    def test_a_part_that_does_not_start_on_a_page_of_its_own_is_not_built_alone(self):
        files = dict(FILES, **{"chapters/three.tex": "No page break before this part. " + WORDS})
        src = self.source("input", files)
        full = self.full_build(src, "full")
        self.edit(src, "chapters/three.tex", "No page", "Nox page")
        _, out, why = self.run_alone(src, full, ["chapters/three.tex"])
        self.assertIsNone(out)
        self.assertIn("first page also holds earlier material in the full build", why)

    def test_what_the_parts_left_out_set_differs_alone(self):
        """the state the parts before set (an acronym's first use, a macro): not there alone; a
        macro of a part left out is a TeX error (bundle.run_build then builds the edited part
        only); its first page and numbers are still the full build's"""
        main = ("\\documentclass{article}\n\\usepackage[acronym]{glossaries}\n\\setacronymstyle{long-short}\n"
                "\\newacronym{nn}{NN}{neural network}\n\\begin{document}\n"
                "\\input{one}\n\\input{two}\n\\input{three}\n\\end{document}\n")
        files = {"one.tex": "\\section{One}First \\gls{nn}.\\newcommand\\later{LATERMACRO}\n",
                 "two.tex": "\\clearpage\\section{Two}\\label{s:two}Then \\gls{nn}, on page \\thepage.\n",
                 "three.tex": "\\clearpage\\section{Three}Last.\n"}
        src = self.source("input", files, main)
        full = self.full_build(src, "full")
        self.edit(src, "two.tex", "Then", "And then")
        _, out, why = self.run_alone(src, full, ["two.tex"])
        self.assertIsNone(why)
        if shutil.which("pdftotext"):
            text = self.text(out)
            self.assertIn("And then neural network (NN), on page 2.", text)   # the full build: "NN"
            self.assertNotIn("First", text)
        self.edit(src, "two.tex", "And then", "And then \\later")
        _, out, why = self.run_alone(src, full, ["two.tex"])
        self.assertIn("! Undefined control sequence", read(os.path.join(out, "main.log")))

    def test_an_edit_in_the_preamble_needs_a_full_build(self):
        src = self.source("input")
        full = self.full_build(src, "full")
        for edited in (["pre.tex"], ["main.tex"], ["pre.tex", "chapters/one.tex"]):
            p = onlypart.plan(src, "main.tex", edited, full, "lualatex")
            self.assertIn("no top-level part", p.reason)

    def test_instrumenting_keeps_lines_and_the_pdf_text(self):
        src = self.source("input")
        full = self.full_build(src, "full")
        self.assertEqual(read(os.path.join(full, "main.tex")).count("\n"), MAIN.count("\n"))
        plain = os.path.join(self.d, "plain")
        shutil.copytree(src, plain)
        shutil.copy(os.path.join(full, "main.aux"), plain)   # a plain build reading the instrumented .aux
        for _ in range(2):
            self.tex(plain, ["lualatex", "-interaction=nonstopmode", "main.tex"])
        if shutil.which("pdftotext"):
            text = lambda d: subprocess.run(["pdftotext", os.path.join(d, "main.pdf"), "-"], stdout=subprocess.PIPE).stdout
            self.assertEqual(text(full), text(plain))


if __name__ == "__main__":
    unittest.main()
