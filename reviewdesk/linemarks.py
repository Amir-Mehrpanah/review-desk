"""Exact positions of the source lines' text, for the PDF change bars (no SyncTeX).

Before TeX runs, `instrument` rewrites the build directory's copy of the .tex
sources (never the project, never the bundle's sources): on every line that has
text it puts `\\rdlm{N}` at the first safe word start and `\\rdle{N}` at the last
safe word end (N: citemarks.mark_key of the file and the mark's place among the file's
line marks). The safe places are commentmarks.py's, the same as the comment
and word marks': a word start where a comment mark may go (`check`), and a word
end where a comment's end mark may go (`check_ends`, with its one word-end rule
`end_follows`): right after typeset text, never a command's argument, never in
math or a % comment, only in prose (commentmarks.PROSE_ENVS: never in a tabular
or any other environment but the lists, never at the start of an item's text,
never in a file read where the text is not prose). A mark in a heading or a caption is typeset where it stands;
written to the contents, a running head or a bookmark it expands to nothing.
A line with no safe place gets no mark; a mark is never moved to a place nearby.
Typeset, each mark leaves

- a zero-width, borderless PDF link annotation named `rdlm-K` as tall as the
  line's strut (\\strutbox: the line's height and depth at that font size), so
  its /Rect is the typeset line's band at the mark, in page coordinates;
- a line `N K page` in `<job>.rdlin`, written at shipout: the physical page.

Every page shipped out also writes `p page left top bottom`: from LaTeX's page
layout, its text block's left edge, top and bottom (TeX points from the page's
left and bottom edges), also on a page without any mark.

`read` joins the two into

    {"version": 1, "files": {file: {line: {"start": [page, x, top, bottom], "end": [...]}}},
     "pages": {page: [left, top, bottom]}, "made": n, "placed": n}

(`line` 1-based, a string in JSON; PDF points, y up from the page's bottom).
`bars` turns a file's diff hunks into the PDF change bars from these marks.
"""
import bisect
import json
import os

from . import commentmarks, scancache
from .citemarks import DOCUMENTCLASS, annotations, file_numbers, mark_key, pdf_words

MACRO_FILE = "rdlines.tex"
MACROS = r"""% review desk: exact line positions (reviewdesk/linemarks.py); build copy only
\csname newwrite\endcsname\rdlin@out
\csname newcount\endcsname\rdlin@n
\ifdefined\pdfannot
  \def\rdlin@annot{\pdfannot width 0pt height \ht\strutbox depth \dp\strutbox}
\else\ifdefined\pdfextension
  \def\rdlin@annot{\pdfextension annot width 0pt height \ht\strutbox depth \dp\strutbox}
\else
  \def\rdlin@annot#1{\special{pdf:ann width 0pt height \the\ht\strutbox\space depth \the\dp\strutbox\space<<#1>>}}
\fi\fi
% the text block of the page being shipped out, as LaTeX's \@outputpage places it
\def\rdlin@page{\the\dimexpr1in+\hoffset+\if@twoside\ifodd\count\z@\oddsidemargin\else\evensidemargin\fi
  \else\oddsidemargin\fi\relax\space
  \the\dimexpr\paperheight-1in-\voffset-\topmargin-\headheight-\headsep\relax\space
  \the\dimexpr\paperheight-1in-\voffset-\topmargin-\headheight-\headsep-\textheight\relax}
\AddToHook{shipout/background}{\put(0,0){\write\rdlin@out{p \the\ReadonlyShipoutCounter\space\rdlin@page}}}
\AtBeginDocument{\immediate\openout\rdlin@out=\jobname.rdlin\relax
  \ifdefined\pdfstringdefDisableCommands\pdfstringdefDisableCommands{\let\rdlm\@gobble\let\rdle\@gobble}\fi}
\def\rdlin@mark#1{\global\advance\rdlin@n\@ne
  \begingroup\edef\x{\endgroup
    \noexpand\rdlin@annot{/Subtype/Link/Border[0 0 0]/NM(rdlm-\the\rdlin@n)}%
    \write\rdlin@out{#1 \the\rdlin@n\space\noexpand\the\noexpand\ReadonlyShipoutCounter}}\x}
% typeset: the mark; written (the contents, a running head) or expanded: nothing
\def\rdlm{\ifx\protect\@typeset@protect\expandafter\rdlin@start\else\expandafter\@gobble\fi}
\def\rdle{\ifx\protect\@typeset@protect\expandafter\rdlin@end\else\expandafter\@gobble\fi}
\protected\def\rdlin@start#1{\ifx\@onlypreamble\@notprerr\ifmmode\else\leavevmode\rdlin@mark{#1}\fi\fi}
\protected\def\rdlin@end#1{\ifx\@onlypreamble\@notprerr\ifhmode\rdlin@mark{#1}\fi\fi}
"""
PT = 72.0 / 72.27   # PDF points per TeX point


