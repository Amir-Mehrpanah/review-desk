#!/usr/bin/env python3
"""Check that the desk's marks change nothing in a project's PDF (README, Tests).

Builds the project twice in a scratch directory, with the desk's marks (citation,
comment, word and line marks; a comment at every word's end of the chapter) and
without any (the build's "marks": false), each as a full build and then as a build at
the edited-part level with the chapter counted as edited (its entry dropped from the
full build's record of its sources), and compares the two builds of each kind:

- every word box of every page (pdftotext -bbox): the same words, each corner
  within 0.01 pt;
- the .toc and .out files, byte for byte;
- the PDF outline (titles, levels and target pages, read with pypdf).

Exit 0 only when every build succeeded (no TeX error, the marks not dropped) and
everything is identical. The builds copy the LaTeX root as the desk does and write
only under --scratch (bundles, build directories); git runs without optional locks,
so not even the project's git index is rewritten. Before each build it waits while
the live desk builds (a latexmk or lualatex working under --desk-builds).

    python3 tests/thesis_check.py --config review-desk.local.json --project thesis \\
        --chapter chapters/introduction.tex --scratch /tmp/thesis-check
"""
import argparse
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from reviewdesk import anchor, bundle, citemarks, commentmarks, config, onlypart, texfork  # noqa: E402

