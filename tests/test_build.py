import contextlib
import gzip
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from reviewdesk import bundle, synctex, texfork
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
            os.makedirs(os.path.join(dst, ".texfork"))   # the warm server's control directory (texfork.py)
            open(os.path.join(dst, ".texfork", "pid"), "w").close()
            bundle.copy_tree(src, dst, mirror=True)
            self.assertEqual(listing(), [".texfork/pid", "main.aux", "main.pdf", "main.synctex.gz", "main.tex", "sec/a.aux", "sec/a.tex"])

    def test_edited_files_are_the_files_changed_since_the_last_full_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, work = os.path.join(tmp, "p"), os.path.join(tmp, "work")
            for name in ("main.tex", "a.tex", "b.tex", "fig.png", "main.aux", "main.pdf"):
                helpers.write(os.path.join(root, name), name)
            project = {"main": "main.tex", "build": {"work_dir": work}}
            self.assertEqual(bundle.edited_files(project, root), (None, "no full build yet"))
            shas = bundle.file_shas(root, "main.tex")
            self.assertEqual(sorted(shas), ["a.tex", "b.tex", "fig.png", "main.tex"])   # what the build copies
            os.makedirs(work)
            with open(os.path.join(work, bundle.FULL_SOURCES), "w") as handle:
                json.dump(shas, handle)
            self.assertEqual(bundle.edited_files(project, root), ([], None))
            helpers.write(os.path.join(root, "a.tex"), "a, edited")
            helpers.write(os.path.join(root, "fig.png"), "another figure")
            helpers.write(os.path.join(root, "c.tex"), "new")
            helpers.write(os.path.join(root, "main.log"), "a build output")
            os.unlink(os.path.join(root, "b.tex"))
            self.assertEqual(bundle.edited_files(project, root), (["a.tex", "b.tex", "c.tex", "fig.png"], None))

    def test_edited_files_follow_symbolic_links_as_tex_does(self):
        """a linked directory's files under the link's path (the copy keeps the link, TeX reads
        through it), a link to a link's own parent read once, a link to nothing as its target"""
        with tempfile.TemporaryDirectory() as tmp:
            root, work, shared = os.path.join(tmp, "p"), os.path.join(tmp, "work"), os.path.join(tmp, "shared")
            helpers.write(os.path.join(root, "main.tex"), "main")
            helpers.write(os.path.join(shared, "ch.tex"), "chapter")
            os.symlink(shared, os.path.join(root, "chapters"))
            os.symlink(os.path.join(shared, "ch.tex"), os.path.join(root, "one.tex"))
            os.symlink(".", os.path.join(root, "loop"))
            os.symlink("missing.tex", os.path.join(root, "gone.tex"))
            project = {"main": "main.tex", "build": {"work_dir": work}}
            shas = bundle.file_shas(root, "main.tex")
            self.assertEqual(sorted(shas), ["chapters/ch.tex", "gone.tex", "main.tex", "one.tex"])
            self.assertEqual(shas["gone.tex"], "link missing.tex")
            os.makedirs(work)
            with open(os.path.join(work, bundle.FULL_SOURCES), "w") as handle:
                json.dump(shas, handle)
            helpers.write(os.path.join(shared, "ch.tex"), "chapter, edited")
            self.assertEqual(bundle.edited_files(project, root), (["chapters/ch.tex", "one.tex"], None))


class BuildEnvironTest(unittest.TestCase):
    def test_the_calling_shells_bookkeeping_stays_out_of_the_build(self):
        """a build from a nested shell, a script or the server gets the same environment, so the
        warm LuaLaTeX server (keyed on the whole environment, texfork.py) is not restarted"""
        base = {"HOME": "/h", "PATH": "/bin", "TEXINPUTS": ".:", "LANG": "C.UTF-8"}
        shell = dict(base, SHLVL="3", _="/usr/bin/python3", OLDPWD="/tmp", PWD="/h/elsewhere")
        server = dict(base, SHLVL="1", PWD="/h/desk")
        service = dict(base, INVOCATION_ID="0123abcd", JOURNAL_STREAM="8:338015617", SYSTEMD_EXEC_PID="42", MANAGERPID="7")
        self.assertEqual(bundle.build_environ(shell), base)
        self.assertEqual(bundle.build_environ(server), base)
        self.assertEqual(bundle.build_environ(service), base)   # a restart of the desk's service: the same build environment
        build = {"path": ["/tex"], "env": {"OSFONTDIR": "/fonts"}}
        tag = bundle.build_env(build, shell)[bundle.BUILD_ENV_TAG]
        self.assertEqual(bundle.build_env(build, dict(service, TEXFORK_OWNER="9"))[bundle.BUILD_ENV_TAG], tag)
        self.assertNotEqual(bundle.build_env(build, dict(base, LANG="sv_SE.UTF-8"))[bundle.BUILD_ENV_TAG], tag)


