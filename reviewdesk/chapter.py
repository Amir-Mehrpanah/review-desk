"""Chapter builds: compile only the part of the document that holds one file.

A unit is a top-level `\\input{X}` or `\\include{X}` line of the main file's body
(after `\\begin{document}`, not commented out): a chapter, the front matter
pieces, the appended papers. `unit_of` finds the unit whose input tree holds a
file. A chapter build (bundle.run_build with `chapter`) runs in its own build
directory, seeded with the full build's outputs (.aux, .bbl, .toc, ...) so
references, citations and the contents resolve from the last full build; it
comments out every other unit in its copy of the main file (`restrict`, same
line count, so SyncTeX lines stay the source's) and runs the engine again while a
pass writes a label with a value other than the one it read (at most bundle.CHAPTER_PASSES), with no latexmk
and no bibliography run (unless a .bib changed, see below). The project and the full build's
directory are never written.
`missing` lists what the chapter needs that the full build did not resolve: cited
keys without an entry in its .bbl and referenced labels without a \\newlabel in its
.aux. Then the passes would print keys and ??, and a bibliography run on the
chapter alone would number the citations differently from the whole document, so
the build falls back to a full one. When only a .bib file changed since the full
build (`bib_changed`), the build reruns the bibliography tool the full build used
(`bib_tool`: biber or bibtex) in its own directory, on the full build's .bcf or .aux
with the current .bib files, before the first pass: the citations are the same, so the
fresh .bbl is the one a full build would write.
"""
import os
import re

INPUT = re.compile(r"\\(input|include|subfile)\s*\{([^{}]+)\}")
BEGIN = re.compile(r"\\begin\s*\{document\}")
CITE = re.compile(r"\\[A-Za-z]*cite[A-Za-z]*\*?(?:\s*\[[^\]]*\]){0,2}\s*\{([^}]*)\}")
REF = re.compile(r"\\(?:[cC]ref|ref|eqref|autoref|pageref|nameref|vref)\*?\s*\{([^}]*)\}")
ENTRY = re.compile(r"\\entry\{([^}]+)\}|\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}")
NEWLABEL = re.compile(r"\\newlabel\{([^}]+)\}")
UNDEFINED = re.compile(r"(?:Citation|Reference) [`']([^']+)' on page \S+ undefined")


def _code(line):
    """The line without its comment (an unescaped %)."""
    i = 0
    while i < len(line):
        if line[i] == "\\":
            i += 2
            continue
        if line[i] == "%":
            return line[:i]
        i += 1
    return line


def _tex(name):
    name = name.strip()
    return name if name.endswith(".tex") else name + ".tex"


def units(text):
    """The main file's body units: [(0-based line, target .tex relative to the LaTeX root)]."""
    lines = text.split("\n")
    m = BEGIN.search(text)
    start = text.count("\n", 0, m.start()) + 1 if m else len(lines)
    out = []
    for i in range(start, len(lines)):
        code = _code(lines[i]).strip()
        hits = list(INPUT.finditer(code))
        if hits and code.startswith("\\"):      # a line that only pulls in a part
            out.append((i, _tex(hits[0].group(2))))
    return out


def _tree(root, name, seen):
    """`name` and every file it inputs, recursively (relative to the LaTeX root)."""
    if name in seen:
        return seen
    seen.add(name)
    try:
        with open(os.path.join(root, name), encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return seen
    for line in text.split("\n"):
        for m in INPUT.finditer(_code(line)):
            _tree(root, os.path.normpath(_tex(m.group(2))).replace(os.sep, "/"), seen)
    return seen


def unit_of(root, main, name):
    """The unit (target path) whose input tree holds `name`, or None."""
    with open(os.path.join(root, main), encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    name = os.path.normpath(name).replace(os.sep, "/")
    for _, target in units(text):
        if name in _tree(root, os.path.normpath(target).replace(os.sep, "/"), set()):
            return target
    return None


def restrict(src_dir, main, unit):
    """Comment out every body unit but `unit` in the build copy of `main`.
    -> the original bytes of main (for the bundle's sources)."""
    path = os.path.join(src_dir, main)
    with open(path, "rb") as handle:
        data = handle.read()
    lines = data.decode("utf-8").split("\n")
    kept = False
    for i, target in units("\n".join(lines)):
        if target == unit:
            kept = True
        else:
            lines[i] = "%% chapter build: " + lines[i]
    if not kept:
        raise ValueError("{} is not a top-level part of {}".format(unit, main))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return data


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def missing(src_dir, main, unit, outputs=None):
    """What the unit (its sources read from `src_dir`) cites or references that the
    full build's outputs (in `outputs`, default `src_dir`) do not resolve: {"cites": [key], "labels": [label]} (sorted; empty lists when all
    resolve). A missing .bbl or .aux counts every key or label as missing; what the
    full build's .log reports undefined is not counted (it is undefined there too)."""
    cites, labels = set(), set()
    for name in _tree(src_dir, os.path.normpath(unit).replace(os.sep, "/"), set()):
        text = _read(os.path.join(src_dir, name)) or ""
        for line in text.split("\n"):
            code = _code(line)
            for m in CITE.finditer(code):
                cites.update(k.strip() for k in m.group(1).split(",") if k.strip() and "#" not in k)
            for m in REF.finditer(code):
                labels.update(k.strip() for k in m.group(1).split(",") if k.strip() and "#" not in k)
    stem = os.path.join(outputs or src_dir, os.path.splitext(main)[0])
    bbl, aux = _read(stem + ".bbl"), _read(stem + ".aux")
    have = {a or b for a, b in ENTRY.findall(bbl or "")}
    known = set(NEWLABEL.findall(aux or ""))
    # what the full build itself left undefined (its log) is no reason to build it again
    known |= set(UNDEFINED.findall(_read(stem + ".log") or ""))
    have |= known
    cites.discard("*")
    return {"cites": sorted(cites - have), "labels": sorted(labels - known)}


def bib_changed(full_dir, source_dir):
    """The .bib files of `source_dir` whose text differs from the full build's copy in
    `full_dir` (relative paths, sorted): a changed entry needs a bibliography run."""
    out = []
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            if not name.endswith(".bib"):
                continue
            rel = os.path.relpath(os.path.join(root, name), source_dir)
            try:
                with open(os.path.join(root, name), "rb") as a:
                    new = a.read()
            except OSError:
                continue
            try:
                with open(os.path.join(full_dir, rel), "rb") as b:
                    old = b.read()
            except OSError:
                old = None
            if new != old:
                out.append(rel.replace(os.sep, "/"))
    return sorted(out)


def bib_tool(full_dir, main):
    """The bibliography tool of the full build in `full_dir`: "biber" or "bibtex" as
    its .run.xml names it (biblatex), else "bibtex" when its .aux has a \\bibdata,
    else None (no bibliography database)."""
    stem = os.path.join(full_dir, os.path.splitext(main)[0])
    m = re.search(r"<binary>\s*(biber|bibtex8?|bibtexu)\s*</binary>", _read(stem + ".run.xml") or "")
    if m:
        return m.group(1)
    return "bibtex" if "\\bibdata{" in (_read(stem + ".aux") or "") else None
