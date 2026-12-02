"""Exact citation positions from the build (no guessing from the PDF's text).

Before TeX runs, `instrument` rewrites the build directory's copy of the .tex
sources (never the project, never the bundle's sources): right after each
`\\cite...{keys}` it puts `\\rdcm{N}`, a zero-width mark. Each time a mark is
typeset it gets a new occurrence number K and leaves two traces:

- a zero-size, borderless PDF link annotation named `rdcm-K` at the point where
  the citation's label ends, on its baseline. The engine writes its /Rect in page
  coordinates after every transformation (rotated tables, \\resizebox,
  adjustbox), which \\pdfsavepos does not;
- a line `N K page size` in `<job>.rdcite`, written at shipout: the physical
  page and the font size.

The rewrite stays on the same line, so SyncTeX lines are the source's. The PDF
is compressed as usual; the annotations are read with pypdf (vendored in
reviewdesk/vendor). `read` joins the two into

    {"version": 1, "marks": [{"file", "line", "nth", "page", "x", "y", "size"}]}

`file` relative to the LaTeX root, `line` 1-based, `nth` the 0-based index of
the \\cite among grounding.CITE's matches on the line (as grounding.py counts
it), `page` 1-based physical, `x`, `y` in PDF points from the page's bottom
left; `size` the font size in pt. A \\cite typeset several times (a caption
also in the list of figures) has a mark for each.

Marked: only the commands of LABELLED (LaTeX, natbib, biblatex) with literal
keys. Not marked: a project macro whose name merely contains "cite", a \\cite
in a macro definition (`#1` keys), in a comment or a verbatim-like environment,
\\nocite (nothing typeset), biblatex's multicite \\...cites.
"""
import functools
import json
import os
import re
import sys

from .grounding import CITE

# pypdf and what it needs, vendored (reviewdesk/vendor/VENDORED.md)
VENDOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
if VENDOR not in sys.path:
    sys.path.insert(0, VENDOR)

MACRO_FILE = "rdcites.tex"
VERBATIM = re.compile(r"\\(begin|end)\s*\{(verbatim|Verbatim|lstlisting|minted|comment|alltt)\*?\}")
DOCUMENTCLASS = re.compile(r"\\documentclass\b")

MACROS = r"""% review desk: exact citation positions (reviewdesk/citemarks.py); build copy only
\csname newwrite\endcsname\rdcite@out
\csname newcount\endcsname\rdcite@n
\ifdefined\pdfannot
  \def\rdcite@annot{\pdfannot width 0pt height 0pt depth 0pt}
\else\ifdefined\pdfextension
  \def\rdcite@annot{\pdfextension annot width 0pt height 0pt depth 0pt}
\else
  \def\rdcite@annot#1{\special{pdf:ann width 0pt height 0pt depth 0pt <<#1>>}}
\fi\fi
\AtBeginDocument{\immediate\openout\rdcite@out=\jobname.rdcite\relax
  \ifdefined\pdfstringdefDisableCommands\pdfstringdefDisableCommands{\let\rdcm\@gobble}\fi}
\protected\def\rdcm#1{\ifvmode\else\global\advance\rdcite@n\@ne
  \begingroup\edef\x{\endgroup
    \noexpand\rdcite@annot{/Subtype/Link/Border[0 0 0]/NM(rdcm-\the\rdcite@n)}%
    \write\rdcite@out{#1 \the\rdcite@n\space\noexpand\the\noexpand\ReadonlyShipoutCounter\space\f@size}}\x\fi}
"""


def _code_end(line):
    """The index where the line's comment starts (an unescaped %), or len(line)."""
    i = 0
    while i < len(line):
        c = line[i]
        if c == "\\":
            i += 2
            continue
        if c == "%":
            return i
        i += 1
    return len(line)


COMMAND = re.compile(r"\\([A-Za-z]*cite[A-Za-z]*)")
# the citation commands that typeset a label (LaTeX, natbib, biblatex); a project's own
# macros whose names contain "cite" (\citeddot) are not citations and are left alone
LABELLED = frozenset(
    ["cite", "Cite", "citenum", "citep", "Citep", "citet", "Citet", "citealp", "Citealp", "citealt", "Citealt",
     "citeauthor", "Citeauthor", "citeyear", "citeyearpar", "citetitle", "parencite", "Parencite", "textcite",
     "Textcite", "autocite", "Autocite", "footcite", "footcitetext", "supercite", "smartcite", "Smartcite",
     "fullcite", "footfullcite"])


