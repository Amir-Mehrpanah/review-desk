"""Publish: turn a project into a data bundle the web app can serve.

A bundle is a directory <data>/bundles/<project>/<bundle id>/ with

    manifest.json     what is inside, where it came from, build measurements
    document.pdf      the PDF
    synctex.json.gz   the SyncTeX index (see synctex.py), gzip-compressed JSON
    plan.json         the plan tree (see plantree.py)
    hitl.json         the human-in-the-loop items (see hitl.py)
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
import concurrent.futures
import contextlib
import fnmatch
import gzip
import hashlib
import itertools
import json
import multiprocessing
import os
import pickle
import re
import resource
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from . import goaldata, hitl, plantree, repo, synctex, util
from . import grounding   # grounding
from . import citemarks   # exact citation positions
from . import commentmarks   # exact comment positions
from . import linemarks   # exact line positions (the PDF change bars)
from . import store   # the comments, for their marks
from . import bib   # the bibliography for the citation hover card
from . import onlypart   # the compile level that builds only the edited part
from . import texfork   # LuaLaTeX passes forked from a warm engine
from . import scancache   # the source scans of the last build

TEXT_EXT = (".tex", ".bib", ".sty", ".cls", ".bst", ".bbx", ".cbx", ".def", ".cfg",
            ".ltx", ".tikz", ".txt", ".md")
TEXT_NAMES = ("latexmkrc", ".latexmkrc")
MAX_SOURCE_BYTES = 2 * 1024 * 1024
FORMAT = 1
KEEP_BUNDLES = 3
# the worker processes of a build's independent steps after TeX (_background): the marks'
# reading and checks, the SyncTeX index, the plan tree, the grounding
WORKERS = max(1, min(4, os.cpu_count() or 1))
# What TeX, biber, makeindex and makeglossaries leave in the build copy; a
# mirroring copy keeps them, so the next build starts warm.
BUILD_OUTPUTS = ("*.aux", "*.log", "*.pdf", "*.synctex.gz", "*.synctex", "*.synctex(busy)", "*.toc", "*.lof",
                 "*.lot", "*.lol", "*.out", "*.bbl", "*.bcf", "*.blg", "*.run.xml", "*.fls", "*.fdb_latexmk",
                 "*.idx", "*.ind", "*.ilg", "*.glo", "*.gls", "*.glg", "*.acn", "*.acr", "*.alg", "*.ist",
                 "*.slo", "*.sls", "*.slg", "*.nav", "*.snm", "*.vrb", "*.xdv",
                 # the desk's marks, written by the same TeX run as the PDF: kept with it, so
                 # a build that latexmk finds up-to-date reads the marks of that PDF
                 "*.rdcite", "*.rdpin", "*.rdword", "*.rdlin", "*.rdlab",
                 # the warm LuaLaTeX server's control directory (texfork.py): it ends when that goes
                 "/" + texfork.CTL)


# outputs of a LaTeX run left in the project folder (a local build): never copied over the
# build's own (a stale .bbl or .aux would replace the last full build's); PDFs can be figures
STALE_OUTPUTS = tuple(p for p in BUILD_OUTPUTS if p != "*.pdf")


def stale_outputs(main):
    """STALE_OUTPUTS and the job's own PDF in the project folder, as rsync excludes: a
    local build's PDF copied over the build's would be served, with the marks and
    SyncTeX of another run, whenever latexmk finds nothing to do (other PDFs can be figures)."""
    name = os.path.splitext(main)[0] + ".pdf"
    return STALE_OUTPUTS + ("/" + re.sub(r"([*?\[\\])", r"\\\1", name),)


# latexmk: what to leave out of the checksums it compares to decide on another pass.
# biblatex's run.xml: its `<internal package="biblatex" ...>` line flips state after a
# new citation without anything the next pass reads changing; luaotfload's .luc lookup
# cache: shared by every lualatex run on the machine, rewritten by any of them
LATEXMK_HASH_IGNORE = ('$hash_calc_ignore_pattern{q/xml/}=q/^\\s*<internal package="biblatex"/; '
                       '$hash_calc_ignore_pattern{q/luc/}=q/^/;')
# latexmk's line when it ran nothing: no input changed since its last run
LATEXMK_UP_TO_DATE = re.compile(r"^Latexmk: All targets .* are up-to-date", re.M)
# the compile levels (run_build): normal, the full build; part, the document up to the end of the
# edited part (onlypart.py); alone, the edited part alone, a preview (onlypart.write_alone)
LEVELS = ("normal", "part", "alone")
# the levels whose one pass runs in PART_DIR, its outputs in onlypart.OUTPUT_DIR, seeded with the full build's
PASS_LEVELS = ("part", "alone")
# how the build log names each level that may run as another (FULL_INSTEAD, PART_INSTEAD in compile.py)
LEVEL_NAMES = {"part": "edited part only", "alone": "edited part alone"}
# in the build's work_dir: the sources of the last full build, {path: git blob id} (edited_files)
FULL_SOURCES = "full-sources.json"
# in the build's work_dir: the copy of the project a part build runs in
PART_DIR = "part-src"
# the position marks put in the build copy (commentmarks.py, linemarks.py, citemarks.py), as
# they reach the .aux (in a label's or a heading's text): they typeset nothing and are numbered
# per build, so a part build's .aux lines are compared with the full build's without them
PART_MARKS = re.compile(r"\\(?:rdw|rdpm|rdlm|rdle|rdcm) ?\{\d+\}")
# in the build's work_dir: the scans of the sources for the marks (scancache.py)
SCAN_CACHE = "scans.pickle"
# in the build's work_dir: the git blob ids of the files file_shas read, by directory, with their stat
SHA_CACHE = "file-shas.pickle"
# file_shas: how much older than the scan a file's times must be for its stat to stand for its
# content next time (far beyond the kernel's timestamp granularity, a clock tick)
RACY_NS = 2 * 10 ** 9


# the calling shell's and the service manager's own bookkeeping, which differs with how the
# desk was started (SHLVL: how deep the shell is nested; _: its last command; OLDPWD, PWD: its
# directories; systemd's ids of this start of the service: INVOCATION_ID, JOURNAL_STREAM,
# SYSTEMD_EXEC_PID, MANAGERPID, and its socket and watchdog hand-over) and describes nothing
# of the build: left out of the build's environment, so builds from the server, from any
# shell and after a restart get the same one (texfork.py keys its warm server on the whole
# environment; warm() replays a server's latest pass when the environment is the same)
CALLER_ENV = ("SHLVL", "_", "OLDPWD", "PWD", "INVOCATION_ID", "JOURNAL_STREAM", "SYSTEMD_EXEC_PID", "MANAGERPID",
              "LISTEN_PID", "LISTEN_FDS", "LISTEN_FDNAMES", "NOTIFY_SOCKET", "WATCHDOG_PID", "WATCHDOG_USEC")
# in the build's environment: a digest of the rest of it, which texfork records with each pass
# (pass.json) and leaves out of its key (a TEXFORK_ variable): warm() replays a pass that
# latexmk ran, in latexmk's environment, only when the build's environment is still this one
BUILD_ENV_TAG = "TEXFORK_CALLER"


def build_environ(environ):
    """The environment of a build's commands: `environ` without CALLER_ENV (the commands run
    in the build copy, not in the caller's directory)."""
    return {k: v for k, v in environ.items() if k not in CALLER_ENV}


