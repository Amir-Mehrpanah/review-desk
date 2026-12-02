"""Publish: turn a project into a data bundle the web app can serve.

A bundle is a directory <data>/bundles/<project>/<bundle id>/ with

    manifest.json     what is inside, where it came from, build measurements
    document.pdf      the PDF
    synctex.json.gz   the SyncTeX index (see synctex.py), gzip-compressed JSON
    plan.json         the plan tree (see plantree.py)
    hitl.json         the human-in-the-loop items (see hitl.py)
    goals.json        the writing workflows' goal trees (see goals.py)
    grounding.json    citation grounding verdicts (see grounding.py)
    citemarks.json    exact citation positions (see citemarks.py)
    commentmarks.json exact positions of the source comments' ends (see commentmarks.py)
    wordmarks.json.gz exact positions of the words, for comments made in the PDF (see commentmarks.py)
    linemarks.json    exact positions of the source lines' text, for the change bars (see linemarks.py)
    labels.json       exact positions of the \\label commands (see label_marks_read)
    bib.json          the build's bibliography, key -> title, authors, ... (see bib.py)
    source/...        the text sources the PDF was built from

and <data>/bundles/<project>/current names the bundle being served.

The build runs in a copy of the project (never in the project itself) with
SyncTeX enabled, so the PDF and the index always describe the same run.
"""
import contextlib
import gzip
import hashlib
import json
import os
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time

from . import goals, hitl, plantree, repo, synctex, util
from . import grounding   # grounding
from . import citemarks   # exact citation positions
from . import commentmarks   # exact comment positions
from . import linemarks   # exact line positions (the PDF change bars)
from . import store   # the comments, for their marks
from . import bib   # the bibliography for the citation hover card
from . import chapter as chapter_mod   # chapter builds

TEXT_EXT = (".tex", ".bib", ".sty", ".cls", ".bst", ".bbx", ".cbx", ".def", ".cfg",
            ".ltx", ".tikz", ".txt", ".md")
TEXT_NAMES = ("latexmkrc", ".latexmkrc")
MAX_SOURCE_BYTES = 2 * 1024 * 1024
FORMAT = 1
KEEP_BUNDLES = 3
# What TeX, biber, makeindex and makeglossaries leave in the build copy; a
# mirroring copy keeps them, so the next build starts warm.
BUILD_OUTPUTS = ("*.aux", "*.log", "*.pdf", "*.synctex.gz", "*.synctex", "*.synctex(busy)", "*.toc", "*.lof",
                 "*.lot", "*.lol", "*.out", "*.bbl", "*.bcf", "*.blg", "*.run.xml", "*.fls", "*.fdb_latexmk",
                 "*.idx", "*.ind", "*.ilg", "*.glo", "*.gls", "*.glg", "*.acn", "*.acr", "*.alg", "*.ist",
                 "*.slo", "*.sls", "*.slg", "*.nav", "*.snm", "*.vrb", "*.xdv")


# outputs of a LaTeX run left in the project folder (a local build): never copied over the
# build's own (a stale .bbl or .aux would replace the last full build's); PDFs can be figures
STALE_OUTPUTS = tuple(p for p in BUILD_OUTPUTS if p != "*.pdf")

# a chapter build runs the engine at most this often (run_build)
CHAPTER_PASSES = 3


class PublishError(Exception):
    pass


def say(text):
    print("publish: " + text, file=sys.stderr, flush=True)