def _markable(match):
    """A citation command of LABELLED, its keys literal (a `#` is a macro body's parameter)."""
    return COMMAND.match(match.group(0)).group(1) in LABELLED and "#" not in match.group(1)


def mark_text(text, name, ids):
    """`text` with \\rdcm{N} after each markable \\cite; appends (name, line, nth) to `ids`."""
    out, in_verbatim = [], False
    for number, line in enumerate(text.split("\n"), 1):
        code_end = _code_end(line)
        inserts, scanned = [], 0
        for nth, m in enumerate(CITE.finditer(line)):
            for v in VERBATIM.finditer(line[:min(m.start(), code_end)], scanned):
                in_verbatim = v.group(1) == "begin"
            scanned = max(scanned, min(m.start(), code_end))
            if in_verbatim or m.start() >= code_end or not _markable(m):
                continue
            ids.append((name, number, nth))
            inserts.append((m.end(), "\\rdcm{%d}" % (len(ids) - 1)))
        for v in VERBATIM.finditer(line[:code_end], scanned):
            in_verbatim = v.group(1) == "begin"
        for at, mark in reversed(inserts):
            line = line[:at] + mark + line[at:]
        out.append(line)
    return "\n".join(out)


def instrument(src_dir, main, names):
    """Mark the citations of the .tex files `names` (relative to `src_dir`, the
    build copy) and load the macros on the \\documentclass line of `main`.
    -> {"ids": [(file, line, nth)], "originals": {name: bytes}} (originals: the
    unmarked text of every file changed, for the bundle's sources)."""
    ids, originals = [], {}
    for name in names:
        if not name.endswith(".tex"):
            continue
        path = os.path.join(src_dir, name)
        try:
            with open(path, "rb") as handle:
                data = handle.read()
            text = data.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        marked = mark_text(text, name, ids)
        if name == main:
            m = DOCUMENTCLASS.search(marked)
            if not m:
                continue
            marked = marked[:m.start()] + "\\makeatletter\\input{%s}\\makeatother" % MACRO_FILE + marked[m.start():]
        if marked != text:
            originals[name] = data
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(marked)
    if main in originals:
        with open(os.path.join(src_dir, MACRO_FILE), "w", encoding="utf-8") as handle:
            handle.write(MACROS)
    else:   # no \documentclass in main: the marks would be undefined; put every file back
        for name, data in originals.items():
            with open(os.path.join(src_dir, name), "wb") as handle:
                handle.write(data)
        ids, originals = [], {}
    return {"ids": ids, "originals": originals}


NAMED = re.compile(r"(rd[a-z]+)-(\d+)\Z")


@functools.lru_cache(maxsize=2)
def _named(pdf, _stamp):
    """{(prefix, K): /Rect} of the PDF's annotations named `<prefix>-K` (/NM), read
    with pypdf. `_stamp`: the file's (mtime, size), so a PDF is parsed once for its
    three kinds of marks."""
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    out = {}
    try:
        for page in PdfReader(pdf).pages:
            for ref in (page["/Annots"] if "/Annots" in page else []):
                annot = ref.get_object()
                m = NAMED.match(str(annot.get("/NM", "")))
                if m and "/Rect" in annot:
                    out[(m.group(1), int(m.group(2)))] = tuple(float(v) for v in annot["/Rect"])
    except PyPdfError as error:   # not a PDF pypdf can read: no mark has a place
        print("publish: warning: {} is not a PDF pypdf can read ({}); no mark has a place".format(pdf, error),
              file=sys.stderr, flush=True)
        return {}
    return out


def annotations(pdf, prefix="rdcm", box=False):
    """The `<prefix>-K` annotations of the PDF: {K: (x, y)} from their /Rect (`box`:
    the whole /Rect, (x0, y0, x1, y1) with x0 <= x1 and y0 <= y1)."""
    if not pdf or not os.path.isfile(pdf):
        return {}
    stat = os.stat(pdf)
    out = {}
    for (kind, k), (x0, y0, x1, y1) in _named(os.path.abspath(pdf), (stat.st_mtime_ns, stat.st_size)).items():
        if kind == prefix:
            out[k] = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)) if box else (x0, y0)
    return out


