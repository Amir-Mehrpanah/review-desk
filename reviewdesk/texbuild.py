"""A small stand-in for latexmk, for hosts whose TeX has no latexmk.

    python3 -m reviewdesk.texbuild [--engine lualatex] main.tex

runs the engine with SyncTeX on, then biber or bibtex, makeglossaries and
makeindex when the run asked for them, and the engine again until the
.aux file stops changing (at most five runs). It runs in the current
directory, which publish sets to its own copy of the project. A latexmkrc in
the project is not read; the steps above cover what the example paper
and a long book (biblatex with biber, glossaries, an index) need.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys

MAX_RUNS = 5


def _digest(paths):
    h = hashlib.sha256()
    for path in paths:
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                h.update(handle.read())
        h.update(b"\0")
    return h.hexdigest()


def _run(command):
    print("texbuild: " + " ".join(command), flush=True)
    return subprocess.run(command).returncode


def build(main, engine="lualatex"):
    stem = os.path.splitext(main)[0]
    tex = [engine, "-synctex=1", "-interaction=nonstopmode", "-file-line-error", main]
    watched = [stem + ext for ext in (".aux", ".toc", ".lof", ".lot", ".bbl", ".gls", ".acr", ".sls", ".ind")]
    status = _run(tex)
    runs = 1
    if os.path.isfile(stem + ".bcf") and shutil.which("biber"):
        _run(["biber", stem])
    elif os.path.isfile(stem + ".aux") and shutil.which("bibtex"):
        with open(stem + ".aux", encoding="utf-8", errors="replace") as handle:
            if "\\bibdata" in handle.read():
                _run(["bibtex", stem])
    if any(os.path.isfile(stem + ext) for ext in (".glo", ".acn", ".slo")) and shutil.which("makeglossaries"):
        _run(["makeglossaries", stem])
    if os.path.isfile(stem + ".idx") and shutil.which("makeindex"):
        _run(["makeindex", stem + ".idx"])
    before = None
    while runs < MAX_RUNS:
        now = _digest(watched)
        if now == before:
            break
        before = now
        status = _run(tex)
        runs += 1
    return status


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", default="lualatex", help="pdflatex, xelatex or lualatex (default: lualatex)")
    parser.add_argument("main")
    args = parser.parse_args(argv)
    return 0 if build(args.main, args.engine) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