TOLERANCE = 0.01   # pt
WORD = re.compile(r'<page width="[\d.]+" height="[\d.]+">|'
                  r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>')


def desk_busy(under):
    """Whether a latexmk or lualatex runs in a directory under `under` (the live desk's builds)."""
    out = subprocess.run(["pgrep", "-f", r"(latexmk|lualatex|luahbtex|pdflatex|xelatex|biber)"],
                         stdout=subprocess.PIPE).stdout.decode().split()
    for pid in out:
        try:
            cwd = os.readlink("/proc/{}/cwd".format(pid))
        except OSError:
            continue
        if cwd == under or cwd.startswith(under.rstrip("/") + "/"):
            return True
    return False


def wait_for_desk(under):
    waited = 0
    while desk_busy(under):
        if not waited:
            print("waiting while the desk builds ...", flush=True)
        time.sleep(5)
        waited += 5


def word_threads(root, name):
    """A comment at every word of `name` (its end mark at the word's end), and blob()."""
    with open(os.path.join(root, name), encoding="utf-8") as handle:
        text = handle.read()
    base = anchor.text_id(text)
    threads = []
    for m in commentmarks.WORD_START.finditer(text):
        threads.append({"id": "c-%d" % len(threads), "status": "open", "anchor": {
            "type": "source", "file": name, "line": text.count("\n", 0, m.start()) + 1, "base": base,
            "start": m.start(), "end": commentmarks.word_end(text, m.start())}})
    return threads, {base: text}.get


def pdf_words(pdf):
    """[[(word, x0, y0, x1, y1)] per page] from pdftotext -bbox."""
    out = subprocess.run(["pdftotext", "-bbox", pdf, "-"], stdout=subprocess.PIPE, check=True).stdout.decode()
    pages = []
    for m in WORD.finditer(out):
        if m.group(5) is None:
            pages.append([])
        else:
            pages[-1].append((m.group(5),) + tuple(float(m.group(i)) for i in range(1, 5)))
    return pages


def outline(pdf):
    """[(level, title, page)] of the PDF's outline."""
    sys.path.insert(0, citemarks.VENDOR)
    from pypdf import PdfReader
    reader = PdfReader(pdf)
    out = []

    def walk(items, level):
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
            else:
                out.append((level, item.title, reader.get_destination_page_number(item)))
    walk(reader.outline, 0)
    return out


def compare_words(a, b):
    """-> (number of differing words, the first few differences)."""
    pa, pb = pdf_words(a), pdf_words(b)
    diffs = []
    if len(pa) != len(pb):
        diffs.append("pages: {} and {}".format(len(pa), len(pb)))
    for page, (wa, wb) in enumerate(zip(pa, pb), 1):
        if len(wa) != len(wb):
            diffs.append("p. {}: {} and {} words".format(page, len(wa), len(wb)))
        for x, y in zip(wa, wb):
            if x[0] != y[0] or max(abs(u - v) for u, v in zip(x[1:], y[1:])) >= TOLERANCE:
                diffs.append("p. {}: {} and {}".format(page, x, y))
    return len(diffs), diffs[:5], sum(map(len, pa))


def build(project, out, level, comments):
    """One build into a new bundle under `out`. -> (manifest, bundle dir, build dir, error or None)."""
    try:
        directory, manifest = bundle.build_bundle(project, out, comments=comments, level=level)
    except Exception as error:   # the check reports any failure of the build
        return None, None, None, "{}: {}".format(type(error).__name__, error)
    work = project["build"]["work_dir"]
    built = os.path.join(work, bundle.PART_DIR, onlypart.OUTPUT_DIR) if manifest["build"]["part"] else os.path.join(work, "src")
    stem = os.path.splitext(os.path.basename(project["main"]))[0]
    error = bundle.first_tex_error(os.path.join(built, stem + ".log"))
    if manifest["build"].get("marks_dropped"):
        error = "the marks were dropped: " + manifest["build"]["marks_dropped"]
    return manifest, directory, built, error


def counts(directory):
    """The marks placed in a bundle."""
    def load(name):
        with open(os.path.join(directory, name), encoding="utf-8") as handle:
            return json.load(handle)
    cites, pins, lines = load("citemarks.json"), load("commentmarks.json"), load("linemarks.json")
    with gzip.open(os.path.join(directory, "wordmarks.json.gz"), "rt", encoding="utf-8") as handle:
        words = json.load(handle)
    return ("citations {}, comments {} of {}, words {} of {}, lines {} of {}".format(
        len(cites["marks"]), len(pins["marks"]), len(pins["marks"]) + len(pins["skipped"]),
        sum(1 for m in words["marks"] if m[0] % 2 == 0), len(words["words"]), lines["placed"], lines["made"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", required=True, help="a desk config with the project")
    parser.add_argument("--project", required=True)
    parser.add_argument("--chapter", required=True, help="a file of a top-level part, counted as edited for the part level: a comment at every word's end of it")
    parser.add_argument("--scratch", required=True, help="the directory the check writes to (emptied first)")
    parser.add_argument("--desk-builds", default=os.path.expanduser("~/review-desk/var/build"),
                        help="the live desk's build directory: wait while a TeX run works there")
    args = parser.parse_args()
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"   # git status: no index refresh written into the project
    os.nice(10)
    scratch = os.path.abspath(args.scratch)
    shutil.rmtree(scratch, ignore_errors=True)
    os.makedirs(scratch)
    cfg = config.Config(args.config, data_dir=os.path.join(scratch, "data"))
    base = cfg.project(args.project)
    for key in ("plan_dir", "hitl", "pdf", "synctex", "agent"):   # the check builds; it reads no plan or queue
        base.pop(key, None)
    comments = word_threads(base["latex_root"], args.chapter)

    results, ok = {}, True
    for variant in ("marked", "unmarked"):
        project = dict(base, build=dict(base["build"], work_dir=os.path.join(scratch, variant, "build"),
                                        marks=variant == "marked"))
        for kind, level in (("full", "normal"), ("part", "part")):
            wait_for_desk(args.desk_builds)
            if level == "part":   # the chapter counted as edited since the full build
                record = os.path.join(project["build"]["work_dir"], bundle.FULL_SOURCES)
                with open(record, encoding="utf-8") as handle:
                    shas = json.load(handle)
                shas.pop(args.chapter, None)
                with open(record, "w", encoding="utf-8") as handle:
                    json.dump(shas, handle)
            print("building {} {} ...".format(kind, variant), flush=True)
            manifest, directory, built, error = build(project, os.path.join(scratch, variant, "out"), level,
                                                      comments if variant == "marked" else None)
            keep = os.path.join(scratch, "result", kind, variant)
            os.makedirs(keep)
            if manifest:
                stem = os.path.splitext(os.path.basename(project["main"]))[0]
                shutil.copyfile(os.path.join(directory, "document.pdf"), os.path.join(keep, "document.pdf"))
                for ext in (".toc", ".out"):
                    if os.path.isfile(os.path.join(built, stem + ext)):
                        shutil.copyfile(os.path.join(built, stem + ext), os.path.join(keep, stem + ext))
                if manifest["build"]["level"] != level:
                    error = error or "the part build ran as a full build: {}".format(manifest["build"]["full_build"])
            results[(kind, variant)] = {"manifest": manifest, "dir": directory, "keep": keep, "error": error}
            if error:
                ok = False
        texfork.stop(os.path.join(project["build"]["work_dir"], "src"))
        texfork.stop(os.path.join(project["build"]["work_dir"], bundle.PART_DIR))

    for kind in ("full", "part"):
        m, u = results[(kind, "marked")], results[(kind, "unmarked")]
        print("{} build:".format(kind))
        for variant, r in (("marked", m), ("unmarked", u)):
            if r["manifest"]:
                print("  {:9} {} s, PDF {} bytes{}".format(variant, r["manifest"]["build"]["seconds"],
                                                         r["manifest"]["pdf"]["bytes"],
                                                         "; marks: " + counts(r["dir"]) if variant == "marked" else ""))
            if r["error"]:
                print("  {:9} FAILED: {}".format(variant, r["error"]))
        if not (m["manifest"] and u["manifest"]):
            continue
        a, b = os.path.join(m["keep"], "document.pdf"), os.path.join(u["keep"], "document.pdf")
        differing, first, total = compare_words(a, b)
        print("  word boxes: {} words, {} differ".format(total, differing))
        for line in first:
            print("    " + line)
        same_files = []
        for name in sorted(set(os.listdir(m["keep"])) | set(os.listdir(u["keep"])) - {"document.pdf"}):
            if name == "document.pdf":
                continue
            pa, pb = os.path.join(m["keep"], name), os.path.join(u["keep"], name)
            same = os.path.isfile(pa) and os.path.isfile(pb) and open(pa, "rb").read() == open(pb, "rb").read()
            same_files.append(same)
            print("  {}: {}".format(name, "identical" if same else "DIFFER"))
        oa, ob = outline(a), outline(b)
        print("  outline: {} entries, {}".format(len(oa), "identical" if oa == ob else "DIFFER"))
        ok = ok and differing == 0 and all(same_files) and len(same_files) == 2 and oa == ob
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
