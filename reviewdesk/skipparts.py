"""Skip-parts builds: compile the document without some of its top-level parts.

A unit is a top-level `\\input{X}` or `\\include{X}` line of the main file's body
(after `\\begin{document}`, not commented out): a chapter, the front matter
pieces, a part appended after the bibliography. A project lists in its build
config the units to skip at the fastest compile level ("skip": the files X,
relative to the LaTeX root; `configured` checks each is a unit). A skip-parts build
(bundle.run_build, level "skip") runs in its own build directory, seeded with the
full build's outputs (.aux, .bbl, .toc, ...) so references into the skipped parts,
citations and the contents resolve from the last full build; it comments out the
skipped units in its copy of the main file (`restrict`, same line count, so SyncTeX
lines stay the source's) and runs the engine again while a pass writes a label with
a value other than the one it read (at most bundle.PARTIAL_PASSES), with no latexmk
and no bibliography run (unless a .bib changed, see below). The project and the
full build's directory are never written.
`missing` lists what the kept units need that the full build did not resolve: cited
keys without an entry in its .bbl and referenced labels without a \\newlabel in its
.aux. Then the passes would print keys and ??, and a bibliography run on part of
the document could number the citations differently from the whole document, so
the build falls back to a full one; so it does when its last pass reports a citation or
reference undefined that the full build's log did not (`undefined`: a key the full
build resolved only in another bibliography section, say). When only a .bib file changed since the full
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
MARK = "%% skipped (compile level): "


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


def _norm(name):
    """A unit name as units() gives it: relative, normalized, with .tex."""
    name = name.strip()
    return os.path.normpath(name if name.endswith(".tex") else name + ".tex").replace(os.sep, "/")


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
            out.append((i, _norm(hits[0].group(2))))
    return out


def _main_units(root, main):
    with open(os.path.join(root, main), encoding="utf-8", errors="replace") as handle:
        return [target for _, target in units(handle.read())]


def configured(root, main, names):
    """The build config's "skip" list `names` as units of `main` (sorted, normalized);
    [] for none. ValueError for an entry that is not a top-level \\input or \\include
    of the main file's body."""
    if not names:
        return []
    have = set(_main_units(root, main))
    out = set()
    for name in names:
        unit = _norm(str(name))
        if unit not in have:
            raise ValueError("build.skip: {} is not a top-level \\input or \\include of {}".format(name, main))
        out.add(unit)
    return sorted(out)


def kept(root, main, skip):
    """The units of `main` that are not in `skip`."""
    return [u for u in _main_units(root, main) if u not in set(skip)]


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
            _tree(root, _norm(m.group(2)), seen)
    return seen


def restrict(src_dir, main, skip):
    """Comment out the body units in `skip` in the build copy of `main` (same line count).
    -> the original bytes of main (for the bundle's sources)."""
    path = os.path.join(src_dir, main)
    with open(path, "rb") as handle:
        data = handle.read()
    lines = data.decode("utf-8").split("\n")
    found = set()
    for i, target in units("\n".join(lines)):
        if target in skip:
            found.add(target)
            lines[i] = MARK + lines[i]
    if found != set(skip):
        raise ValueError("{}: not a top-level part of {}".format(", ".join(sorted(set(skip) - found)), main))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return data


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def missing(src_dir, main, keep, outputs=None):
    """What the units `keep` (their sources read from `src_dir`) cite or reference that the
    full build's outputs (in `outputs`, default `src_dir`) do not resolve: {"cites": [key], "labels": [label]} (sorted; empty lists when all
    resolve). A missing .bbl or .aux counts every key or label as missing; what the
    full build's .log reports undefined is not counted (it is undefined there too)."""
    cites, labels, names = set(), set(), set()
    for unit in keep:
        _tree(src_dir, _norm(unit), names)
    for name in names:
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


def undefined(log_path):
    """The citation keys and labels a TeX log reports undefined (a set; empty without the log)."""
    return set(UNDEFINED.findall(_read(log_path) or ""))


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
