import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from reviewdesk import bundle, synctex
from tests import helpers

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEX_BIN = helpers.tex_bin()


def tex_path():
    """A PATH with pdflatex first on it, or None."""
    return TEX_BIN + os.pathsep + os.environ.get("PATH", "") if TEX_BIN else None


@unittest.skipUnless(shutil.which("rsync"), "no rsync")
class CopyTest(unittest.TestCase):
    def test_mirror_deletes_what_left_the_project_but_keeps_build_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = os.path.join(tmp, "src"), os.path.join(tmp, "dst")
            for name in ("src/main.tex", "src/sec/a.tex", "dst/gone.tex", "dst/sec/old.tex", "dst/main.aux",
                         "dst/sec/a.aux", "dst/main.pdf", "dst/main.synctex.gz"):
                os.makedirs(os.path.dirname(os.path.join(tmp, name)), exist_ok=True)
                open(os.path.join(tmp, name), "w").close()
            listing = lambda: sorted(os.path.relpath(os.path.join(b, f), dst) for b, _, fs in os.walk(dst) for f in fs)
            bundle.copy_tree(src, dst)
            self.assertIn("gone.tex", listing())
            bundle.copy_tree(src, dst, mirror=True)
            self.assertEqual(listing(), ["main.aux", "main.pdf", "main.synctex.gz", "main.tex", "sec/a.aux", "sec/a.tex"])