def build_env(build, environ):
    """The environment of the commands of `build` (a project's "build" entry) run from a
    process with environment `environ`: build_environ, the build's path and env, BUILD_ENV_TAG."""
    env = build_environ(environ)
    if build.get("path"):
        env["PATH"] = os.pathsep.join(build["path"] + [env.get("PATH", "")])
    env.update(build.get("env", {}))
    env.pop(BUILD_ENV_TAG, None)
    digest = hashlib.sha1()
    for name in sorted(env):
        if not texfork.OWN_ENV.match(name):
            digest.update(("%s=%s\0" % (name, env[name])).encode())
    env[BUILD_ENV_TAG] = digest.hexdigest()[:16]
    return env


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
    return ({"ids": {}, "made": {}, "skipped": [], "originals": {}, "words": {"files": [], "words": []},
             "inserts": {}, "excluded": {}, "word_ranges": {}}, {"ids": {}, "originals": {}}, {"ids": {}, "originals": {}})


def run_build(project, source_dir, comments=None, with_marks=None, level="normal", submit=None, after_tex=None):
    """Copy the project into the build directory and run the build commands there.
    `level` (LEVELS): "normal", the full build; "part": one engine pass, in its own copy of
    the project (PART_DIR), of the main file up to the end of the top-level part that holds
    the files of that copy changed since the last full build (edited_files, onlypart.py), its
    outputs in onlypart.OUTPUT_DIR there, seeded with the full build's; whenever that cannot
    be exact (onlypart.decide, onlypart.check) the full build runs instead, the reason said
    as FULL_INSTEAD's line. "alone": as "part", but the main file with every other part left
    out, the part's counters set to the full build's where it starts, the document ended after
    it and no page before it shipped out (onlypart.write_alone): a preview, its references from
    the full build; the "part" build instead (`part_build`: why, PART_INSTEAD's line) when the
    part does not start at the top of a page in the full build (onlypart.alone), starts
    elsewhere built alone (onlypart.check_alone) or the pass has a TeX error.
    With engine lualatex every pass runs through a warm server (texfork.py) and a full
    build instruments the main file for the part level (onlypart.instrument).
    `comments`: (threads, blob) for the exact comment positions (commentmarks.py),
    or None. `with_marks`: put the position marks in the build copy (citemarks.py,
    commentmarks.py, linemarks.py); None: the build's "marks" setting (default
    true). When the build with marks fails (no PDF, or a TeX error in its log),
    it is run again at once without any mark, its log kept as build-marked.log, and
    that PDF is the result, with `marks_dropped` saying why.

    -> {"dir", "out", "pdf", "synctex", "seconds", "peak_rss_mb", "commands", "passes", "level",
    "part", "full_build", "part_build", "marks_dropped", "engine"}; `dir`: the build copy; `out`: where its outputs
    are (`dir`, or onlypart.OUTPUT_DIR in it); `commands`: each command run; `passes`: 1 in a
    PASS_LEVELS build, None in a full build (latexmk counts its own); `part`: the part built
    (its \\input or \\include name), None in a full build; `full_build`: why a part build
    ran as a full one, else None
    While the build copy's files change (copied, marked, seeded) the locks of its warm servers
    are held (texfork.locked): no server starts there meanwhile (warm()). After TeX, each kind
    of mark is read in a worker process of `submit` (_background; None: a pool of its own).
    `after_tex(build)`: called once the build's PDF is final (no other build follows), before
    its marks are read, with {"dir", "synctex", "originals"} of the return value below.
    """
    if level not in LEVELS:
        raise PublishError("unknown compile level {!r}; one of {}".format(level, ", ".join(LEVELS)))
    with contextlib.ExitStack() as own:
        if submit is None:
            submit = own.enter_context(_background(WORKERS))
        with contextlib.ExitStack() as hold:
            return _run_build(project, source_dir, comments, with_marks, level, hold, submit, after_tex)