def _git(directory, *args):
    proc = subprocess.run(["git", "-C", directory] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return proc.stdout.decode(errors="replace").strip() if proc.returncode == 0 else None


def git_info(directory):
    """Where `directory` sits in a git repository, or {} when it is not in one."""
    top = _git(directory, "rev-parse", "--show-toplevel")
    if not top:
        return {}
    return {
        "toplevel": top,
        "prefix": (_git(directory, "rev-parse", "--show-prefix") or "").strip("/"),
        "commit": _git(directory, "rev-parse", "HEAD"),
        "branch": _git(directory, "rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": bool(_git(directory, "status", "--porcelain", "--", ".")),
    }


def source_files(directory, tracked_only):
    """Project-relative paths of the text sources under `directory`."""
    names = None
    if tracked_only:
        listed = _git(directory, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        if listed is not None:
            names = [n for n in listed.split("\0") if n]
    if names is None:
        names = []
        for base, dirs, files in os.walk(directory):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                names.append(os.path.relpath(os.path.join(base, name), directory).replace(os.sep, "/"))
    keep = []
    for name in sorted(set(names)):
        leaf = name.rsplit("/", 1)[-1]
        if leaf.lower().endswith(TEXT_EXT) or leaf in TEXT_NAMES:
            keep.append(name)
    return keep


def copy_tree(src, dst, mirror=False, skip=()):
    """Copy src over dst (dst is ours). With `mirror`, files that are no longer
    in src are deleted from dst too, except BUILD_OUTPUTS (needs rsync;
    without it nothing is deleted). Files matching `skip` are not copied."""
    os.makedirs(dst, exist_ok=True)
    if shutil.which("rsync"):
        # mod times to the nanosecond: an edit of the same size in the same second as the
        # last copy is otherwise skipped by rsync's quick check (whole seconds by default)
        command = ["rsync", "-a", "--modify-window=-1", "--exclude", ".git"] + ["--exclude=" + pattern for pattern in skip]
        if mirror:
            command += ["--delete"] + ["--filter=P " + pattern for pattern in BUILD_OUTPUTS]
        subprocess.run(command + [src.rstrip("/") + "/", dst.rstrip("/") + "/"], check=True)
    else:
        shutil.copytree(src, dst, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", *skip))


# the first error line of a TeX log
TEX_ERROR = re.compile(r"^! .*$", re.M)


def first_tex_error(path, since=None):
    """The first `! ...` line of the TeX log at `path`, or None (also for a log
    older than `since`, a time: not this build's)."""
    try:
        if since is not None and os.path.getmtime(path) < since:
            return None
        with open(path, encoding="utf-8", errors="replace") as handle:
            m = TEX_ERROR.search(handle.read())
    except OSError:
        return None
    return m.group(0).strip() if m else None


def _no_marks():
    """What instrument() returns when nothing is marked."""
    return ({"ids": [], "made": {}, "skipped": [], "originals": {}, "words": {"files": [], "words": []},
             "inserts": {}, "excluded": {}}, {"ids": [], "originals": {}}, {"ids": [], "originals": {}})


def run_build(project, source_dir, chapter=None, comments=None, with_marks=None):
    """Copy the project into the build directory and run the build commands there.
    With `chapter` (a top-level unit of the main file, chapter.py): only that unit,
    in its own directory seeded with the full build's outputs, engine passes until its labels settle.
    `comments`: (threads, blob) for the exact comment positions (commentmarks.py),
    or None. `with_marks`: put the position marks in the build copy (citemarks.py,
    commentmarks.py, linemarks.py); None: the build's "marks" setting (default
    true). When the build with marks fails (no new PDF, or a TeX error in its log),
    it is run again at once without any mark, its log kept as build-marked.log, and
    that PDF is the result, with `marks_dropped` saying why.

    -> {"dir", "pdf", "synctex", "seconds", "peak_rss_mb", "commands", "passes", "chapter",
    "marks_dropped"}; `commands`: each command run, one per engine pass in a chapter build;
    `passes`: their number in a chapter build, None in a full build (latexmk counts its own)
    """
    build = project["build"]
    if with_marks is None:
        with_marks = build.get("marks", True) is not False
    full = os.path.join(build["work_dir"], "src")
    src = os.path.join(build["work_dir"], "chapter-src") if chapter else full
    env = dict(os.environ)
    if build.get("path"):
        env["PATH"] = os.pathsep.join(build["path"] + [env.get("PATH", "")])
    env.update(build.get("env", {}))
    changed = []
    if chapter and os.path.isdir(full):
        # decided before any copying, so the page shows a full build at once (compile.py)
        reason = full_build_reason(project, source_dir, chapter)
        if reason:
            say("chapter build: {}; running the full build instead".format(reason))
            return run_build(project, source_dir, None, comments, with_marks)
        changed = chapter_mod.bib_changed(full, source_dir)
    if chapter:
        # references, citations and the contents come from the last full build
        if os.path.isdir(full):
            copy_tree(full, src, mirror=True)
        else:
            say("warning: no full build yet; references and citations show as ?? in the chapter build")
        copy_tree(source_dir, src, skip=STALE_OUTPUTS)
    else:
        say("copying {} to {}".format(source_dir, src))
        copy_tree(source_dir, src, mirror=True, skip=STALE_OUTPUTS)
    if changed:
        tool = chapter_mod.bib_tool(full, project["main"])
        try:
            seconds = rerun_bibliography(src, project["main"], tool, env)
        except PublishError as error:
            say("chapter build: {} changed since the last full build and {}; running the full build instead".format(
                ", ".join(changed[:3]), error))
            return run_build(project, source_dir, None, comments, with_marks)
        say("chapter build: {} changed since the last full build; {} instead of a full build".format(
            ", ".join(changed[:3]), "reran {} on the full build's citations ({:.1f} s)".format(tool, seconds)
            if tool else "no bibliography tool in the full build, nothing to rerun"))
    main_original = chapter_mod.restrict(src, project["main"], chapter) if chapter else None
    names = source_files(source_dir, tracked_only=bool(git_info(source_dir)))
    if with_marks:
        # exact comment and word positions: mark each source comment's end and the words in the build copy (commentmarks.py)
        pins = commentmarks.instrument(src, source_dir, project["main"], *(comments or ([], None)), files=names)
        # exact line positions: mark each line's text, in the same original text as the comment and word marks (linemarks.py)
        lines = linemarks.instrument(src, source_dir, project["main"], names, pins)
        # exact citation positions: mark each \cite in the build copy (citemarks.py)
        marked = citemarks.instrument(src, project["main"], names)
    else:
        pins, lines, marked = _no_marks()
    marked["originals"].update(lines["originals"])
    marked["originals"].update(pins["originals"])   # the text before any kind of mark
    if main_original is not None:
        marked["originals"][project["main"]] = main_original
    labels_on = with_marks and label_marks_instrument(src, project["main"], marked["originals"])   # labels
    commands = build.get("commands") or "auto"
    if chapter:   # the engine alone, rerun below; the aux and bbl of the full build resolve the rest
        commands = [[{"pdflatex": "pdflatex", "xelatex": "xelatex"}.get(build.get("engine"), build.get("engine") or "pdflatex"),
                     "-synctex=1", "-interaction=nonstopmode", project["main"]]]
    elif commands == "auto":
        engine = build.get("engine", "pdflatex")
        if shutil.which("latexmk", path=env.get("PATH")):
            commands = [["latexmk", "-g", "-" + ("pdf" if engine == "pdflatex" else engine), "-synctex=1",
                         "-interaction=nonstopmode", project["main"]]]
        else:
            commands = [[sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "texbuild.py"),
                         "--engine", engine, project["main"]]]
    started = time.time()
    log_path = os.path.join(build["work_dir"], "build.log")
    with open(log_path, "wb") as log:
        def run(command):
            say("running " + " ".join(command))
            proc = subprocess.run(command, cwd=src, env=env, stdout=log, stderr=subprocess.STDOUT)
            if proc.returncode != 0:
                say("warning: `{}` exited {} (see {})".format(command[0], proc.returncode, log_path))
        if chapter:
            # the engine again while a pass wrote a cross-reference entry (\newlabel, \bibcite)
            # whose value differs from the one it read. A pass writes only the chapter's
            # entries to the main .aux, so each later pass reads the full build's main .aux
            # without the entries (and \@input lines) the last pass wrote, then the last pass's.
            main_aux = os.path.join(src, os.path.splitext(project["main"])[0] + ".aux")
            full_aux = aux_bytes(src).get(main_aux, b"")
            command, commands = commands[0], []
            while True:
                if commands and os.path.isfile(main_aux):
                    with open(main_aux, "rb") as handle:
                        last = handle.read()
                    mine = {aux_key(line) for line in last.split(b"\n")} - {None}
                    kept = [line for line in full_aux.split(b"\n") if aux_key(line) not in mine]
                    with open(main_aux, "wb") as handle:
                        handle.write(b"\n".join(kept) + b"\n" + last)
                read = aux_entries(src)
                run(command)
                commands.append(command)
                wrote = aux_entries(src)
                if all(read.get(key) == value for key, value in wrote.items()):
                    break
                if len(commands) == CHAPTER_PASSES:
                    say("warning: cross-references still changed after {} passes; they may be stale".format(
                        CHAPTER_PASSES))
                    break
        else:
            for command in commands:
                run(command)
    seconds = time.time() - started
    stem = os.path.splitext(project["main"])[0]
    pdf = os.path.join(src, stem + ".pdf")
    fresh = os.path.isfile(pdf) and os.path.getmtime(pdf) >= started - 1
    job = os.path.join(src, os.path.splitext(os.path.basename(project["main"]))[0])
    if with_marks and (pins["originals"] or lines["originals"] or marked["ids"] or labels_on):   # labels: or labels_on
        failed = first_tex_error(job + ".log", started - 1) or (None if fresh else "the build produced no new PDF")
        if failed:
            # the marks must never cost the PDF: build again at once without any
            shutil.copyfile(log_path, os.path.join(build["work_dir"], "build-marked.log"))
            say("marks dropped: the build with marks failed ({}); building again without marks".format(failed))
            out = run_build(project, source_dir, chapter, comments, with_marks=False)
            out["marks_dropped"] = failed
            return out
    if not fresh:
        raise PublishError("the build produced no new PDF; see {}".format(log_path))
    sync = next((p for p in (os.path.join(src, stem + ".synctex.gz"), os.path.join(src, stem + ".synctex"))
                 if os.path.isfile(p) and os.path.getmtime(p) >= started - 1), None)
    if not sync:
        say("warning: the build wrote no SyncTeX file; is -synctex=1 in the command?")
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0
    marks = citemarks.read(os.path.join(src, os.path.splitext(os.path.basename(project["main"]))[0] + ".rdcite"),
                           marked["ids"], pdf)
    if marks["unplaced"]:
        say("warning: {} typeset citations left no position annotation in the PDF".format(marks["unplaced"]))
    say("citation marks: {} of {} citations placed".format(len({(m["file"], m["line"], m["nth"]) for m in marks["marks"]}),
                                                            len(marked["ids"])))
    check = citemarks.verify(pdf, marks)
    # kept in citemarks.json: the e2e test and a reader can see that every mark was checked
    marks["check"] = ({"checked": check["checked"], "off": len(check["off"]), "unusual": len(check["unusual"])}
                      if check else None)
    if check:
        say("citation marks checked against the PDF's words: {} of {} at a label's end".format(
            check["checked"] - len(check["off"]) - len(check["unusual"]), check["checked"]))
        for m in check["off"][:10]:
            say("warning: citation mark {}:{} (#{}) on p. {} is not at a word's end (nearest {!r})".format(
                m["file"], m["line"], m["nth"], m["page"], m["near"]))
        for m in check["unusual"][:10]:
            say("warning: citation mark {}:{} (#{}) on p. {} ends the word {!r}, not a label".format(
                m["file"], m["line"], m["nth"], m["page"], m["word"]))
    pinned = commentmarks.read(job + ".rdpin", pins, pdf)
    words = commentmarks.read_words(job + ".rdword", pins)
    say("word marks: {} of {} words placed".format(sum(1 for m in words["marks"] if m[0] % 2 == 0), len(words["words"])))
    say("comment marks: {} of {} source comments placed exactly".format(
        len(pinned["marks"]), len(pinned["marks"]) + len(pinned["skipped"])))
    for s in pinned["skipped"]:
        say("comment {} ({}:{}): no exact place: {}".format(s["id"], s["file"], s["line"], s["reason"]))
    pin_check = commentmarks.verify(pdf, pinned)
    pinned["check"] = {"checked": pin_check["checked"], "off": len(pin_check["off"])} if pin_check else None
    if pin_check:
        for m in pin_check["off"][:10]:
            say("warning: comment mark {} ({}:{}) on p. {} is not at a word's end (nearest {!r})".format(
                m["id"], m["file"], m["line"], m["page"], m["near"]))
    placed = linemarks.read(job + ".rdlin", lines, pdf)
    say("line marks: {} of {} placed exactly".format(placed["placed"], placed["made"]))
    line_check = linemarks.verify(pdf, placed)
    placed["check"] = {"checked": line_check["checked"], "off": len(line_check["off"])} if line_check else None
    if line_check:
        for m in line_check["off"][:10]:
            say("warning: line mark {}:{} ({}) on p. {} is not at a word's {}".format(
                m["file"], m["line"], m["kind"], m["page"], "start" if m["kind"] == "start" else "end"))
    labels = label_marks_read(job + ".rdlab", pdf, src, names, marked["originals"], labels_on)   # labels
    say("label marks: {} of {} labels placed exactly".format(sum(1 for e in labels["labels"] if "page" in e),
                                                             len(labels["labels"])))   # labels
    return {"dir": src, "pdf": pdf, "synctex": sync, "seconds": round(seconds, 1),
            "peak_rss_mb": round(peak), "commands": commands, "passes": len(commands) if chapter else None,
            "originals": marked["originals"], "marks": marks,
            "pins": pinned, "words": words, "lines": placed, "chapter": chapter, "marks_dropped": None,
            "labels": labels}   # labels


# ---- labels: the exact PDF place of every \label (labels.json) ----------------------
# A \label typesets nothing, so SyncTeX has no box for a line that holds only one. Before
# TeX runs, LABEL_MACROS go on main's \documentclass line in the build copy (never the
# project, never the bundle's sources) and add to LaTeX's `label` hook (the kernel runs it
# inside every \label, between its \@bsphack and \@esphack, for pdflatex and lualatex
# alike, in a full and a chapter build): a zero-size PDF annotation `rdlb-K` at the point
# where the \label stands (the engine writes its /Rect in page coordinates) and a line
# `K page line key` in `<job>.rdlab`, written at shipout (`line`: \inputlineno where the
# \label ran). `label_marks_read` joins each line with its annotation and with the one
# `\label{key}` of the sources on that line. A label gets a place only when all of this
# is exact: its \label is in the sources (not made by a macro), TeX ran it on that line
# (amsmath runs a display's \label at the display's end) and typeset it exactly once.
LABEL_MACRO_FILE = "rdlabels.tex"
LABEL_MACROS = r"""% review desk: exact label positions (reviewdesk/bundle.py, labels); build copy only
\csname newwrite\endcsname\rdlab@out
\csname newcount\endcsname\rdlab@n
\ifdefined\pdfannot
  \def\rdlab@annot{\pdfannot width 0pt height 0pt depth 0pt}
\else\ifdefined\pdfextension
  \def\rdlab@annot{\pdfextension annot width 0pt height 0pt depth 0pt}
\else
  \def\rdlab@annot#1{\special{pdf:ann width 0pt height 0pt depth 0pt <<#1>>}}
\fi\fi
\AtBeginDocument{\immediate\openout\rdlab@out=\jobname.rdlab\relax}
\ifdefined\AddToHookWithArguments
\AddToHookWithArguments{label}{\global\advance\rdlab@n\@ne
  \begingroup\edef\x{\endgroup
    \noexpand\rdlab@annot{/Subtype/Link/Border[0 0 0]/NM(rdlb-\the\rdlab@n)}%
    \write\rdlab@out{\the\rdlab@n\space\noexpand\the\noexpand\ReadonlyShipoutCounter
      \space\the\inputlineno\space\detokenize{#1}}}\x}
\fi
"""
LABEL = re.compile(r"\\label\s*(?:\[[^\]]*\]\s*)?\{([^{}]*)\}")


def label_marks_instrument(src_dir, main, originals):
    """Load LABEL_MACROS on the \\documentclass line of `main` in the build copy
    `src_dir`; `originals` (name -> bytes) gets main's text before any mark.
    -> True when they are loaded."""
    path = os.path.join(src_dir, main)
    try:
        with open(path, "rb") as handle:
            data = handle.read()
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    m = citemarks.DOCUMENTCLASS.search(text)
    if not m:
        return False
    originals.setdefault(main, data)
    with open(os.path.join(src_dir, LABEL_MACRO_FILE), "w", encoding="utf-8") as handle:
        handle.write(LABEL_MACROS)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text[:m.start()] + "\\makeatletter\\input{%s}\\makeatother" % LABEL_MACRO_FILE + text[m.start():])
    return True


def labels_empty():
    return {"version": 1, "labels": []}


def label_marks_read(path, pdf, src_dir, names, originals, on):
    """The sources' labels and their exact places:
        {"version": 1, "labels": [{"key", "file", "line", "col", "page", "x", "y"} or
                                  {"key", "file", "line", "col", "why"}]}
    in the order of file, line, col (`line` 1-based, `col` 0-based, of the text the
    bundle's sources hold); `page` 1-based physical, `x`, `y` in PDF points from the
    page's top-left (as the SyncTeX index's). `path`: `<job>.rdlab`; `on`: the macros
    were loaded (label_marks_instrument)."""
    found = []
    for name in names:
        if not name.endswith(".tex"):
            continue
        data = originals.get(name)
        if data is None:
            try:
                with open(os.path.join(src_dir, name), "rb") as handle:
                    data = handle.read()
            except OSError:
                continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.split("\n"), 1):
            if "\\label" not in line:
                continue
            code = line[:citemarks._code_end(line)]
            for m in LABEL.finditer(code):
                found.append({"key": m.group(1), "file": name, "line": number, "col": m.start()})
    runs = {}   # (key, line) -> [(K, page)]
    if on and path and os.path.isfile(path):
        with open(path, encoding="utf-8", errors="replace") as handle:
            for row in handle:
                parts = row.rstrip("\n").split(" ", 3)
                if len(parts) != 4:
                    continue
                try:
                    k, page, line = (int(p) for p in parts[:3])
                except ValueError:
                    continue
                runs.setdefault((parts[3], line), []).append((k, page))
    rects = citemarks.annotations(pdf, "rdlb") if runs else {}
    boxes = {}
    if rects:
        from pypdf import PdfReader
        boxes = {n + 1: page.mediabox for n, page in enumerate(PdfReader(pdf).pages)}
    same = {}
    for entry in found:
        same[(entry["key"], entry["line"])] = same.get((entry["key"], entry["line"]), 0) + 1
    for entry in found:
        got = runs.get((entry["key"], entry["line"]), [])
        if not on:
            entry["why"] = "this build ran without position marks"
        elif same[(entry["key"], entry["line"])] > 1:
            entry["why"] = "another \\label{%s} is on line %d of another file" % (entry["key"], entry["line"])
        elif not got:
            entry["why"] = "TeX did not typeset this \\label on this line in this build"
        elif len(got) > 1:
            entry["why"] = "TeX typeset this \\label {} times".format(len(got))
        elif got[0][0] not in rects or got[0][1] not in boxes:
            entry["why"] = "its mark has no position in the PDF"
        else:
            (k, page), box = got[0], boxes[got[0][1]]
            x, y = rects[k]
            entry.update(page=page, x=round(x - float(box.left), 2), y=round(float(box.top) - y, 2))
    return {"version": 1, "labels": found}
# ---- end labels ----------------------------------------------------------------------


# a cross-reference entry of an .aux file, by its key, and the line that reads an
# \include's .aux; each line of an .aux holds at most one
AUX_ENTRY = re.compile(rb"\\(?:newlabel|bibcite)\{[^{}]*\}")
AUX_INPUT = re.compile(rb"\\@input\{[^{}]*\}")


def aux_key(line):
    """The entry key or \\@input that starts an .aux line, or None."""
    m = AUX_ENTRY.match(line) or AUX_INPUT.match(line)
    return m.group(0) if m else None


def aux_entries(directory):
    """{entry key: the rest of its line} of the cross-reference entries in the .aux files
    under `directory` (aux_bytes)."""
    out = {}
    for data in aux_bytes(directory).values():
        for line in data.split(b"\n"):
            m = AUX_ENTRY.match(line)
            if m:
                out[m.group(0)] = line[m.end():]
    return out


def aux_bytes(directory):
    """{path: bytes} of every .aux file under `directory`."""
    out = {}
    for base, _, files in os.walk(directory):
        for name in files:
            if name.endswith(".aux"):
                with open(os.path.join(base, name), "rb") as handle:
                    out[os.path.join(base, name)] = handle.read()
    return out


def full_build_reason(project, source_dir, chapter):
    """Why a chapter build of `chapter` must be a full build instead, or None: the
    unit cites keys or references labels the last full build did not resolve
    (chapter.missing). A changed .bib alone is no reason (rerun_bibliography)."""
    full = os.path.join(project["build"]["work_dir"], "src")
    gaps = chapter_mod.missing(source_dir, project["main"], chapter, outputs=full)
    if not (gaps["cites"] or gaps["labels"]):
        return None
    what = ["{} citation{} ({})".format(len(gaps["cites"]), "" if len(gaps["cites"]) == 1 else "s", ", ".join(gaps["cites"][:5]))] if gaps["cites"] else []
    what += ["{} reference{} ({})".format(len(gaps["labels"]), "" if len(gaps["labels"]) == 1 else "s", ", ".join(gaps["labels"][:5]))] if gaps["labels"] else []
    return "{} new since the last full build".format(" and ".join(what))


def rerun_bibliography(directory, main, tool, env):
    """Run `tool` (chapter.bib_tool) in `directory`, a copy of the full build's
    outputs with the current .bib files, before the engine pass rewrites its .bcf
    or .aux: a fresh .bbl for the full build's citations. -> seconds"""
    if not tool:
        return 0.0
    stem = os.path.splitext(main)[0]
    started = time.time()
    try:
        proc = subprocess.run([tool, stem], cwd=directory, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as error:
        raise PublishError("{} did not run ({})".format(tool, error))
    with open(os.path.join(directory, stem + ".bibrun.log"), "wb") as log:
        log.write(proc.stdout)
    if proc.returncode != 0:
        raise PublishError("{} exited {}".format(tool, proc.returncode))
    return time.time() - started


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def pdf_pages(path):
    """Page count, from pdfinfo when it is installed; else None."""
    if not shutil.which("pdfinfo"):
        return None
    proc = subprocess.run(["pdfinfo", path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    match = re.search(r"^Pages:\s+(\d+)", proc.stdout.decode(errors="replace"), re.M)
    return int(match.group(1)) if match else None


def bundles_dir(data_dir, project_id):
    return os.path.join(data_dir, "bundles", util.safe_name(project_id))


def current_bundle(data_dir, project_id):
    """-> (bundle directory, manifest) of the bundle being served, or (None, None)."""
    base = bundles_dir(data_dir, project_id)
    try:
        with open(os.path.join(base, "current"), encoding="utf-8") as handle:
            bundle_id = handle.read().strip()
    except FileNotFoundError:
        return None, None
    directory = os.path.join(base, util.safe_name(bundle_id))
    manifest = util.read_json(os.path.join(directory, "manifest.json"))
    if not manifest:
        return None, None
    return directory, manifest


def list_projects(data_dir):
    base = os.path.join(data_dir, "bundles")
    out = []
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            _, manifest = current_bundle(data_dir, name)
            if manifest:
                out.append(manifest)
    return out


@contextlib.contextmanager
def _stage(base):
    """A new bundle id under `base` and a private staging directory, renamed
    to <base>/<id> when the block ends (removed if it fails). -> (id, staging)"""
    os.makedirs(base, exist_ok=True)
    bundle_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    while os.path.exists(os.path.join(base, bundle_id)):     # two bundles in one second
        time.sleep(1)
        bundle_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    staging = tempfile.mkdtemp(dir=base, prefix=".{}-".format(bundle_id))
    try:
        yield bundle_id, staging
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    os.rename(staging, os.path.join(base, bundle_id))


def _write_meta(project, staging, files):
    """Read the plan tree, the hitl file and the goal trees into the staged
    bundle, placed in its sources. -> the manifest fields that count them."""
    read_source = util.Sources(os.path.join(staging, "source"), files).text
    plan = read_plan(project, files, read_source)
    items = {"sections": [], "items": []}
    if project.get("hitl") and os.path.isfile(project["hitl"]):
        try:
            items = hitl.load(project["hitl"])
        except hitl.HitlError as error:
            raise PublishError("hitl file {}: {}".format(project["hitl"], error))
        for warning in hitl.resolve(items, read_source):
            say("warning: hitl " + warning)
    trees = read_goals(project, files, read_source)
    for name, data in (("plan.json", plan), ("hitl.json", items), ("goals.json", trees)):
        util.write_json(os.path.join(staging, name), data)
    # grounding: citation verdicts from <project root>/cited_papers/grounding.json (grounding.py)
    cites = grounding.read(project, files, read_source, say, marks=citemarks.load(os.path.join(staging, "citemarks.json")))
    util.write_json(os.path.join(staging, "grounding.json"), cites)
    return {"plan": {"nodes": len(plan["nodes"])}, "hitl": {"items": len(items["items"])},
            "goals": goals.count(trees), "grounding": grounding.count(cites)}


def build_bundle(project, out_base, do_build=True, chapter=None, comments=None):
    """Write a new bundle directory under out_base; -> (directory, manifest).
    `comments`: (threads, blob) for the exact comment positions, or None."""
    latex_root = project["latex_root"]
    if not os.path.isdir(latex_root):
        raise PublishError("no LaTeX root at {}".format(latex_root))
    info = git_info(latex_root)
    with _stage(out_base) as (bundle_id, staging):
        build_info = None
        if do_build and project.get("build"):
            build_info = run_build(project, latex_root, chapter, comments)
            read_root, pdf, sync = build_info["dir"], build_info["pdf"], build_info["synctex"]
        else:
            read_root, pdf, sync = latex_root, project.get("pdf"), project.get("synctex")
            if not pdf or not os.path.isfile(pdf):
                raise PublishError("no build configured and no PDF at {}".format(pdf))
            if sync and not os.path.isfile(sync):
                say("warning: no SyncTeX file at {}; links fall back to page numbers".format(sync))
                sync = None

        # sources
        files = []
        for name in source_files(latex_root, tracked_only=bool(info)):
            full = os.path.join(read_root, name)
            if not os.path.isfile(full) or os.path.islink(full) or os.path.getsize(full) > MAX_SOURCE_BYTES:
                continue
            if build_info and name in build_info["originals"]:   # the build copy carries citation marks
                data = build_info["originals"][name]
            else:
                with open(full, "rb") as handle:
                    data = handle.read()
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                continue
            target = os.path.join(staging, "source", name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as handle:
                handle.write(data)
            files.append({"path": name, "sha": repo.blob_sha(data), "bytes": len(data)})
        say("{} source files".format(len(files)))

        # pdf
        shutil.copyfile(pdf, os.path.join(staging, "document.pdf"))
        pages = pdf_pages(pdf)

        # synctex
        sync_meta = {"available": False}
        if sync:
            index = synctex.parse(sync, root=build_info["dir"] if build_info else None)
            spans = sum(len(p) for p in index["pages"]) // 6
            raw = json.dumps(index, separators=(",", ":")).encode()
            with gzip.open(os.path.join(staging, "synctex.json.gz"), "wb", compresslevel=9) as handle:
                handle.write(raw)
            sync_meta = {"available": True, "spans": spans, "pages": len(index["pages"]),
                         "files": len(index["files"]), "json_bytes": len(raw)}
            if pages is None:
                pages = len(index["pages"])
            say("SyncTeX index: {} spans on {} pages".format(spans, len(index["pages"])))

        manifest = {
            "format": FORMAT,
            "project": project["id"],
            "title": project.get("title") or project["id"],
            "bundle_id": bundle_id,
            "created": util.now(),
            "main": project["main"],
            "pdf": {"file": "document.pdf", "pages": pages, "bytes": os.path.getsize(pdf), "sha256": _sha256(pdf)},
            "synctex": sync_meta,
            "source": {"commit": info.get("commit"), "branch": info.get("branch"),
                       "prefix": info.get("prefix", ""), "dirty": info.get("dirty", False), "files": files},
        }
        util.write_json(os.path.join(staging, "citemarks.json"), build_info["marks"] if build_info else citemarks.empty())
        util.write_json(os.path.join(staging, "commentmarks.json"), build_info["pins"] if build_info else commentmarks.empty())
        util.write_json(os.path.join(staging, "linemarks.json"), build_info["lines"] if build_info else linemarks.empty())
        util.write_json(os.path.join(staging, "labels.json"), build_info["labels"] if build_info else labels_empty())   # labels
        with gzip.open(os.path.join(staging, "wordmarks.json.gz"), "wt", encoding="utf-8", compresslevel=6) as handle:
            json.dump(build_info["words"] if build_info else commentmarks.empty_words(), handle, separators=(",", ":"))
        built = os.path.join(build_info["dir"], os.path.splitext(project["main"])[0]) if build_info else None
        util.write_json(os.path.join(staging, "bib.json"), bib.read(built + ".bbl", os.path.join(build_info["dir"], project["main"])) if built else {})
        manifest.update(_write_meta(project, staging, [f["path"] for f in files]))
        manifest["build"] = ({"seconds": build_info["seconds"], "peak_rss_mb": build_info["peak_rss_mb"],
                              "commands": build_info["commands"], "passes": build_info["passes"],
                              "chapter": build_info["chapter"], "marks_dropped": build_info["marks_dropped"]}
                             if build_info else None)
        util.write_json(os.path.join(staging, "manifest.json"), manifest)
    return os.path.join(out_base, bundle_id), manifest


def read_plan(project, files, read_source):
    """The plan tree with every node's place in the bundle's sources (see
    plantree.resolve_sources). Reads only."""
    if not (project.get("plan_dir") and os.path.isdir(project["plan_dir"])):
        return {"roots": [], "nodes": {}}
    plan = plantree.resolve_sources(plantree.load(project["plan_dir"]), read_source,
                                    files=files, main=project["main"])
    hows = {}
    for node in plan["nodes"].values():
        how = (node.get("source") or {}).get("how", "none")
        hows[how] = hows.get(how, 0) + 1
    say("plan tree: {} nodes; places by {}".format(
        len(plan["nodes"]), ", ".join("{} {}".format(k, v) for k, v in sorted(hows.items())) or "none"))
    return plan


def read_goals(project, files, read_source):
    """The goal trees under the project's writing root, with marker places
    looked up in the bundle's sources. Reads only."""
    trees = goals.load(project.get("writing_root") or project["latex_root"], files, read_source,
                       latex_root=project["latex_root"])
    for error in trees["errors"]:
        say("warning: goal tree skipped: " + error)
    if trees["docs"]:
        say("goal trees: {}".format(", ".join("{} ({} nodes)".format(d["doc"], len(d["nodes"])) for d in trees["docs"])))
    return trees


def refresh_bundle(project, data_dir):
    """A new bundle that reuses the current PDF, index and sources, and rereads
    only the plan tree, the hitl file and the goal trees. Cheap; no build.
    Run it under the build lock (see `publish`), so no prune removes the
    bundle it links from."""
    old_dir, old = current_bundle(data_dir, project["id"])
    if not old:
        raise PublishError("no current bundle to refresh; publish first")
    base = bundles_dir(data_dir, project["id"])

    def link(src, dst):
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)

    with _stage(base) as (bundle_id, staging):
        shutil.copytree(old_dir, staging, copy_function=link, dirs_exist_ok=True)
        manifest = dict(old, bundle_id=bundle_id, created=util.now(), refreshed_from=old["bundle_id"])
        # write_json replaces the linked files; the old bundle keeps its own
        manifest.update(_write_meta(project, staging, [f["path"] for f in old["source"]["files"]]))
        util.write_json(os.path.join(staging, "manifest.json"), manifest)
    return os.path.join(base, bundle_id), manifest


def activate(data_dir, project_id, bundle_id, source_repo=None):
    """Serve this bundle and bring the app's snapshot repository up to it."""
    base = bundles_dir(data_dir, project_id)
    directory = os.path.join(base, util.safe_name(bundle_id))
    manifest = util.read_json(os.path.join(directory, "manifest.json"))
    if not manifest:
        raise PublishError("no bundle {} for project {}".format(bundle_id, project_id))
    work = repo.Repo(data_dir, project_id)
    if source_repo and manifest["source"].get("commit") and not work.has(manifest["source"]["commit"]):
        say("fetching history from {}".format(source_repo))
        work.fetch_from(source_repo)
    state = work.sync_bundle(directory, manifest)
    tmp = os.path.join(base, ".current.tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(bundle_id + "\n")
    os.replace(tmp, os.path.join(base, "current"))
    prune(base, bundle_id)
    if state.get("legacy_review"):
        say("note: {} desk save(s) from before saves went to the working tree are on the old branch "
            "`review` in {} and not in its `published` (left as they were; see them with "
            "git -C {} log published..review)".format(state["legacy_review"], work.dir, work.dir))
    return state


def prune(base, current, keep=KEEP_BUNDLES):
    """Delete all but the `keep` newest bundles under `base` (never `current`)."""
    names = sorted(n for n in os.listdir(base) if re.fullmatch(r"\d{8}T\d{6}Z", n))
    for name in names[:-keep] if keep else names:
        if name != current:
            shutil.rmtree(os.path.join(base, name), ignore_errors=True)


def build_lock_path(data_dir):
    """One TeX build at a time per data directory (a 300-page book with lualatex needs
    about 500 MB)."""
    return os.path.join(data_dir, "builds", ".build.lock")


def publish(project, data_dir, do_build=True, plan_only=False, to=None, remote_command=None, chapter=None):
    """The whole publish step for a project (a dict from config.Config.project),
    under the build lock. `to` is None for this machine's data directory, or
    "host:/path/to/data" to send the bundle to another machine with rsync and
    activate it there over ssh."""
    with util.file_lock(build_lock_path(data_dir)):
        if plan_only:
            directory, manifest = refresh_bundle(project, data_dir)
            activate(data_dir, project["id"], manifest["bundle_id"])
            return directory, manifest
        return _publish(project, data_dir, do_build, to, remote_command, chapter)


def _comments(data_dir, project_id):
    """The project's comments for the build's comment marks: (threads, blob). Read only."""
    st = store.Store(data_dir, project_id)
    return st.threads(), st.blob


def _publish(project, data_dir, do_build, to, remote_command, chapter=None):
    project_id = project["id"]

    source_repo = git_info(project["latex_root"]).get("toplevel")

    if to:
        host, _, remote_data = to.rpartition(":")
        stage = os.path.join(data_dir, "outgoing", util.safe_name(project_id))
        directory, manifest = build_bundle(project, stage, do_build, chapter, _comments(data_dir, project_id))
        target = "{}/bundles/{}/{}/".format(remote_data.rstrip("/"), util.safe_name(project_id), manifest["bundle_id"])
        dest = (host + ":" if host else "") + target
        shell = (["ssh", host] if host else ["sh", "-c"])
        mkdir = "mkdir -p '{}'".format(target)
        subprocess.run(shell + [mkdir], check=True)
        say("sending the bundle to {}".format(dest))
        subprocess.run(["rsync", "-a", directory.rstrip("/") + "/", dest], check=True)
        command = "{} --data '{}' activate '{}' '{}'".format(
            remote_command or "review-desk", remote_data, project_id, manifest["bundle_id"])
        say("activating there: " + command)
        subprocess.run(shell + [command], check=True)
        prune(stage, manifest["bundle_id"])
        return directory, manifest

    directory, manifest = build_bundle(project, bundles_dir(data_dir, project_id), do_build, chapter,
                                       _comments(data_dir, project_id))
    activate(data_dir, project_id, manifest["bundle_id"], source_repo=source_repo)
    return directory, manifest
