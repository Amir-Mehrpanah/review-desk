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
    commentmarks.json exact positions of the source comments' starts (see commentmarks.py)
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


def run_build(project, source_dir, chapter=None, comments=None):
    """Copy the project into the build directory and run the build commands there.
    With `chapter` (a top-level unit of the main file, chapter.py): only that unit,
    in its own directory seeded with the full build's outputs, one engine pass.
    `comments`: (threads, blob) for the exact comment positions (commentmarks.py),
    or None.

    -> {"dir", "pdf", "synctex", "seconds", "peak_rss_mb", "commands", "chapter"}
    """
    build = project["build"]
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
            return run_build(project, source_dir, None, comments)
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
            return run_build(project, source_dir, None, comments)
        say("chapter build: {} changed since the last full build; {} instead of a full build".format(
            ", ".join(changed[:3]), "reran {} on the full build's citations ({:.1f} s)".format(tool, seconds)
            if tool else "no bibliography tool in the full build, nothing to rerun"))
    main_original = chapter_mod.restrict(src, project["main"], chapter) if chapter else None
    # exact comment positions: mark each source comment's start in the build copy (commentmarks.py)
    pins = commentmarks.instrument(src, source_dir, project["main"], *(comments or ([], None)))
    # exact citation positions: mark each \cite in the build copy (citemarks.py)
    marked = citemarks.instrument(src, project["main"], source_files(source_dir, tracked_only=bool(git_info(source_dir))))
    marked["originals"].update(pins["originals"])   # the text before either kind of mark
    if main_original is not None:
        marked["originals"][project["main"]] = main_original
    commands = build.get("commands") or "auto"
    if chapter:   # one pass of the engine; the aux and bbl of the full build resolve the rest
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
        for command in commands:
            say("running " + " ".join(command))
            proc = subprocess.run(command, cwd=src, env=env, stdout=log, stderr=subprocess.STDOUT)
            if proc.returncode != 0:
                say("warning: `{}` exited {} (see {})".format(command[0], proc.returncode, log_path))
    seconds = time.time() - started
    stem = os.path.splitext(project["main"])[0]
    pdf = os.path.join(src, stem + ".pdf")
    if not os.path.isfile(pdf) or os.path.getmtime(pdf) < started - 1:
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
    pinned = commentmarks.read(os.path.join(src, os.path.splitext(os.path.basename(project["main"]))[0] + ".rdpin"),
                               pins, pdf)
    say("comment marks: {} of {} source comments placed exactly".format(
        len(pinned["marks"]), len(pinned["marks"]) + len(pinned["skipped"])))
    for s in pinned["skipped"]:
        say("comment {} ({}:{}): no exact place: {}".format(s["id"], s["file"], s["line"], s["reason"]))
    pin_check = commentmarks.verify(pdf, pinned)
    pinned["check"] = {"checked": pin_check["checked"], "off": len(pin_check["off"])} if pin_check else None
    if pin_check:
        for m in pin_check["off"][:10]:
            say("warning: comment mark {} ({}:{}) on p. {} is not at a word's start (nearest {!r})".format(
                m["id"], m["file"], m["line"], m["page"], m["near"]))
    return {"dir": src, "pdf": pdf, "synctex": sync, "seconds": round(seconds, 1),
            "peak_rss_mb": round(peak), "commands": commands, "originals": marked["originals"], "marks": marks,
            "pins": pinned, "chapter": chapter}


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
        built = os.path.join(build_info["dir"], os.path.splitext(project["main"])[0]) if build_info else None
        util.write_json(os.path.join(staging, "bib.json"), bib.read(built + ".bbl", os.path.join(build_info["dir"], project["main"])) if built else {})
        manifest.update(_write_meta(project, staging, [f["path"] for f in files]))
        manifest["build"] = ({"seconds": build_info["seconds"], "peak_rss_mb": build_info["peak_rss_mb"],
                              "commands": build_info["commands"], "chapter": build_info["chapter"]} if build_info else None)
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