def _run_build(project, source_dir, comments, with_marks, level, hold, submit, after_tex):
    """run_build; `hold`: an ExitStack that holds the build copy's server locks until it is closed."""
    build = project["build"]
    main = project["main"]
    if with_marks is None:
        with_marks = build.get("marks", True) is not False
    engine = build.get("engine", "pdflatex")
    full = os.path.join(build["work_dir"], "src")
    env = build_env(build, os.environ)
    decision = counters = part_build = None
    if level in PASS_LEVELS:
        # decided before any copying where it can be, so the page shows a full build at once (compile.py)
        reason = None
        if engine != "lualatex":   # onlypart.decide's first check, before any copying
            reason = onlypart.decide(None, main, [], full, engine).reason
        elif not isinstance(util.read_json(os.path.join(build["work_dir"], FULL_SOURCES)), dict):
            reason = "no full build yet"
        if reason:
            hold.close()
            return _full_instead(project, source_dir, comments, with_marks, reason, submit, after_tex, level)
        src = os.path.join(build["work_dir"], PART_DIR)
        # its output directory (onlypart.seed refills it) neither copied nor deleted by the copy
        own = ("/" + onlypart.OUTPUT_DIR,)
        hold.enter_context(texfork.locked(src, part_args(main)))
        copy_tree(source_dir, src, mirror=True, skip=stale_outputs(main) + own)
        # the edited files: those of the copy just made, the bytes this build reads
        edited, reason = edited_files(project, src, skip=own)
        if reason:
            hold.close()
            return _full_instead(project, source_dir, comments, with_marks, reason, submit, after_tex, level)
        decision = onlypart.decide(src, main, edited, full, engine)
        if decision.reason:
            hold.close()
            return _full_instead(project, source_dir, comments, with_marks, decision.reason, submit, after_tex, level)
        if level == "alone":
            counters, part_build = onlypart.alone(decision, full, main)
            if part_build:
                say("edited part alone: {}; running the edited part only instead".format(part_build))
                level = "part"
        say("{}: {} ({} edited: {})".format(LEVEL_NAMES[level], decision.part.name, len(edited), ", ".join(edited[:5])))
        found = decision.found
    else:
        src = full
        snapshot = file_shas(source_dir, main, cache=os.path.join(build["work_dir"], SHA_CACHE))   # before the copy: an edit made during it is an edit for the next part build
        say("copying {} to {}".format(source_dir, src))
        if engine == "lualatex":
            hold.enter_context(texfork.locked(src))
        copy_tree(source_dir, src, mirror=True, skip=stale_outputs(main))
        found = None
        if engine == "lualatex":
            try:
                found = onlypart.parts(src, main)
            except onlypart.Unsupported as error:
                say("edited part builds: none for this main file ({})".format(error))
    with open(os.path.join(src, main), "rb") as handle:
        main_original = handle.read()   # the main file before any mark and any part instrumentation
    names, pins, lines, marked, labels_on = _mark(build, src, source_dir, main, comments, with_marks)
    # the parts, as read before any mark, put on the marked main file (same lines)
    if decision and counters:
        onlypart.write_alone(src, main, decision, counters, dest=main)
    elif decision:
        onlypart.write(src, main, decision, dest=main)
    elif found:
        why = onlypart.instrument(src, main, found)
        if why:
            say("edited part builds: none for this main file ({})".format(why))
    if decision or found:
        marked["originals"][main] = main_original
    commands = build.get("commands") or "auto"
    out_dir = src
    if decision:
        out_dir = os.path.join(src, onlypart.OUTPUT_DIR)
        onlypart.seed(full, out_dir, main)
        # the warm server of this part build's own copy (texfork.py), as for the full build
        commands = [texfork.client() + part_args(main)]
    elif commands == "auto":
        if shutil.which("latexmk", path=env.get("PATH")):
            commands = [["latexmk", "-e", LATEXMK_HASH_IGNORE, "-" + ("pdf" if engine == "pdflatex" else engine)] +
                        (texfork.latexmk_args() if engine == "lualatex" else []) +
                        ["-synctex=1", "-interaction=nonstopmode", main]]
        else:
            commands = [[sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "texbuild.py"),
                         "--engine", engine, main]]
    stem = os.path.splitext(os.path.basename(main))[0]
    job = os.path.join(out_dir, stem)
    pdf = job + ".pdf"
    syncs = (job + ".synctex.gz", job + ".synctex")
    before = {p: _stamp(p) for p in (pdf,) + syncs}
    codes = []
    started = time.time()
    log_path = os.path.join(build["work_dir"], "build.log")
    hold.close()   # the copy is ready: its passes take the server locks themselves
    with open(log_path, "wb") as log:
        def run(command):
            say("running " + " ".join(command))
            log.flush()
            start = log.tell()
            proc = subprocess.run(command, cwd=src, env=env, stdout=log, stderr=subprocess.STDOUT)
            if proc.returncode != 0:
                say("warning: `{}` exited {} (see {})".format(command[0], proc.returncode, log_path))
            with open(log_path, "rb") as handle:
                handle.seek(start)
                return proc.returncode, handle.read().decode("utf-8", errors="replace")
        for command in commands:
            if command[0] == "latexmk" and "-g" not in command:
                lost = missing_outputs(src, main)
                if lost:
                    # latexmk tracks its inputs, not whether the outputs of its last run are all still there
                    say("latexmk: {} of its last run's outputs missing ({}); forcing a run (-g)".format(
                        len(lost), ", ".join(lost[:5])))
                    command = command[:1] + ["-g"] + command[1:]
            code, said = run(command)
            if code != 0 and command[0] == "latexmk" and LATEXMK_UP_TO_DATE.search(said):
                # nothing changed since a run that failed: latexmk only repeats that it failed;
                # forced once (-g), so this build's log has the errors and its PDF is this build's
                say("latexmk: no input changed since its last run, which failed; running it again (-g)")
                code, said = run(command[:1] + ["-g"] + command[1:])
            codes.append(code)
    seconds = time.time() - started
    if counters:
        # the part alone: as it starts in the full build, and with no TeX error that the material
        # left out would have prevented (else the edited part only, which runs all before it)
        error = first_tex_error(job + ".log", started - 1)
        why = ("a TeX error built alone ({})".format(error) if error else
               onlypart.check_alone(full, out_dir, main, decision.part))
        if why:
            say("edited part alone: {}; running the edited part only instead".format(why))
            out = run_build(project, source_dir, comments, with_marks, "part", submit, after_tex)
            out["part_build"] = why
            return out
    elif decision:
        why = onlypart.check(full, out_dir, main, decision.part, ignore=PART_MARKS)
        if why:
            return _full_instead(project, source_dir, comments, with_marks, why, submit, after_tex)
    # this build's output: written by its commands, or left as it is by commands that all
    # succeeded (latexmk exits 0 with "All targets are up-to-date" when no input changed)
    clean = all(code == 0 for code in codes)
    def current(path):
        return _stamp(path) is not None and (clean or _stamp(path) != before[path])
    fresh = current(pdf)
    if with_marks and (pins["originals"] or lines["originals"] or marked["ids"] or labels_on):   # labels: or labels_on
        failed = first_tex_error(job + ".log", started - 1) or (None if fresh else "the build produced no PDF")
        if failed:
            # the marks must never cost the PDF: build again at once without any
            shutil.copyfile(log_path, os.path.join(build["work_dir"], "build-marked.log"))
            say("marks dropped: the build with marks failed ({}); building again without marks".format(failed))
            out = run_build(project, source_dir, comments, with_marks=False, level=level, submit=submit, after_tex=after_tex)
            out["marks_dropped"] = failed
            return out
    if not fresh:
        raise PublishError("the build produced no PDF; see {}".format(log_path))
    if not decision:
        # what the part level compares the sources with (edited_files)
        util.write_json(os.path.join(build["work_dir"], FULL_SOURCES), snapshot)
    sync = next((p for p in syncs if current(p)), None)
    if not sync:
        say("warning: the build wrote no SyncTeX file; is -synctex=1 in the command?")
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0
    # the marks' inputs, for the workers of `submit` to inherit when they fork (_share): no copy
    # of them goes through a pipe
    shared = _share({"pins": pins, "lines": lines, "names": names, "originals": marked["originals"]})
    if after_tex:
        after_tex({"dir": src, "synctex": sync, "originals": marked["originals"]})
    # the labels, comment and line marks read and checked in workers, the citation marks here,
    # all with the PDF's words, read here once (pdftotext) and handed to the workers
    labels_job = submit(_label_marks, shared, job + ".rdlab", pdf, src, labels_on)   # labels
    pages = citemarks.pdf_words(pdf) if with_marks else None
    jobs = [submit(_comment_marks, shared, job + ".rdpin", job + ".rdword", pdf, pages),
            submit(_line_marks, shared, job + ".rdlin", pdf, pages)]
    marks, check = _cite_marks(job + ".rdcite", marked["ids"], pdf, pages)
    (pinned, words, pin_check), (placed, line_check) = [f.result() for f in jobs]
    labels = labels_job.result()   # labels
    _FORKED.pop(shared)
    if marks["unplaced"]:
        say("warning: {} typeset citations left no position annotation in the PDF".format(marks["unplaced"]))
    say("citation marks: {} of {} citations placed".format(len({(m["file"], m["line"], m["nth"]) for m in marks["marks"]}),
                                                            len(marked["ids"])))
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
    say("word marks: {} of {} words placed".format(sum(1 for m in words["marks"] if m[0] % 2 == 0), len(words["words"])))
    say("comment marks: {} of {} source comments placed exactly".format(
        len(pinned["marks"]), len(pinned["marks"]) + len(pinned["skipped"])))
    for s in pinned["skipped"]:
        say("comment {} ({}:{}): no exact place: {}".format(s["id"], s["file"], s["line"], s["reason"]))
    pinned["check"] = {"checked": pin_check["checked"], "off": len(pin_check["off"])} if pin_check else None
    if pin_check:
        for m in pin_check["off"][:10]:
            say("warning: comment mark {} ({}:{}) on p. {} is not at a word's end (nearest {!r})".format(
                m["id"], m["file"], m["line"], m["page"], m["near"]))
    say("line marks: {} of {} placed exactly".format(placed["placed"], placed["made"]))
    placed["check"] = {"checked": line_check["checked"], "off": len(line_check["off"])} if line_check else None
    if line_check:
        for m in line_check["off"][:10]:
            say("warning: line mark {}:{} ({}) on p. {} is not at a word's {}".format(
                m["file"], m["line"], m["kind"], m["page"], "start" if m["kind"] == "start" else "end"))
    say("label marks: {} of {} labels placed exactly".format(sum(1 for e in labels["labels"] if "page" in e),
                                                             len(labels["labels"])))   # labels
    return {"dir": src, "out": out_dir, "pdf": pdf, "synctex": sync, "seconds": round(seconds, 1),
            "peak_rss_mb": round(peak), "commands": commands, "passes": 1 if decision else None,
            "originals": marked["originals"], "marks": marks,
            "pins": pinned, "words": words, "lines": placed, "level": level,
            "part": decision.part.name if decision else None, "full_build": None, "part_build": part_build,
            "marks_dropped": None, "labels": labels,   # labels
            "engine": engine}


