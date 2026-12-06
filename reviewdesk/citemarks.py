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
is compressed as usual; the annotations are read from its object streams, or
with pypdf (vendored in reviewdesk/vendor) when that is not exact for the file.
`read` joins the two into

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
import shutil
import subprocess
import sys
import threading
import zlib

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


# a line's code: characters other than % and backslash, and a backslash with the
# character after it (an escaped %), up to the first unescaped %
CODE = re.compile(r"(?:[^\\%]+|\\[\s\S]?)*")


def _code_end(line):
    """The index where the line's comment starts (an unescaped %), or len(line)."""
    return CODE.match(line).end()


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


# Mark numbers. Every kind of mark (citemarks.py, commentmarks.py, linemarks.py) numbers the
# marks of a file within that file, after the file's own number: N = KEY_STRIDE * file number +
# ordinal in the file. A file's marked copy then depends on its own text only (and on the set
# of file names): an edit renumbers the marks of the file edited and of no other.
KEY_STRIDE = 10 ** 9


def file_numbers(names, more=()):
    """{name: file number}: the place of each of `names` in their sorted order, then of each
    name of `more` not in `names`, after them in sorted order."""
    first = sorted(set(names))
    return {n: i for i, n in enumerate(first + sorted(set(more) - set(first)))}


def mark_key(number, ordinal):
    """The mark number of the `ordinal`-th mark (0-based) of a kind in file number `number`."""
    if not 0 <= ordinal < KEY_STRIDE:
        raise ValueError("mark ordinal {} out of range".format(ordinal))
    return number * KEY_STRIDE + ordinal


def mark_text(text, name, ids, number=0):
    """`text` with \\rdcm{N} after each markable \\cite, N = mark_key(number, k) for its k-th
    one; puts N: (name, line, nth) in `ids`."""
    out, in_verbatim, k = [], False, 0
    for lineno, line in enumerate(text.split("\n"), 1):
        code_end = _code_end(line)
        inserts, scanned = [], 0
        for nth, m in enumerate(CITE.finditer(line)):
            for v in VERBATIM.finditer(line[:min(m.start(), code_end)], scanned):
                in_verbatim = v.group(1) == "begin"
            scanned = max(scanned, min(m.start(), code_end))
            if in_verbatim or m.start() >= code_end or not _markable(m):
                continue
            key = mark_key(number, k)
            k += 1
            ids[key] = (name, lineno, nth)
            inserts.append((m.end(), "\\rdcm{%d}" % key))
        for v in VERBATIM.finditer(line[:code_end], scanned):
            in_verbatim = v.group(1) == "begin"
        for at, mark in reversed(inserts):
            line = line[:at] + mark + line[at:]
        out.append(line)
    return "\n".join(out)


def instrument(src_dir, main, names):
    """Mark the citations of the .tex files `names` (relative to `src_dir`, the
    build copy) and load the macros on the \\documentclass line of `main`.
    -> {"ids": {N: (file, line, nth)}, "originals": {name: bytes}} (N: each mark's number,
    mark_key; originals: the unmarked text of every file changed, for the bundle's sources)."""
    ids, originals = {}, {}
    numbers = file_numbers(names)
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
        marked = mark_text(text, name, ids, numbers[name])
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
        ids, originals = {}, {}
    return {"ids": ids, "originals": originals}


NAMED = re.compile(r"(rd[a-z]+)-(\d+)\Z")


def _stat_key(pdf):
    """(absolute path, (mtime, size)) of a file: what the caches below are keyed on, so
    a PDF is read once for its kinds of marks and its checks; None when it is missing."""
    try:
        stat = os.stat(pdf)
    except (OSError, TypeError):
        return None
    return os.path.abspath(pdf), (stat.st_mtime_ns, stat.st_size)


@functools.lru_cache(maxsize=2)
def _reader(pdf, _stamp):
    from pypdf import PdfReader
    return PdfReader(pdf)


def reader(pdf):
    """A pypdf reader of the PDF, shared while the file is unchanged."""
    key = _stat_key(pdf)
    if key is None:
        raise FileNotFoundError(pdf)
    return _reader(*key)


@functools.lru_cache(maxsize=2)
def _walked(pdf, _stamp):
    """{(prefix, K): /Rect} of the annotations named `<prefix>-K` (/NM) on the PDF's
    pages, read with pypdf (any PDF pypdf reads; slow on a large one)."""
    from pypdf.errors import PyPdfError
    out = {}
    try:
        for page in _reader(pdf, _stamp).pages:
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


OBJSTM = re.compile(rb"/Type\s*/ObjStm\b")
OBJ_HEAD = re.compile(rb"\d+\s+\d+\s*\Z")
STM_N = re.compile(rb"/N\s+(\d+)\b")
STM_FIRST = re.compile(rb"/First\s+(\d+)\b")
STM_FLATE = re.compile(rb"/Filter\s*/FlateDecode\b")
STM_DATA = re.compile(rb"stream\r?\n")
MARK_NM = re.compile(rb"/NM\s*\((rd[a-z]+)-(\d+)\)")
MARK_RECT = re.compile(rb"/Rect\s*\[([^\]]*)\]")


def _inflate(data, start):
    """The FlateDecode stream that starts at `start` in `data`, inflated up to its end."""
    view, inflate, out, at = memoryview(data), zlib.decompressobj(), [], start
    while not inflate.eof and at < len(data):
        out.append(inflate.decompress(view[at:at + (1 << 16)]))
        at += 1 << 16
    return b"".join(out) if inflate.eof else None