def places(text, main=False):
    """The marks of `text` (a .tex file; `main`: it has a preamble): {line: {"start":
    offset, "end": offset}}, each line with at least one; `start` the line's first
    safe word start (commentmarks.check), `end` its last safe word end
    (commentmarks.check_ends, asked at every place the word-end rule
    commentmarks.end_follows allows and before every closing brace)."""
    starts = [0] + [i + 1 for i, c in enumerate(text) if c == "\n"]
    begins = [i for i, c in enumerate(text) if not c.isspace()]
    verdicts = commentmarks.check(text, begins, main=main)
    ends = [i for i in range(1, len(text) + 1) if not text[i - 1].isspace() and
            (text[i:i + 1] == "}" or commentmarks.end_follows(text, i))]
    found = commentmarks.check_ends(text, ends, main=main).values()
    out = {}
    for at in begins:
        if verdicts[at] is None:
            out.setdefault(bisect.bisect_right(starts, at), {}).setdefault("start", at)
    for at in sorted({where for where, reason in found if reason is None}):
        # a word's end on a line: the character before it is on that line
        out.setdefault(bisect.bisect_right(starts, at - 1), {})["end"] = at
    return out


def _read(path):
    try:
        with open(path, "rb") as handle:
            data = handle.read()
        return data, data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None, None


def instrument(src_dir, source_dir, main, names, pins, cache=scancache.NONE):
    """Mark the lines of the .tex files `names` in the build copy `src_dir` of the
    project at `source_dir`, together with the comment marks already put in
    (`pins`, commentmarks.instrument's result: the marks of both go into the
    original text), and load the macros on the \\documentclass line of `main`. A
    file is marked only when its text before any mark is the file on disk, and
    never a file of `pins["excluded"]` (commentmarks.excluded_files). `cache`: a
    scancache.ScanCache for the scans (places).
    -> {"ids": {N: (file, line, "start" | "end")}, "originals": {name: bytes}} (N: each mark's
    number, citemarks.mark_key with citemarks.file_numbers of `names`)"""
    ids, originals, before = {}, {}, {}
    numbers = file_numbers(names)
    for name in sorted(n for n in names if n.endswith(".tex")):
        path = os.path.join(src_dir, name)
        now = _read(path)[0]
        data = pins["originals"].get(name, now)
        if name in pins.get("excluded", {}) or data is None or data != _read(os.path.join(source_dir, name))[0]:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        found = cache.get("lines", text, lambda: places(text, main=name == main), name == main)
        if not found:
            continue
        inserts = []
        for line in sorted(found):
            for kind, macro in (("start", "rdlm"), ("end", "rdle")):
                if kind in found[line]:
                    key = mark_key(numbers[name], len(inserts))
                    ids[key] = (name, line, kind)
                    inserts.append((found[line][kind], 0, "\\%s{%d}" % (macro, key)))
        # a line's mark before a comment's mark at the same place
        inserts += [(at, 1, mark) for at, mark in pins.get("inserts", {}).get(name, [])]
        marked = commentmarks.insert_marks(text, inserts)
        originals[name], before[name] = data, now
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(marked)
    path = os.path.join(src_dir, main)
    mtext = _read(path)[1]
    m = DOCUMENTCLASS.search(mtext or "")
    if ids and m:
        before.setdefault(main, _read(path)[0])
        originals.setdefault(main, pins["originals"].get(main, before[main]))
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(mtext[:m.start()] + "\\makeatletter\\input{%s}\\makeatother" % MACRO_FILE + mtext[m.start():])
        with open(os.path.join(src_dir, MACRO_FILE), "w", encoding="utf-8") as handle:
            handle.write(MACROS)
    elif ids:   # no \documentclass in main: the marks would be undefined; put every file back
        for name, data in before.items():
            with open(os.path.join(src_dir, name), "wb") as handle:
                handle.write(data)
        ids, originals = {}, {}
    return {"ids": ids, "originals": originals}


def _pt(value):
    return round(float(value[:-2] if value.endswith("pt") else value) * PT, 2)