def _cite_marks(path, ids, pdf, pages):
    """citemarks.read and citemarks.verify (`pages`: citemarks.pdf_words(pdf), or None): (marks, check)."""
    citemarks.known_words(pdf, pages)
    marks = citemarks.read(path, ids, pdf)
    return marks, citemarks.verify(pdf, marks)


def _comment_marks(shared, pins_path, words_path, pdf, pages):
    """commentmarks.read, read_words and verify of the shared "pins" (`pages`: as _cite_marks):
    (pinned, words, check)."""
    pins = _shared(shared)["pins"]
    citemarks.known_words(pdf, pages)
    pinned = commentmarks.read(pins_path, pins, pdf)
    return pinned, commentmarks.read_words(words_path, pins), commentmarks.verify(pdf, pinned)


def _line_marks(shared, path, pdf, pages):
    """linemarks.read and linemarks.verify of the shared "lines" (`pages`: as _cite_marks): (placed, check)."""
    citemarks.known_words(pdf, pages)
    placed = linemarks.read(path, _shared(shared)["lines"], pdf)
    return placed, linemarks.verify(pdf, placed)


def _label_marks(shared, path, pdf, src, on):
    """label_marks_read with the shared "names" and "originals"."""
    inputs = _shared(shared)
    return label_marks_read(path, pdf, src, inputs["names"], inputs["originals"], on)


# What the worker processes of _background inherit when they fork: objects put here before a
# pool's first submit (it forks its workers then) are read by its jobs without being copied
# through a pipe. token -> object
_FORKED = {}
_TOKENS = itertools.count()


def _share(obj):
    """Put `obj` in _FORKED for the workers a pool forks from now on. -> its token."""
    token = next(_TOKENS)
    _FORKED[token] = obj
    return token


def _shared(token):
    """The object of `token` (_share), in a worker forked after it was shared."""
    if token not in _FORKED:
        raise PublishError("internal: a worker forked before its inputs were shared")
    return _FORKED[token]


def _mark(build, src, source_dir, main, comments, with_marks):
    """Put the position marks in the build copy `src` of `source_dir` (citemarks.py,
    commentmarks.py, linemarks.py, labels; none without `with_marks`).
    -> (names, pins, lines, marked, labels_on); marked["originals"]: every marked file's text before any mark."""
    names = source_files(source_dir, tracked_only=bool(git_info(source_dir)))
    if with_marks:
        # the scans of the files' text from the last build: only a changed file is scanned again (scancache.py)
        cache = scancache.ScanCache(os.path.join(build["work_dir"], SCAN_CACHE))
        # exact comment and word positions: mark each source comment's end and the words in the build copy (commentmarks.py)
        pins = commentmarks.instrument(src, source_dir, main, *(comments or ([], None)), files=names,
                                       cache=cache)
        # exact line positions: mark each line's text, in the same original text as the comment and word marks (linemarks.py)
        lines = linemarks.instrument(src, source_dir, main, names, pins, cache=cache)
        cache.save()
        # exact citation positions: mark each \cite in the build copy (citemarks.py)
        marked = citemarks.instrument(src, main, names)
    else:
        pins, lines, marked = _no_marks()
    marked["originals"].update(lines["originals"])
    marked["originals"].update(pins["originals"])   # the text before any kind of mark
    labels_on = with_marks and label_marks_instrument(src, main, marked["originals"])   # labels
    return names, pins, lines, marked, labels_on