@helpers.needs_tex()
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

    def test_comment_marks_in_a_full_build_and_a_part_build_that_runs_as_one(self):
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
            def locate(thread, current):   # as Store.locate with the base the current text: the exact recorded range
                src = thread["anchor"]
                assert src["base"] == anchor.text_id(current)
                return anchor.relocate(current, src, int(src["start"]), int(src["end"]))
            project = {"id": "paper", "title": "Paper", "main": "main.tex", "latex_root": root,
                       "build": {"work_dir": os.path.join(tmp, "build"), "commands": "auto", "engine": "pdflatex",
                                 "path": [TEX_BIN], "env": {}}}
            for level in ("normal", "part"):
                directory, manifest = bundle.build_bundle(project, os.path.join(tmp, "out"), comments=(threads, locate),
                                                          level=level)
                self.assertEqual((manifest["build"]["level"], manifest["build"]["part"]), ("normal", None))
                if level == "part":   # pdflatex: the full build, with the reason
                    self.assertIn("needs LuaLaTeX, not pdflatex", manifest["build"]["full_build"])
                self.assertIsNone(manifest["build"]["marks_dropped"])
                data = commentmarks.load(os.path.join(directory, "commentmarks.json"))
                self.assertEqual(list(data["marks"]), ["c-1"], level)
                self.assertEqual([(s["id"], s["reason"]) for s in data["skipped"]], [("c-2", "in math")])
                mark = data["marks"]["c-1"]
                self.assertEqual((mark["page"], mark["base"], mark["start"]), (1, base, start))
                self.assertEqual(data["check"], {"checked": 1, "off": 0})
                with open(os.path.join(directory, "source", "sections", "intro.tex")) as handle:
                    self.assertEqual(handle.read(), text)   # the bundle's sources carry no marks
                with open(os.path.join(directory, "source", "main.tex")) as handle:
                    self.assertNotIn("rdpins", handle.read())

    @helpers.needs_tex(macro=helpers.LABEL_HOOK)
    def test_label_places(self):
        """labels.json: a lone \\label line gets the label's exact place from the build,
        between its heading and the text after it."""
        with tempfile.TemporaryDirectory() as tmp:
            project = {"id": "paper", "title": "Paper", "main": "main.tex", "latex_root": os.path.join(ROOT, "examples", "paper"),
                       "build": {"work_dir": os.path.join(tmp, "build"), "commands": "auto", "engine": "pdflatex",
                                 "path": [TEX_BIN], "env": {}}}
            for level in ("normal",):
                directory, _ = bundle.build_bundle(project, os.path.join(tmp, "out"), level=level)
                with open(os.path.join(directory, "labels.json")) as handle:
                    labels = {e["key"]: e for e in json.load(handle)["labels"]}
                with gzip.open(os.path.join(directory, "synctex.json.gz")) as handle:
                    index = synctex.Index(json.load(handle))
                intro = labels["sec:intro"]
                self.assertEqual((intro["file"], intro["line"], intro["col"], intro["page"]), ("sections/intro.tex", 2, 0, 1), level)
                self.assertEqual(index.forward("sections/intro.tex", 2), [])   # the line typesets nothing
                heading, text = index.forward("sections/intro.tex", 1)[-1], index.forward("sections/intro.tex", 3)[0]
                self.assertTrue(heading["y"] + heading["h"] <= intro["y"] <= text["y"], (heading, intro, text))
                self.assertAlmostEqual(intro["x"], text["x"], delta=0.5)
                self.assertEqual((labels["sec:details"]["line"], labels["sec:details"]["page"]), (10, 2))
                with open(os.path.join(directory, "source", "main.tex")) as handle:
                    self.assertNotIn("rdlabels", handle.read())   # the bundle's sources carry no marks

    @helpers.needs_tex("lualatex", macro=helpers.LABEL_HOOK)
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

    @helpers.needs_tex("latexmk")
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

    @helpers.needs_tex("lualatex", "latexmk")
    def test_part_level_builds_only_the_edited_part(self):
        """level part (LuaLaTeX): one pass of the top-level part holding the files edited
        since the last full build, its numbers, pages and references from that build, the
        marks and SyncTeX of that PDF; the full build, with the reason, when it cannot be exact.
        Every pass is forked from a warm server (texfork.py)."""
        from reviewdesk import anchor, commentmarks
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "project")
            main = ("\\documentclass{article}\n\\usepackage{hyperref}\n\\begin{document}\n\\section{Main}\\label{s:m}\n"
                    "\\input{sec/a}\n\\input{sec/z}\n\\end{document}\n")
            helpers.write(os.path.join(root, "main.tex"), main)
            helpers.write(os.path.join(root, "sec", "a.tex"), "\\section{A}\\label{s:a}\nAWORD, see \\ref{s:z}.\n")
            z = "\\clearpage\n\\section{Z}\\label{s:z}\nZEDWORD, back to section \\ref{s:a} on page \\pageref{s:a}.\n"
            helpers.write(os.path.join(root, "sec", "z.tex"), z)
            work = os.path.join(tmp, "build")
            self.addCleanup(texfork.stop, os.path.join(work, "src"))
            self.addCleanup(texfork.stop, os.path.join(work, bundle.PART_DIR))
            project = {"id": "p", "title": "P", "main": "main.tex", "latex_root": root,
                       "build": {"work_dir": work, "commands": "auto", "engine": "lualatex", "path": [TEX_BIN], "env": {}}}

            def build(level, threads=()):
                with open(os.path.join(root, "sec", "z.tex")) as handle:
                    text = handle.read()
                directory, manifest = bundle.build_bundle(project, os.path.join(tmp, "out"), level=level,
                                                          comments=(list(threads), {anchor.text_id(text): text}.get))
                words = subprocess.run(["pdftotext", os.path.join(directory, "document.pdf"), "-"], stdout=subprocess.PIPE).stdout
                with open(os.path.join(work, "build.log"), encoding="utf-8", errors="replace") as handle:
                    log = handle.read()
                return directory, manifest, words.decode(), log

            _, manifest, _, log = build("part")
            self.assertEqual(manifest["build"]["full_build"], "no full build yet")
            self.assertIn("texfork: forked pass", log)   # the full build's later passes, from the warm server
            directory, manifest, words, log = build("normal")
            self.assertEqual((manifest["pdf"]["pages"], manifest["build"]["part"]), (2, None))
            self.assertIn("AWORD", words)
            with open(os.path.join(directory, "source", "main.tex")) as handle:
                self.assertEqual(handle.read(), main)   # the bundle's sources carry no instrumentation
            _, manifest, _, log = build("part")
            self.assertEqual(manifest["build"]["full_build"], "no edited file")

            # a word before the heading too: the word marks' numbers in the heading's text, which
            # reaches the .aux (nameref), are not the full build's (bundle.PART_MARKS)
            z_edited = z.replace("ZEDWORD", "ZEDWORD EDITED").replace("\\section{Z}", "Before \\section{Z}")
            helpers.write(os.path.join(root, "sec", "z.tex"), z_edited)
            start = z_edited.index("EDITED")
            thread = {"id": "c-1", "status": "open", "anchor": {"type": "source", "file": "sec/z.tex", "line": 3,
                                                                "base": anchor.text_id(z_edited), "start": start, "end": start + 6}}
            directory, manifest, words, log = build("part", [thread])
            b = manifest["build"]
            self.assertEqual((b["level"], b["part"], b["full_build"], b["passes"]), ("part", "sec/z", None, 1), log)
            self.assertIn("ZEDWORD EDITED, back to section 2 on page 1.", words)   # the full build's numbers
            self.assertIn("AWORD", words)   # the parts before it, run as in the full build
            self.assertEqual(manifest["pdf"]["pages"], 2)   # the full build's pages up to the part's last one
            with open(os.path.join(directory, "source", "main.tex")) as handle:
                self.assertEqual(handle.read(), main)
            with open(os.path.join(directory, "source", "sec", "z.tex")) as handle:
                self.assertEqual(handle.read(), z_edited)
            with gzip.open(os.path.join(directory, "synctex.json.gz")) as handle:
                index = synctex.Index(json.load(handle))
            self.assertEqual(index.forward("sec/z.tex", 3)[0]["page"], 2)
            self.assertEqual(index.forward("sec/a.tex", 2)[0]["page"], 1)
            pins = commentmarks.load(os.path.join(directory, "commentmarks.json"))
            self.assertEqual(pins["marks"]["c-1"]["page"], 2)
            # the printed page number: the full build's (2), in the partial PDF's page label
            with open(os.path.join(work, bundle.PART_DIR, ".onlypart", "main.aux")) as handle:
                self.assertIn("\\newlabel{s:z}{{3}{2}", handle.read())
            _, manifest, _, log = build("part")
            self.assertEqual(manifest["build"]["level"], "part")
            self.assertIn("texfork: forked pass", log)   # the part build's own warm server

            # an edit made after the part build has looked at the project but before its copy:
            # counted, as the edited files are those of the copy it builds
            real_copy = bundle.copy_tree
            def copy_after_an_edit(src, dst, **kwargs):
                if dst.endswith(bundle.PART_DIR):
                    helpers.write(os.path.join(root, "sec", "a.tex"), "\\section{A}\\label{s:a}\nAWORD again, see \\ref{s:z}.\n")
                return real_copy(src, dst, **kwargs)
            with mock.patch.object(bundle, "copy_tree", copy_after_an_edit):
                _, manifest, words, _ = build("part")
            self.assertEqual(manifest["build"]["full_build"], "the edited files are in 2 top-level parts")
            self.assertIn("AWORD again", words)
            helpers.write(os.path.join(root, "main.tex"), main.replace("{Main}", "{Main edited}"))
            _, manifest, _, _ = build("part")
            self.assertIn("main.tex is in no top-level part", manifest["build"]["full_build"])

    @helpers.needs_tex("lualatex")
    def test_alone_level(self):
        """level alone: a preview, the edited part's pages only, with the full build's numbers and
        references, the full build's outputs never written; the edited part only, with the
        reason, when the part cannot be built alone; the full build when nothing was edited."""
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "project")
            main = ("\\documentclass{article}\n\\usepackage{hyperref}\n\\begin{document}\n\\section{Main}\\label{s:m}\n"
                    "\\input{sec/a}\n\\input{sec/z}\n\\end{document}\n")
            helpers.write(os.path.join(root, "main.tex"), main)
            helpers.write(os.path.join(root, "sec", "a.tex"),
                          "\\section{A}\\label{s:a}\\newcommand\\later{LATER}\nAWORD, see \\ref{s:z}.\n")
            z = "\\clearpage\n\\section{Z}\\label{s:z}\nZEDWORD, back to section \\ref{s:a} on page \\pageref{s:a}.\n"
            helpers.write(os.path.join(root, "sec", "z.tex"), z)
            work = os.path.join(tmp, "build")
            self.addCleanup(texfork.stop, os.path.join(work, "src"))
            self.addCleanup(texfork.stop, os.path.join(work, bundle.PART_DIR))
            project = {"id": "p", "title": "P", "main": "main.tex", "latex_root": root,
                       "build": {"work_dir": work, "commands": "auto", "engine": "lualatex", "path": [TEX_BIN], "env": {}}}

            def build(level):
                directory, manifest = bundle.build_bundle(project, os.path.join(tmp, "out"), level=level)
                words = subprocess.run(["pdftotext", os.path.join(directory, "document.pdf"), "-"], stdout=subprocess.PIPE).stdout
                return manifest, words.decode()

            self.assertEqual(build("alone")[0]["build"]["full_build"], "no full build yet")
            build("normal")
            full_sources = os.path.join(work, bundle.FULL_SOURCES)
            with open(full_sources) as handle:
                sources = handle.read()
            manifest, _ = build("alone")
            self.assertEqual(manifest["build"]["full_build"], "no edited file")

            helpers.write(os.path.join(root, "sec", "z.tex"), z.replace("ZEDWORD", "ZEDWORD EDITED"))
            manifest, words = build("alone")
            b = manifest["build"]
            self.assertEqual((b["level"], b["part"], b["full_build"], b["part_build"], b["passes"]),
                             ("alone", "sec/z", None, None, 1))
            self.assertEqual(manifest["pdf"]["pages"], 1)   # the part's page only
            self.assertIn("ZEDWORD EDITED, back to section 2 on page 1.", words)   # the full build's numbers
            self.assertNotIn("AWORD", words)
            self.assertIn("\n2\n", words)   # its page number: the full build's

            # a macro of the part left out: a TeX error built alone; the edited part only instead
            helpers.write(os.path.join(root, "sec", "z.tex"), z.replace("ZEDWORD", "ZEDWORD \\later"))
            manifest, words = build("alone")
            b = manifest["build"]
            self.assertEqual((b["level"], b["full_build"]), ("part", None))
            self.assertIn("a TeX error built alone (! Undefined control sequence.)", b["part_build"])
            self.assertIn("ZEDWORD LATER", words)
            self.assertIn("AWORD", words)
            with open(full_sources) as handle:
                self.assertEqual(handle.read(), sources)   # still the last full build's sources

    @helpers.needs_tex("lualatex", "latexmk")
    def test_warm_has_the_next_builds_servers_ready(self):
        """bundle.warm (the desk, at its start and after each build): the full build's server
        started again from its latest pass, in latexmk's environment, and the part build's after
        its copy is made; the next builds fork from those servers."""
        with tempfile.TemporaryDirectory() as tmp:
            root, data, work = os.path.join(tmp, "project"), os.path.join(tmp, "data"), os.path.join(tmp, "build")
            main = "\\documentclass{article}\n\\begin{document}\n\\section{Main}\n\\input{sec/a}\n\\end{document}\n"
            helpers.write(os.path.join(root, "main.tex"), main)
            helpers.write(os.path.join(root, "latexmkrc"), "$ENV{'RD_TEST_RC'} = 'set by latexmkrc';\n")
            helpers.write(os.path.join(root, "sec", "a.tex"), "\\section{A}\nAWORD one.\n")
            full, part = os.path.join(work, "src"), os.path.join(work, bundle.PART_DIR)
            self.addCleanup(texfork.stop, full)
            self.addCleanup(texfork.stop, part)
            project = {"id": "p", "title": "P", "main": "main.tex", "latex_root": root,
                       "build": {"work_dir": work, "commands": "auto", "engine": "lualatex", "path": [TEX_BIN], "env": {}}}

            def build(level):
                directory, manifest = bundle.build_bundle(project, os.path.join(tmp, "out"), level=level)
                with open(os.path.join(work, "build.log"), encoding="utf-8", errors="replace") as handle:
                    return manifest, handle.read()

            build("normal")
            self.assertEqual(texfork.last_passes(full)[0]["env"].get("RD_TEST_RC"), "set by latexmkrc")
            self.assertIsNone(texfork.status(part, (".onlypart", "main")))
            texfork.stop(full)   # as when the desk stops
            bundle.warm(project, data)
            part_job = (".onlypart", "main")   # the part build's server: its pass names an output directory and job
            started = {full: texfork.status(full)["pid"], part: texfork.status(part, part_job)["pid"]}
            helpers.write(os.path.join(root, "sec", "a.tex"), "\\section{A}\nAWORD two.\n")
            manifest, log = build("part")
            self.assertEqual((manifest["build"]["level"], manifest["build"]["full_build"]), ("part", None), log)
            self.assertIn("forked pass from the server (pid %d)" % started[part], log)
            helpers.write(os.path.join(root, "sec", "a.tex"), "\\section{A}\nAWORD three.\n")
            manifest, log = build("normal")
            self.assertIn("forked pass from the server (pid %d)" % started[full], log)
            self.assertNotIn("starting a new server", log)
            # a server that is ready is kept; none is started while a build runs
            bundle.warm(project, data)
            self.assertEqual(texfork.status(full)["pid"], started[full])
            texfork.stop(part)
            with mock.patch.object(bundle.util, "lock_is_free", return_value=False):
                bundle.warm(project, data)
            self.assertIsNone(texfork.status(part, part_job))

    @helpers.needs_tex("latexmk")
    def test_an_unchanged_tree_reuses_the_last_pdf(self):
        """No forced latexmk run (no -g): a build of an unchanged tree runs no engine pass and its
        bundle is the last build's PDF and SyncTeX; an edit builds again."""
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "project")
            shutil.copytree(os.path.join(ROOT, "examples", "paper"), root)
            project = {"id": "paper", "title": "Paper", "main": "main.tex", "latex_root": root,
                       "build": {"work_dir": os.path.join(tmp, "build"), "commands": "auto", "engine": "pdflatex",
                                 "path": [TEX_BIN], "env": {}}}
            log = os.path.join(tmp, "build", "build.log")
            def build():
                directory, manifest = bundle.build_bundle(project, os.path.join(tmp, "out"))
                with open(log, encoding="utf-8", errors="replace") as handle:
                    said = handle.read()
                marks = {}
                for name in ("citemarks.json", "linemarks.json", "labels.json"):
                    with open(os.path.join(directory, name)) as handle:
                        marks[name] = handle.read()
                return manifest, said, marks
            first, said, marks = build()
            self.assertIn("Running 'pdflatex", said)
            self.assertIn('"page"', marks["citemarks.json"])
            # a local build's PDF in the project folder is never copied over the build's own
            helpers.write(os.path.join(root, "main.pdf"), "%PDF-1.5 a local build")
            helpers.write(os.path.join(root, "figure.pdf"), "%PDF-1.5 a figure")
            again, said, marks_again = build()
            self.assertTrue(os.path.isfile(os.path.join(tmp, "build", "src", "figure.pdf")))
            self.assertNotIn("Running 'pdflatex", said)
            self.assertIn("up-to-date", said)
            self.assertEqual(again["pdf"]["sha256"], first["pdf"]["sha256"])
            self.assertEqual(again["synctex"], first["synctex"])
            self.assertEqual(marks_again, marks)   # the marks of that PDF, kept beside it
            os.unlink(os.path.join(tmp, "build", "src", "main.rdcite"))   # an output of that run gone
            forced, said, marks_forced = build()
            self.assertIn("Running 'pdflatex", said)
            self.assertEqual(marks_forced, marks)
            with open(os.path.join(root, "sections", "intro.tex"), "a") as handle:
                handle.write("\nOne more sentence.\n")
            edited, said, _ = build()
            self.assertIn("Running 'pdflatex", said)
            self.assertNotEqual(edited["pdf"]["sha256"], first["pdf"]["sha256"])

    def test_missing_outputs_are_the_last_runs_files_in_the_build_directory_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            helpers.write(os.path.join(tmp, "main.pdf"), "%PDF")
            helpers.write(os.path.join(tmp, "main.fls"), "PWD {0}\nINPUT main.tex\nOUTPUT main.pdf\nOUTPUT main.rdcite\n"
                          "OUTPUT {0}/main.rdlin\nOUTPUT /elsewhere/texmf-var/m_t_x_t_e_s_t.tmp\n".format(tmp))
            self.assertEqual(bundle.missing_outputs(tmp, "main.tex"), ["main.rdcite", tmp + "/main.rdlin"])
            self.assertEqual(bundle.missing_outputs(tmp, "other.tex"), [])   # no recorder file

    @helpers.needs_tex("latexmk")
    def test_an_unchanged_tree_after_a_tex_error_shows_the_error_again(self):
        """latexmk only repeats that its last run failed when no input changed: forced once
        (-g), so the build's log has the error and the PDF is this build's."""
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "project")
            helpers.write(os.path.join(root, "main.tex"), "\\documentclass{article}\\begin{document}Hi \\undefinedmacro\\end{document}\n")
            project = {"id": "p", "title": "P", "main": "main.tex", "latex_root": root,
                       "build": {"work_dir": os.path.join(tmp, "build"), "commands": "auto", "engine": "pdflatex",
                                 "path": [TEX_BIN], "env": {}, "marks": False}}
            log = os.path.join(tmp, "build", "build.log")
            for _ in range(2):
                said = io.StringIO()
                with contextlib.redirect_stderr(said):
                    bundle.build_bundle(project, os.path.join(tmp, "out"))
                with open(log, encoding="utf-8", errors="replace") as handle:
                    self.assertIn("! Undefined control sequence.", handle.read())
            self.assertIn("running it again (-g)", said.getvalue())


if __name__ == "__main__":
    unittest.main()