@unittest.skipUnless(TEX_BIN, helpers.NO_TEX)
class BuildTest(unittest.TestCase):
    """The example paper, built without latexmk (texbuild.py) and indexed."""

    def test_texbuild_and_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            shutil.copytree(os.path.join(ROOT, "examples", "paper"), src)
            env = dict(os.environ, PATH=tex_path())
            proc = subprocess.run([sys.executable, os.path.join(ROOT, "reviewdesk", "texbuild.py"),
                                   "--engine", "pdflatex", "main.tex"], cwd=src, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(proc.returncode, 0, proc.stdout.decode()[-2000:])
            self.assertIn(b"texbuild: pdflatex", proc.stdout)
            index = synctex.Index(synctex.parse(os.path.join(src, "main.synctex.gz")))
            self.assertEqual(len(index.pages), 2)
            # main.bbl: the reference list, written by bibtex from references.bib
            self.assertEqual(sorted(index.files), ["main.bbl", "main.tex", "sections/intro.tex", "sections/method.tex", "sections/related.tex"])
            details = index.forward("sections/method.tex", 10)
            self.assertEqual((details[0]["page"], details[0]["line"]), (2, 10))
            third = index.forward("sections/intro.tex", 9)[0]
            self.assertEqual(index.inverse(third["page"], third["x"] + 20, third["y"] + 4),
                             {"file": "sections/intro.tex", "line": 9})

    def test_publish_auto_falls_back_to_texbuild_without_latexmk(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdflatex = shutil.which("pdflatex", path=tex_path())
            bindir = os.path.join(tmp, "bin")        # pdflatex but no latexmk on this PATH
            os.makedirs(bindir)
            for tool in ("pdflatex", "bibtex", "makeindex", "kpsewhich"):
                found = shutil.which(tool, path=os.path.dirname(pdflatex))
                if found:
                    os.symlink(found, os.path.join(bindir, tool))
            project = {"id": "paper", "title": "Paper", "main": "main.tex",
                       "latex_root": os.path.join(ROOT, "examples", "paper"),
                       "build": {"work_dir": os.path.join(tmp, "build"), "commands": "auto", "engine": "pdflatex",
                                 "path": [bindir], "env": {}}}
            saved = os.environ["PATH"]
            os.environ["PATH"] = "/usr/bin:/bin"
            try:
                directory, manifest = bundle.build_bundle(project, os.path.join(tmp, "out"))
            finally:
                os.environ["PATH"] = saved
            self.assertIn("texbuild.py", " ".join(manifest["build"]["commands"][0]))
            self.assertTrue(manifest["synctex"]["available"])
            self.assertEqual(manifest["pdf"]["pages"] or 2, 2)
            with open(os.path.join(directory, "manifest.json")) as handle:
                self.assertEqual(json.load(handle)["bundle_id"], manifest["bundle_id"])

    def test_comment_marks_in_full_and_chapter_builds(self):
        from reviewdesk import anchor, commentmarks
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(ROOT, "examples", "paper")
            with open(os.path.join(root, "sections", "intro.tex")) as handle:
                text = handle.read()
            base = anchor.text_id(text)
            start = text.index("The third paragraph")
            threads = [{"id": "c-1", "status": "open", "anchor": {"type": "source", "file": "sections/intro.tex",
                                                                  "line": 9, "base": base, "start": start, "end": start + 9}},
                       {"id": "c-2", "status": "resolved", "anchor": {"type": "source", "file": "sections/intro.tex", "line": 6,
                                                                      "base": base, "start": text.index("a^2"), "end": text.index("a^2") + 3}}]
            project = {"id": "paper", "title": "Paper", "main": "main.tex", "latex_root": root,
                       "build": {"work_dir": os.path.join(tmp, "build"), "commands": "auto", "engine": "pdflatex",
                                 "path": [TEX_BIN], "env": {}}}
            for chapter in (None, "sections/intro.tex"):
                directory, manifest = bundle.build_bundle(project, os.path.join(tmp, "out"), comments=(threads, {base: text}.get),
                                                          chapter=chapter)
                self.assertEqual(manifest["build"]["chapter"], chapter)
                self.assertIsNone(manifest["build"]["marks_dropped"])
                data = commentmarks.load(os.path.join(directory, "commentmarks.json"))
                self.assertEqual(list(data["marks"]), ["c-1"], chapter)
                self.assertEqual([(s["id"], s["reason"]) for s in data["skipped"]], [("c-2", "in math")])
                mark = data["marks"]["c-1"]
                self.assertEqual((mark["page"], mark["base"], mark["start"]), (1, base, start))
                self.assertEqual(data["check"], {"checked": 1, "off": 0})
                with open(os.path.join(directory, "source", "sections", "intro.tex")) as handle:
                    self.assertEqual(handle.read(), text)   # the bundle's sources carry no marks
                with open(os.path.join(directory, "source", "main.tex")) as handle:
                    self.assertNotIn("rdpins", handle.read())

    def test_label_places_in_full_and_chapter_builds(self):
        """labels.json: a lone \\label line gets the label's exact place from the build,
        between its heading and the text after it, in a full and a chapter build."""
        with tempfile.TemporaryDirectory() as tmp:
            project = {"id": "paper", "title": "Paper", "main": "main.tex", "latex_root": os.path.join(ROOT, "examples", "paper"),
                       "build": {"work_dir": os.path.join(tmp, "build"), "commands": "auto", "engine": "pdflatex",
                                 "path": [TEX_BIN], "env": {}}}
            for chapter in (None, "sections/intro.tex"):
                directory, _ = bundle.build_bundle(project, os.path.join(tmp, "out"), chapter=chapter)
                with open(os.path.join(directory, "labels.json")) as handle:
                    labels = {e["key"]: e for e in json.load(handle)["labels"]}
                with gzip.open(os.path.join(directory, "synctex.json.gz")) as handle:
                    index = synctex.Index(json.load(handle))
                intro = labels["sec:intro"]
                self.assertEqual((intro["file"], intro["line"], intro["col"], intro["page"]), ("sections/intro.tex", 2, 0, 1), chapter)
                self.assertEqual(index.forward("sections/intro.tex", 2), [])   # the line typesets nothing
                heading, text = index.forward("sections/intro.tex", 1)[-1], index.forward("sections/intro.tex", 3)[0]
                self.assertTrue(heading["y"] + heading["h"] <= intro["y"] <= text["y"], (heading, intro, text))
                self.assertAlmostEqual(intro["x"], text["x"], delta=0.5)
                if chapter:   # not in this PDF: no place
                    self.assertNotIn("page", labels["sec:method"])
                    self.assertIn("did not typeset", labels["sec:method"]["why"])
                else:
                    self.assertEqual((labels["sec:details"]["line"], labels["sec:details"]["page"]), (10, 2))
                with open(os.path.join(directory, "source", "main.tex")) as handle:
                    self.assertNotIn("rdlabels", handle.read())   # the bundle's sources carry no marks

    def test_label_places_with_lualatex_only_where_exact(self):
        text = ("\\documentclass{article}\n\\usepackage{amsmath}\n\\usepackage{hyperref}\n"
                "\\newcommand\\sect[1]{\\section{#1}\\label{sec:#1}}\n\\begin{document}\n"
                "\\section{One}\n"                                    # 6
                "\\label{sec:one}\n"                                  # 7: alone on its line
                "Text with \\label{txt:a} a label inside.\n"         # 8
                "% \\label{gone}\n"                                   # 9: a comment
                "\\begin{align}\n a &= b \\label{eq:a}\n\\end{align}\n"   # 11: amsmath runs it at the end
                "\\sect{two}\n"                                       # 13: made by a macro
                "\\setbox0\\hbox{x\\label{dup}}\\copy0 \\copy0\n"     # 14: typeset twice
                "\\end{document}\n")
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "project")
            helpers.write(os.path.join(root, "main.tex"), text)
            project = {"id": "p", "title": "P", "main": "main.tex", "latex_root": root,
                       "build": {"work_dir": os.path.join(tmp, "build"), "commands": "auto", "engine": "lualatex",
                                 "path": [TEX_BIN], "env": {}}}
            directory, manifest = bundle.build_bundle(project, os.path.join(tmp, "out"))
            self.assertIsNone(manifest["build"]["marks_dropped"])
            with open(os.path.join(directory, "labels.json")) as handle:
                labels = {e["key"]: e for e in json.load(handle)["labels"]}
            self.assertEqual(sorted(labels), ["dup", "eq:a", "sec:#1", "sec:one", "txt:a"])
            self.assertEqual({k for k, e in labels.items() if "page" in e}, {"sec:one", "txt:a"})
            self.assertIn("did not typeset", labels["eq:a"]["why"])
            self.assertIn("2 times", labels["dup"]["why"])
            self.assertEqual((labels["sec:one"]["line"], labels["sec:one"]["page"]), (7, 1))

    def test_a_build_the_marks_break_is_built_again_without_them(self):
        from unittest import mock
        from reviewdesk import linemarks
        text = "\\documentclass{article}\n\\begin{document}\nSome words on a line.\n\\label{s:x}\n\\end{document}\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "project")
            helpers.write(os.path.join(root, "main.tex"), text)
            project = {"id": "p", "title": "P", "main": "main.tex", "latex_root": root,
                       "build": {"work_dir": os.path.join(tmp, "build"), "commands": "auto", "engine": "pdflatex",
                                 "path": [TEX_BIN], "env": {}}}
            # a line mark that TeX cannot typeset, as a mark in the wrong place would be
            with mock.patch.object(linemarks, "MACROS", linemarks.MACROS + "\\def\\rdle#1{\\rdBrokenMark}\n"):
                directory, manifest = bundle.build_bundle(project, os.path.join(tmp, "out"))
            self.assertEqual(manifest["build"]["marks_dropped"], "! Undefined control sequence.")
            self.assertTrue(os.path.isfile(os.path.join(tmp, "build", "build-marked.log")))
            with open(os.path.join(directory, "linemarks.json")) as handle:
                self.assertEqual(json.load(handle)["made"], 0)   # the PDF has no marks
            with open(os.path.join(directory, "labels.json")) as handle:
                self.assertEqual([(e["key"], e.get("page"), e["why"]) for e in json.load(handle)["labels"]],
                                 [("s:x", None, "this build ran without position marks")])   # labels: no place without marks
            pdf = os.path.join(directory, "document.pdf")
            self.assertIn(b"Some words on a line.", subprocess.run(["pdftotext", pdf, "-"], stdout=subprocess.PIPE).stdout)
            with open(os.path.join(tmp, "build", "src", "main.tex")) as handle:
                self.assertEqual(handle.read(), text)   # built from the file as it is


if __name__ == "__main__":
    unittest.main()