def part_args(main):
    """The lualatex options and file of a part build's pass (onlypart.command), run in PART_DIR."""
    return onlypart.command(main, onlypart.OUTPUT_DIR, main)[1:]


def _full_instead(project, source_dir, comments, with_marks, reason, submit, after_tex, level="part"):
    """The full build, run for a build at `level` (PASS_LEVELS) that cannot be done, `reason`
    said (compile.FULL_INSTEAD)."""
    say("{}: {}; running the full build instead".format(LEVEL_NAMES[level], reason))
    out = run_build(project, source_dir, comments, with_marks, "normal", submit, after_tex)
    out["full_build"] = reason
    return out


def file_shas(directory, main, skip=(), cache=None):
    """{path: git blob id} of every file the build copies from `directory` (copy_tree: all
    but .git and stale_outputs(main)), also leaving out `skip` (more such patterns), read
    as TeX reads them in the copy: through symbolic links (rsync -a copies a link as a
    link, which TeX follows), so a linked directory's files are under the link's path and a
    linked file's id is its target's; a link to nothing has "link <target>".
    `cache`: a file (SHA_CACHE) that keeps each file's id with its stat (device, inode, size,
    modification and change times in ns) for the next call on `directory`: a file whose stat
    is the same is not read again. The kernel sets the change time on every write (no program
    can set it back), so the same stat is the same content, except for a file written within
    the clock's granularity of its stat being taken: an entry is kept only for a file whose
    times are RACY_NS older than the start of the call (git's rule for its index)."""
    started = time.time_ns()
    root = os.path.abspath(directory)
    caches = _read_pickle(cache) if cache else {}
    known, kept = caches.get(root, {}), {}
    patterns = stale_outputs(main) + tuple(skip)
    anchored = {p[1:].replace("\\", "") for p in patterns if p.startswith("/")}
    leaves = [p for p in patterns if not p.startswith("/")]
    out = {}
    for base, dirs, files in os.walk(directory, followlinks=True):
        rel = os.path.relpath(base, directory).replace(os.sep, "/")
        rel = "" if rel == "." else rel + "/"
        here = os.path.realpath(base)
        def cycle(d):   # a link to a directory that holds this one: TeX's paths through it never end
            there = os.path.realpath(os.path.join(base, d))
            return here == there or here.startswith(there.rstrip(os.sep) + os.sep)
        dirs[:] = [d for d in dirs if d != ".git" and rel + d not in anchored and not cycle(d)]
        for leaf in files:
            name = rel + leaf
            path = os.path.join(base, leaf)
            if leaf == ".git" or name in anchored or any(fnmatch.fnmatchcase(leaf, p) for p in leaves):
                continue
            if not os.path.exists(path):   # a link to nothing, copied as it is
                out[name] = "link " + os.readlink(path)
                continue
            st = os.stat(path)
            if not stat.S_ISREG(st.st_mode):   # a fifo or device: nothing TeX reads as a source
                continue
            stamp = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            hit = known.get(path)
            if hit and hit[0] == stamp:
                out[name] = hit[1]
            else:
                with open(path, "rb") as handle:
                    out[name] = repo.blob_sha(handle.read())
            if max(st.st_mtime_ns, st.st_ctime_ns) < started - RACY_NS:
                kept[path] = (stamp, out[name])
    if cache:
        caches[root] = kept
        _write_pickle(cache, caches)
    return out


def _read_pickle(path):
    """The object pickled in `path`; {} when it is missing or unreadable."""
    try:
        with open(path, "rb") as handle:
            return pickle.load(handle)
    except Exception:
        return {}


def _write_pickle(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".tmp-")
    with os.fdopen(fd, "wb") as handle:
        pickle.dump(data, handle, protocol=pickle.HIGHEST_PROTOCOL)
    os.replace(tmp, path)


def edited_files(project, directory, skip=()):
    """The files in `directory` (file_shas, `skip`) that differ from the sources of the last
    full build (FULL_SOURCES, by git blob id: the desk's change tracking), added or removed
    since: ([path], None), or (None, why there is nothing to compare with). A part build
    passes its own copy of the project, after copying: the edited files are then those of
    the very bytes it builds, whenever an edit was made."""
    then = util.read_json(os.path.join(project["build"]["work_dir"], FULL_SOURCES))
    if not isinstance(then, dict):
        return None, "no full build yet"
    now = file_shas(directory, project["main"], skip, cache=os.path.join(project["build"]["work_dir"], SHA_CACHE))
    return sorted(n for n in set(now) | set(then) if now.get(n) != then.get(n)), None