@functools.lru_cache(maxsize=2)
def _scanned(pdf, _stamp):
    """{(prefix, K): /Rect} of the objects named `<prefix>-K` (/NM) inside the PDF's
    object streams (what TeX engines write the annotations into): each stream
    inflated once and cut by its own offset table. None when that is not exact for
    this file: more than one revision (an object could be stale), no object stream,
    or one this does not read (a filter other than plain FlateDecode, a nested dict).
    A name found twice, or without one plain /Rect, is left out."""
    try:
        with open(pdf, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    if data.count(b"startxref") != 1:
        return None
    out, twice, streams = {}, set(), 0
    for m in OBJSTM.finditer(data):
        head = data.rfind(b"obj", max(0, m.start() - 4096), m.start())
        body = STM_DATA.search(data, m.end(), m.end() + 4096)
        if head < 0 or not body or not OBJ_HEAD.search(data, max(0, head - 40), head):
            return None
        meta = data[head + 3:body.start()].strip()
        if not (meta.startswith(b"<<") and meta.endswith(b">>") and meta.count(b"<<") == 1 and meta.count(b">>") == 1):
            return None
        n, first = STM_N.search(meta), STM_FIRST.search(meta)
        if not (n and first and STM_FLATE.search(meta)) or b"/DecodeParms" in meta or b"[" in meta:
            return None
        plain = _inflate(data, body.end())
        if plain is None:
            return None
        first = int(first.group(1))
        table = plain[:first].split()
        if len(table) != 2 * int(n.group(1)):
            return None
        offsets = [first + int(v) for v in table[1::2]] + [len(plain)]
        streams += 1
        for at, end in zip(offsets, offsets[1:]):
            obj = plain[at:end]
            if b"/NM" not in obj:
                continue
            names, rects = MARK_NM.findall(obj), MARK_RECT.findall(obj)
            if len(names) != 1 or len(rects) != 1:
                continue
            values = rects[0].split()
            try:
                rect = tuple(float(v) for v in values)
            except ValueError:
                continue
            key = (names[0][0].decode(), int(names[0][1]))
            if len(rect) != 4 or key in twice:
                continue
            if key in out:
                twice.add(key)
                del out[key]
                continue
            out[key] = rect
    return out if streams else None


def _named(pdf, stamp, want=()):
    """{(prefix, K): /Rect} of the PDF's annotations named `<prefix>-K` (/NM): from its
    object streams (_scanned), or, when that is not exact for this file or misses a
    name of `want`, from its pages with pypdf (_walked)."""
    found = _scanned(pdf, stamp)
    if found is None or any(key not in found for key in want):
        return _walked(pdf, stamp)
    return found


def annotations(pdf, prefix="rdcm", box=False, want=()):
    """The `<prefix>-K` annotations of the PDF: {K: (x, y)} from their /Rect (`box`:
    the whole /Rect, (x0, y0, x1, y1) with x0 <= x1 and y0 <= y1). `want`: the K the
    caller's marks file names (those must all be found if the PDF has them)."""
    key = _stat_key(pdf) if pdf and os.path.isfile(pdf) else None
    if key is None:
        return {}
    out = {}
    for (kind, k), (x0, y0, x1, y1) in _named(*key, want=frozenset((prefix, k) for k in want)).items():
        if kind == prefix:
            out[k] = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)) if box else (x0, y0)
    return out


WORD = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">|xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)<')


@functools.lru_cache(maxsize=2)
def _words(pdf, _stamp):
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
            pages[-1].append((x0, height - y1, x1, height - y0, m.group(7)))
    return pages


def pdf_words(pdf):
    """The PDF's own word boxes (pdftotext -bbox), per page: [[(x0, y0, x1, y1, word)]]
    in PDF points from the page's bottom left; None without pdftotext. Run once per
    version of the file (keyed on its path, mtime and size) for all the checks."""
    if not shutil.which("pdftotext"):
        return None
    key = _stat_key(pdf)
    if key in _KNOWN:
        return _KNOWN[key]
    with _WORDS_LOCK:   # one pdftotext run for a version of the file, also from threads
        return _words(*key) if key else None


_WORDS_LOCK = threading.Lock()
_KNOWN = {}   # (path, (mtime, size)) -> pdf_words of that version, read by another process (known_words)


def known_words(pdf, pages):
    """pdf_words(pdf) of this version of the file is `pages` (read by another process, for a
    worker that checks marks); None: nothing known."""
    key = _stat_key(pdf)
    if pages is not None and key:
        _KNOWN[key] = pages


def read(path, ids, pdf):
    """Join `<job>.rdcite` (None or missing: no marks) with the PDF's `rdcm-K`
    annotations for the citations `ids` (instrument's). -> the marks, plus "unplaced": rows
    without an annotation (should be 0)."""
    marks, unplaced, rows = [], 0, []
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
                if n in ids:
                    rows.append((n, k, page, size))
    rects = annotations(pdf, want=[k for _n, k, _page, _size in rows])
    for n, k, page, size in rows:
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




def verify(pdf, data, tolerance=0.6):
    """Check every mark against the PDF's own word boxes (pdftotext -bbox): a mark
    must sit, within half a character, where a closing bracket (`]` or `)`) of a
    word on its page ends: on the word's line, at that character's share of the
    word's width (a word may run on past its label: "[9]),", "[63][Prop."), or
    for a rotated word of its height, either direction (box shapes do not tell
    it). At a word's end without a bracket: "unusual" (a label without brackets). -> {"checked", "off": [mark +
    {"near"}], "unusual": [mark + {"word"}]}, or None without pdftotext."""
    pages = pdf_words(pdf) if data.get("marks") else None
    if pages is None:
        return None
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