def read(path, instrumented, pdf):
    """Join `<job>.rdlin` with the PDF's `rdlm-K` annotations for the marks
    `instrumented` made. A mark typeset more than once, or not at all, gives no place."""
    ids = instrumented["ids"]
    seen, pages = {}, {}
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8", errors="replace") as handle:
            for row in handle:
                parts = row.split()
                try:
                    if len(parts) == 5 and parts[0] == "p":
                        pages[str(int(parts[1]))] = [_pt(p) for p in parts[2:]]
                    elif len(parts) == 3:
                        n, k, page = (int(p) for p in parts)
                        if n in ids:
                            seen.setdefault(n, []).append((k, page))
                except ValueError:
                    continue
    rects = annotations(pdf, "rdlm", box=True, want=[row[0] for rows in seen.values() for row in rows])
    files, placed = {}, 0
    for n, (name, line, kind) in ids.items():
        rows = seen.get(n, [])
        if len(rows) != 1 or rows[0][0] not in rects:
            continue
        x0, y0, _x1, y1 = rects[rows[0][0]]
        files.setdefault(name, {}).setdefault(str(line), {})[kind] = [rows[0][1], round(x0, 2), round(y1, 2), round(y0, 2)]
        placed += 1
    return {"version": 1, "files": files, "pages": pages, "made": len(ids), "placed": placed}


def empty():
    return {"version": 1, "files": {}, "pages": {}, "made": 0, "placed": 0}


def load(path):
    """A bundle's linemarks.json (missing or broken: no marks)."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        ok = isinstance(data, dict) and isinstance(data.get("files"), dict) and isinstance(data.get("pages"), dict)
        return data if ok else empty()
    except (OSError, ValueError):
        return empty()


def bars(hunks, data, name, line_map=None):
    """The PDF change bars of each of a file's `hunks` (diff.py, lines of the saved
    file), from the marks of the build in `data` (linemarks.json) for the file
    `name`. `line_map`: the saved file's line -> the built file's line (anchor.line_map;
    0 for a line the build did not have; None when the texts are the same). Only a
    line with an exact mapping has marks.

    A hunk with marked lines gets one bar per page, [first mark, last mark]: from the
    top of the first mark's line on its first page down to the bottom of the last
    mark's line on its last page; a page before the last ends at the text block's
    bottom, a page after the first starts at its top. A deletion, or a hunk with no
    marked line (a \\label, blank lines), gets a tick at the top of the next marked
    line's first mark. -> [[{"page", "left", "top", "bottom", "tick"}]] (PDF points, y up)"""
    lines = data.get("files", {}).get(name, {})
    layout = data.get("pages", {})

    def marks(n):
        built = n if line_map is None else (line_map[n] if 0 < n < len(line_map) else 0)
        at = lines.get(str(built)) if built else None
        return [at[kind] for kind in ("start", "end") if at and kind in at]

    last = len(line_map) - 1 if line_map is not None else max((int(n) for n in lines), default=0)
    out = []
    for hunk in hunks:
        found = [] if hunk["kind"] == "deleted" else [
            m for n in range(hunk["start"], hunk["start"] + hunk["count"]) for m in marks(n)]
        if not found:
            after = hunk["start"] + (0 if hunk["kind"] == "deleted" else hunk["count"])
            nxt = next((marks(n)[0] for n in range(after, last + 1) if marks(n)), None)
            page = layout.get(str(nxt[0])) if nxt else None
            out.append([{"page": nxt[0], "left": page[0], "top": nxt[2], "bottom": nxt[2], "tick": True}] if page else [])
            continue
        first, final = min(m[0] for m in found), max(m[0] for m in found)
        mine = []
        for p in range(first, final + 1):
            page, on = layout.get(str(p)), [m for m in found if m[0] == p]
            if not page:
                continue
            top = max(m[2] for m in on) if p == first else page[1]
            bottom = min(m[3] for m in on) if p == final else page[2]
            mine.append({"page": p, "left": page[0], "top": top, "bottom": bottom, "tick": False})
        out.append(mine)
    return out


def verify(pdf, data, tolerance=0.6):
    """Check every mark against the PDF's own word boxes (citemarks.pdf_words): a
    start sits where a word starts, an end where one ends (commentmarks.ends_word, as
    a comment's end mark), the word inside the mark's line band.
    -> {"checked", "off": [{"file", "line", "kind", "page", "x"}]}, or None without pdftotext."""
    pages = pdf_words(pdf) if data.get("files") else None
    if pages is None:
        return None
    out = {"checked": 0, "off": []}
    for name, lines in sorted(data["files"].items()):
        for line, at in sorted(lines.items(), key=lambda kv: int(kv[0])):
            for kind, (page, x, top, bottom) in sorted(at.items()):
                out["checked"] += 1
                words = pages[page - 1] if 0 < page <= len(pages) else []
                if not any((abs(w[0] - x) <= tolerance if kind == "start" else commentmarks.ends_word(w, x))
                           and bottom <= (w[1] + w[3]) / 2 <= top for w in words):
                    out["off"].append({"file": name, "line": int(line), "kind": kind, "page": page, "x": x})
    return out