# ---- labels: the exact PDF place of every \label (labels.json) ----------------------
# A \label typesets nothing, so SyncTeX has no box for a line that holds only one. Before
# TeX runs, LABEL_MACROS go on main's \documentclass line in the build copy (never the
# project, never the bundle's sources) and add to LaTeX's `label` hook (the kernel runs it
# inside every \label, between its \@bsphack and \@esphack, for pdflatex and lualatex
# alike, in a full and a part build): a zero-size PDF annotation `rdlb-K` at the point
# where the \label stands (the engine writes its /Rect in page coordinates) and a line
# `K page line key` in `<job>.rdlab`, written at shipout (`line`: \inputlineno where the
# \label ran). `label_marks_read` joins each line with its annotation and with the one
# `\label{key}` of the sources on that line. A label gets a place only when all of this
# is exact: its \label is in the sources (not made by a macro), TeX ran it on that line
# (amsmath runs a display's \label at the display's end) and typeset it exactly once.
# The same hook takes the desk's position marks (\rdw, \rdpm, \rdlm, \rdle, \rdcm and their
# number) out of the label's name (\@currentlabelname: hyperref's nameref writes a heading's
# title, marks and all, to the .aux): the .aux is then the unmarked build's, and an edit
# that renumbers marks changes no .aux line (no extra pass, no part-build difference).
# A kernel without the `label` hook (TeX Live before 2023) gets the same from \label itself,
# wrapped at the end of \begin{document}, after the packages (hyperref, nameref) redefined it.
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
% the mark of one \label{#1}: a zero-size annotation rdlb-K where it stands, and `K page line key`
\def\rdlab@do#1{\global\advance\rdlab@n\@ne
  \begingroup\edef\x{\endgroup
    \noexpand\rdlab@annot{/Subtype/Link/Border[0 0 0]/NM(rdlb-\the\rdlab@n)}%
    \write\rdlab@out{\the\rdlab@n\space\noexpand\the\noexpand\ReadonlyShipoutCounter
      \space\the\inputlineno\space\detokenize{#1}}}\x}
% each mark `\rd<kind> {<number>}` taken out of the label's name, as nameref's sanitizing left
% it (a string; this top-level hook code runs after the packages'): \rdlab@cut@<kind> splits
% the name at each mark, the mark \rdlab@end@<kind> put last stops it
\def\rdlab@mk#1{%
  \expandafter\edef\csname rdlab@end@#1\endcsname{\detokenize\expandafter{\csname rd#1\endcsname}\string{\string}}%
  \begingroup\edef\x{\endgroup
    \def\expandafter\noexpand\csname rdlab@cut@#1\endcsname####1\detokenize\expandafter{\csname rd#1\endcsname}\string{####2\string}####3\noexpand\rdlab@stop{%
      \noexpand\rdlab@add{####1}\noexpand\rdlab@next{#1}{####3}}}\x}
\def\rdlab@add#1{\expandafter\def\expandafter\rdlab@acc\expandafter{\rdlab@acc#1}}
\def\rdlab@next#1#2{\ifx\relax#2\relax\expandafter\@gobble\else\expandafter\@firstofone\fi
  {\csname rdlab@cut@#1\endcsname#2\rdlab@stop}}
\def\rdlab@strip#1{\let\rdlab@acc\@empty
  \edef\rdlab@tmp{\unexpanded\expandafter{\@currentlabelname}\csname rdlab@end@#1\endcsname}%
  \expandafter\rdlab@go\expandafter{\rdlab@tmp}{#1}%
  \let\@currentlabelname\rdlab@acc}
\def\rdlab@go#1#2{\csname rdlab@cut@#2\endcsname#1\rdlab@stop}
\rdlab@mk{w}\rdlab@mk{pm}\rdlab@mk{lm}\rdlab@mk{le}\rdlab@mk{cm}
\def\rdlab@names{\ifdefined\@currentlabelname
  \rdlab@strip{w}\rdlab@strip{pm}\rdlab@strip{lm}\rdlab@strip{le}\rdlab@strip{cm}\fi}
\ifdefined\AddToHookWithArguments
\AddToHookWithArguments{label}{\rdlab@do{#1}}
\AddToHook{label}{\rdlab@names}
\else\ifdefined\AddToHook
% a kernel without the `label` hook (before 2023-06): \label as the packages left it at the end
% of \begin{document}, wrapped (an optional argument, cleveref's, passed on)
\AddToHook{begindocument/end}{\let\rdlab@label\label
  \protected\def\label{\@ifnextchar[\rdlab@labelopt\rdlab@labelone}}
\def\rdlab@labelone#1{\rdlab@names\rdlab@label{#1}\@bsphack\rdlab@do{#1}\@esphack}
\def\rdlab@labelopt[#1]#2{\rdlab@names\rdlab@label[#1]{#2}\@bsphack\rdlab@do{#2}\@esphack}
\fi\fi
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


def missing_outputs(src, main):
    """The files the last engine run wrote in `src` (OUTPUT lines of its -recorder file,
    <job>.fls; files it wrote elsewhere, such as kpathsea's test file in a texmf tree, are
    not this build's) that are not there now: [path]; [] without that file."""
    try:
        with open(os.path.join(src, os.path.splitext(os.path.basename(main))[0] + ".fls"), encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        if line.startswith("OUTPUT "):
            name = line[len("OUTPUT "):].strip()
            path = os.path.normpath(os.path.join(src, name))
            if os.path.relpath(path, src).startswith(".."):
                continue
            if name not in out and not os.path.exists(path):
                out.append(name)
    return out


def _stamp(path):
    """What tells a file's versions apart: (inode, size, mtime in ns); None when it is missing."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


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
        boxes = {n + 1: page.mediabox for n, page in enumerate(citemarks.reader(pdf).pages)}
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


def _write_meta(project, staging, files, data_dir=None):
    """Read the plan tree (with its nodes' goal data), the hitl file and the citation
    grounding into the staged bundle, placed in its sources (_write_plan, _write_grounding).
    -> the manifest fields that count them."""
    out = {}
    for write in (_write_plan, _write_grounding):
        fields, said = write(project, staging, files, data_dir)
        for line in said:
            say(line)
        out.update(fields)
    return out


def _write_plan(project, staging, files, data_dir=None):
    """Read the plan tree (with its nodes' goal data) and the hitl file into the staged
    bundle, placed in its sources. -> (the manifest fields that count them, the lines to say)."""
    said = []
    read_source = util.Sources(os.path.join(staging, "source"), files).text
    plan = read_plan(project, files, read_source, said.append)
    items = {"sections": [], "items": []}
    if project.get("hitl") and os.path.isfile(project["hitl"]):
        try:
            items = hitl.load(project["hitl"])
        except hitl.HitlError as error:
            raise PublishError("hitl file {}: {}".format(project["hitl"], error))
        places = hitl.Places(data_dir, project["id"]) if data_dir else None
        for warning in hitl.resolve(items, read_source, places):
            said.append("warning: hitl " + warning)
        if places:
            places.save()
    for name, data in (("plan.json", plan), ("hitl.json", items)):
        util.write_json(os.path.join(staging, name), data)
    return {"plan": {"nodes": len(plan["nodes"])}, "hitl": {"items": len(items["items"])}}, said


def _write_grounding(project, staging, files, data_dir=None):
    """Citation verdicts from <project root>/cited_papers/grounding.json (grounding.py), placed
    in the staged bundle's sources and its citemarks.json. -> (the manifest field, the lines to say)."""
    said = []
    read_source = util.Sources(os.path.join(staging, "source"), files).text
    followed = grounding.Marks(data_dir, project["id"]) if data_dir else None
    cites = grounding.read(project, files, read_source, said.append,
                           marks=citemarks.load(os.path.join(staging, "citemarks.json")), followed=followed)
    if followed:
        followed.save()
    util.write_json(os.path.join(staging, "grounding.json"), cites)
    return {"grounding": grounding.count(cites)}, said


def _synctex_index(sync, root, out):
    """Parse the SyncTeX file `sync` (synctex.parse, `root`) and write its index to `out`
    (gzip-compressed JSON). -> the manifest's counts of it."""
    index = synctex.parse(sync, root=root)
    raw = json.dumps(index, separators=(",", ":")).encode()
    with gzip.open(out, "wb", compresslevel=9) as handle:
        handle.write(raw)
    return {"available": True, "spans": sum(len(p) for p in index["pages"]) // 6, "pages": len(index["pages"]),
            "files": len(index["files"]), "json_bytes": len(raw)}


@contextlib.contextmanager
def _background(workers=1):
    """-> submit(fn, *args) -> a future: fn runs in one of `workers` forked processes, beside
    the caller's work (pure Python work in a thread would wait for the caller's), with what
    the caller has read by then (a worker forks when it is first needed); inline, its future
    done at once, where processes cannot be forked."""
    if "fork" not in multiprocessing.get_all_start_methods():
        def inline(fn, *args):
            future = concurrent.futures.Future()
            try:
                future.set_result(fn(*args))
            except Exception as error:
                future.set_exception(error)
            return future
        yield inline
        return
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("fork")) as pool:
        yield pool.submit


def _write_sources(staging, latex_root, tracked, read_root, originals):
    """The text sources of `latex_root` (source_files, `tracked`: from git) into the staged
    bundle, as the build read them: from `read_root`, or `originals` (name -> bytes: the
    text of a file the build copy carries marks in). -> [{"path", "sha", "bytes"}]"""
    files = []
    for name in source_files(latex_root, tracked_only=tracked):
        full = os.path.join(read_root, name)
        if not os.path.isfile(full) or os.path.islink(full) or os.path.getsize(full) > MAX_SOURCE_BYTES:
            continue
        if name in originals:   # the build copy carries marks
            data = originals[name]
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
    return files


def build_bundle(project, out_base, do_build=True, comments=None, level="normal", data_dir=None):
    """Write a new bundle directory under out_base; -> (directory, manifest).
    `comments`: (threads, blob) for the exact comment positions, or None."""
    latex_root = project["latex_root"]
    if not os.path.isdir(latex_root):
        raise PublishError("no LaTeX root at {}".format(latex_root))
    info = git_info(latex_root)
    with _stage(out_base) as (bundle_id, staging), _background(WORKERS) as submit:
        early = {}

        def final(read_root, sync, originals, build_dir):
            """The PDF is final: its SyncTeX index and the plan tree (with the hitl items) start in
            workers, beside the marks' reading, once the sources are written."""
            early["sync"] = submit(_synctex_index, sync, build_dir, os.path.join(staging, "synctex.json.gz")) if sync else None
            early["files"] = _write_sources(staging, latex_root, bool(info), read_root, originals)
            early["plan"] = submit(_write_plan, project, staging, [f["path"] for f in early["files"]], data_dir)

        build_info = None
        if do_build and project.get("build"):
            build_info = run_build(project, latex_root, comments, level=level, submit=submit,
                                   after_tex=lambda built: final(built["dir"], built["synctex"], built["originals"], built["dir"]))
            pdf = build_info["pdf"]
        else:
            pdf, sync = project.get("pdf"), project.get("synctex")
            if not pdf or not os.path.isfile(pdf):
                raise PublishError("no build configured and no PDF at {}".format(pdf))
            if sync and not os.path.isfile(sync):
                say("warning: no SyncTeX file at {}; links fall back to page numbers".format(sync))
                sync = None
            final(latex_root, sync, {}, None)
        files, sync_job = early["files"], early["sync"]
        say("{} source files".format(len(files)))
        # the grounding, in a worker, placed in the sources and the citation marks
        util.write_json(os.path.join(staging, "citemarks.json"), build_info["marks"] if build_info else citemarks.empty())
        meta_jobs = [early["plan"], submit(_write_grounding, project, staging, [f["path"] for f in files], data_dir)]

        # pdf
        shutil.copyfile(pdf, os.path.join(staging, "document.pdf"))
        pages = pdf_pages(pdf)

        manifest = {
            "format": FORMAT,
            "project": project["id"],
            "title": project.get("title") or project["id"],
            "bundle_id": bundle_id,
            "created": util.now(),
            "main": project["main"],
            "pdf": {"file": "document.pdf", "pages": pages, "bytes": os.path.getsize(pdf), "sha256": _sha256(pdf)},
            "synctex": {"available": False},
            "source": {"commit": info.get("commit"), "branch": info.get("branch"),
                       "prefix": info.get("prefix", ""), "dirty": info.get("dirty", False), "files": files},
        }
        util.write_json(os.path.join(staging, "commentmarks.json"), build_info["pins"] if build_info else commentmarks.empty())
        util.write_json(os.path.join(staging, "linemarks.json"), build_info["lines"] if build_info else linemarks.empty())
        util.write_json(os.path.join(staging, "labels.json"), build_info["labels"] if build_info else labels_empty())   # labels
        raw = json.dumps(build_info["words"] if build_info else commentmarks.empty_words(), separators=(",", ":")).encode()
        with gzip.open(os.path.join(staging, "wordmarks.json.gz"), "wb", compresslevel=6) as handle:
            handle.write(raw)
        # the build's outputs: in its output directory (a part build's: onlypart.OUTPUT_DIR)
        built = os.path.join(build_info["out"], os.path.splitext(os.path.basename(project["main"]))[0]) if build_info else None
        util.write_json(os.path.join(staging, "bib.json"), bib.read(built + ".bbl", os.path.join(build_info["dir"], project["main"])) if built else {})
        for job in meta_jobs:
            fields, said = job.result()
            for line in said:
                say(line)
            manifest.update(fields)
        if sync_job:
            manifest["synctex"] = sync_job.result()
            if manifest["pdf"]["pages"] is None:
                manifest["pdf"]["pages"] = manifest["synctex"]["pages"]
            say("SyncTeX index: {} spans on {} pages".format(manifest["synctex"]["spans"], manifest["synctex"]["pages"]))
        manifest["build"] = ({"seconds": build_info["seconds"], "peak_rss_mb": build_info["peak_rss_mb"],
                              "commands": build_info["commands"], "passes": build_info["passes"],
                              "level": build_info["level"], "part": build_info["part"],
                              "full_build": build_info["full_build"], "part_build": build_info.get("part_build"),
                              "marks_dropped": build_info["marks_dropped"], "engine": build_info.get("engine")}
                             if build_info else None)
        util.write_json(os.path.join(staging, "manifest.json"), manifest)
    return os.path.join(out_base, bundle_id), manifest


def read_plan(project, files, read_source, log=say):
    """The plan tree with every node's place in the bundle's sources (see
    plantree.resolve_sources) and its goal data (goaldata.attach). Reads only."""
    if not (project.get("plan_dir") and os.path.isdir(project["plan_dir"])):
        return {"roots": [], "nodes": {}}
    plan = plantree.resolve_sources(plantree.load(project["plan_dir"]), read_source,
                                    files=files, main=project["main"])
    goaldata.attach(plan, project["plan_dir"], lambda text: log("warning: " + text))
    hows = {}
    for node in plan["nodes"].values():
        how = (node.get("source") or {}).get("how", "none")
        hows[how] = hows.get(how, 0) + 1
    log("plan tree: {} nodes; places by {}".format(
        len(plan["nodes"]), ", ".join("{} {}".format(k, v) for k, v in sorted(hows.items())) or "none"))
    return plan


def live_plan(project, directory, manifest, log=say):
    """The plan tree as it is on disk now (its plan files and goal data), placed in the
    sources of the bundle at `directory` (read_plan): a node whose plan file came after
    the bundle was published is in it (its editor place is the plan check's, on disk
    now). Without the project's plan dir on this machine: the bundle's plan.json."""
    if not (project and project.get("plan_dir") and os.path.isdir(project["plan_dir"])):
        return util.read_json(os.path.join(directory, "plan.json"), default={"roots": [], "nodes": {}})
    files = [f["path"] for f in manifest["source"]["files"]]
    return read_plan(project, files, util.Sources(os.path.join(directory, "source"), files).text, log)


def refresh_bundle(project, data_dir):
    """A new bundle that reuses the current PDF, index and sources, and rereads
    only the plan tree (with its goal data) and the hitl file. Cheap; no build.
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
        manifest.update(_write_meta(project, staging, [f["path"] for f in old["source"]["files"]], data_dir))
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


def publish(project, data_dir, do_build=True, plan_only=False, to=None, remote_command=None, level="normal"):
    """The whole publish step for a project (a dict from config.Config.project),
    under the build lock. `to` is None for this machine's data directory, or
    "host:/path/to/data" to send the bundle to another machine with rsync and
    activate it there over ssh. `level`: the compile level (run_build, LEVELS)."""
    with util.file_lock(build_lock_path(data_dir)):
        if plan_only:
            directory, manifest = refresh_bundle(project, data_dir)
            activate(data_dir, project["id"], manifest["bundle_id"])
            return directory, manifest
        return _publish(project, data_dir, do_build, to, remote_command, level)


def warm(project, data_dir):
    """Have the warm LuaLaTeX servers (texfork.py) of the project's next builds ready, without
    building: the full build's, by running its latest pass again with `texfork.py --warm` (latexmk
    ran it, in an environment of its own: only while the build's environment is still the one it
    ran in, BUILD_ENV_TAG), and the part build's, after making its copy of the project as a part
    build makes it (PART_DIR: copied, marked, its parts instrumented, its output directory seeded
    from the last full build). A server that is ready is kept. For the desk to run in the
    background when it starts and after each build (compile.py): not while a build runs, and a
    build that starts meanwhile waits for the server lock only while a server starts, then forks
    from that server."""
    build = project.get("build") or {}
    if build.get("engine") != "lualatex":
        return
    lock = build_lock_path(data_dir)
    if not util.lock_is_free(lock):
        say("warm: a build is running; it starts its own servers")
        return
    main = project["main"]
    env = build_env(build, os.environ)
    own = {k: v for k, v in env.items() if texfork.OWN_ENV.match(k)}
    full = os.path.join(build["work_dir"], "src")
    for last in texfork.last_passes(full):
        if last["env"].get(BUILD_ENV_TAG) != env[BUILD_ENV_TAG]:
            say("warm: the full build's latest pass ran in another environment; its next pass starts its server")
            continue
        _warm_server(full, last["args"], dict({k: v for k, v in last["env"].items() if not texfork.OWN_ENV.match(k)}, **own))
    if not isinstance(util.read_json(os.path.join(build["work_dir"], FULL_SOURCES)), dict):
        return   # no full build yet: no part build
    src = os.path.join(build["work_dir"], PART_DIR)
    with texfork.locked(src, part_args(main)):
        if not util.lock_is_free(lock):
            say("warm: a build started; it makes its own copy")
            return
        copy_tree(project["latex_root"], src, mirror=True, skip=stale_outputs(main) + ("/" + onlypart.OUTPUT_DIR,))
        try:
            found = onlypart.parts(src, main)
        except onlypart.Unsupported as error:
            say("warm: no part builds ({})".format(error))
            return
        _mark(build, src, project["latex_root"], main, _comments(data_dir, project["id"]),
              build.get("marks", True) is not False)
        if onlypart.instrument(src, main, found):
            return
        onlypart.seed(full, os.path.join(src, onlypart.OUTPUT_DIR), main)
    _warm_server(src, part_args(main), env)


def _warm_server(directory, args, env):
    """texfork.py --warm: the server of a pass with `args` in `directory`, environment `env`, ready."""
    say("warm: {} in {}".format(" ".join(args), directory))
    proc = subprocess.run(texfork.client() + ["--warm"] + args, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for line in proc.stdout.decode(errors="replace").splitlines():
        say("warm: " + line)


def _comments(data_dir, project_id):
    """The project's comments for the build's comment marks: (threads, locate). Read only."""
    st = store.Store(data_dir, project_id)
    return st.threads(), st.locate


def _publish(project, data_dir, do_build, to, remote_command, level="normal"):
    project_id = project["id"]

    source_repo = git_info(project["latex_root"]).get("toplevel")

    if to:
        host, _, remote_data = to.rpartition(":")
        stage = os.path.join(data_dir, "outgoing", util.safe_name(project_id))
        directory, manifest = build_bundle(project, stage, do_build, _comments(data_dir, project_id), level, data_dir)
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

    directory, manifest = build_bundle(project, bundles_dir(data_dir, project_id), do_build,
                                       _comments(data_dir, project_id), level, data_dir)
    activate(data_dir, project_id, manifest["bundle_id"], source_repo=source_repo)
    return directory, manifest