def read(path, ids, pdf):
    """Join `<job>.rdcite` (None or missing: no marks) with the PDF's `rdcm-K`
    annotations for the citations `ids`. -> the marks, plus "unplaced": rows
    without an annotation (should be 0)."""
    marks, unplaced = [], 0
    rects = annotations(pdf)
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8", errors="replace") as handle:
            for row in handle:
                parts = row.split()
                if len(parts) != 4:
                    continue
                try:
                    n, k, page = (int(p) for p in parts[:3])
                    size = float(parts[3])
                except ValueError:
                    continue
                if not 0 <= n < len(ids):
                    continue
                if k not in rects:
                    unplaced += 1
                    continue
                name, line, nth = ids[n]
                x, y = rects[k]
                marks.append({"file": name, "line": line, "nth": nth, "page": page, "x": x, "y": y, "size": size})
    return {"version": 1, "marks": marks, "unplaced": unplaced}


def empty():
    return {"version": 1, "marks": []}


def load(path):
    """A bundle's citemarks.json (missing or broken: no marks)."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) and isinstance(data.get("marks"), list) else empty()
    except (OSError, ValueError):
        return empty()



WORD = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">|xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)<')


def verify(pdf, data, tolerance=0.6):
    """Check every mark against the PDF's own word boxes (pdftotext -bbox): a mark
    must sit, within half a character, where a closing bracket (`]` or `)`) of a
    word on its page ends: on the word's line, at that character's share of the
    word's width (a word may run on past its label: "[9]),", "[63][Prop."), or
    for a rotated word of its height, either direction (box shapes do not tell
    it). At a word's end without a bracket: "unusual" (a label without brackets). -> {"checked", "off": [mark +
    {"near"}], "unusual": [mark + {"word"}]}, or None without pdftotext."""
    import shutil
    import subprocess
    if not shutil.which("pdftotext") or not data.get("marks"):
        return None
    proc = subprocess.run(["pdftotext", "-bbox", pdf, "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if proc.returncode != 0:
        return None
    pages, height = [], 0.0
    for m in WORD.finditer(proc.stdout.decode("utf-8", errors="replace")):
        if m.group(1):
            height = float(m.group(2))
            pages.append([])
        elif pages:
            x0, y0, x1, y1 = (float(m.group(i)) for i in range(3, 7))
            pages[-1].append((x0, height - y1, x1, height - y0, m.group(7)))   # from the page's bottom left
    out = {"checked": 0, "off": [], "unusual": []}
    for mark in data["marks"]:
        out["checked"] += 1
        x, y = mark["x"], mark["y"]

        # -> (distance from the mark to the nearest label end in the word, that end is a
        # closing bracket). A word may run on past its label ("[9]),", "[81]–but",
        # "[63][Proposition"): every `]` or `)` of the word is a candidate end, placed at its
        # share of the word's width (or height: a rotated word reads upward or downward).
        def gap(w):
            x0, y0, x1, y1, text = w
            n = max(len(text), 1)
            ends = [(i + 1, True) for i, ch in enumerate(text) if ch in "])"] + [(n, False)]
            best = (float("inf"), False)
            if y0 - 1 <= y <= y1 + 1:                          # on the word's line
                for k, bracket in ends:
                    best = min(best, (abs(x0 + (x1 - x0) * k / n - x), not bracket))
            if x0 - 1 <= x <= x1 + 1 and y1 - y0 > 0:          # a rotated word
                for k, bracket in ends:
                    d = min(abs(y0 + (y1 - y0) * k / n - y), abs(y1 - (y1 - y0) * k / n - y))
                    best = min(best, (d, not bracket))
            return best[0], not best[1]

        def allowed(w):   # half a character of the word, at least `tolerance`
            return max(tolerance, 0.5 * max(w[2] - w[0], w[3] - w[1]) / max(len(w[4]), 1))
        words = pages[mark["page"] - 1] if 0 < mark["page"] <= len(pages) else []
        # among the words the mark is at the end of, one ending a bracket wins (the label
        # "[3]" ends where the next word starts)
        within = [w for w in words if gap(w)[0] <= allowed(w)]
        hit = min(within, key=lambda w: (not gap(w)[1], gap(w)[0]), default=None)
        if not hit:
            near = min(words, key=lambda w: abs(w[2] - x) + abs(w[1] - y), default=None)
            out["off"].append(dict(mark, near=near[4] if near else None))
        elif not gap(hit)[1]:
            out["unusual"].append(dict(mark, word=hit[4]))
    return out
