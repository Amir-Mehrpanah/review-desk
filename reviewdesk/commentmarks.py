"""Exact comment positions from the build (no estimate from the PDF's text).

Before TeX runs, `instrument` rewrites the build directory's copy of the .tex
sources (never the project, never the bundle's sources): at the start of each
source comment's text it puts `\\rdpm{N}`, a zero-width mark, as citemarks.py
does after each \\cite. When the mark is typeset it leaves

- a zero-size, borderless PDF link annotation named `rdpm-K` at the point where
  the comment's text starts, on its baseline (the engine writes its /Rect in
  page coordinates after every transformation);
- a line `N K page` in `<job>.rdpin`, written at shipout.

The mark goes in only where it is exact and changes nothing typeset: in the
document body's prose, at a word's start (after a space or a line end, or
right after the `{` of a text command such as \\emph{ that starts a word), or
right before a \\cite the comment starts at; never in math, verbatim, a %
comment, a command name, an argument that is not typeset text (keys, labels,
environment names, optional arguments), a heading or a caption (typeset again
in the contents), never where it would become a command's argument. Anywhere
else the comment gets no mark (and keeps its line-level pin); the mark is never
moved to a place nearby. In vertical mode the mark starts the paragraph
(\\leavevmode), as the character after it would, so the paragraph and its
lines are the same.

`read` joins the two into

    {"version": 1, "marks": {thread id: {"page", "x", "y", "file", "base", "start", "end"}},
     "skipped": [{"id", "file", "line", "reason"}]}

`page` 1-based physical, `x`, `y` in PDF points from the page's bottom left;
`base` the blob id of the text the build compiled, `start`, `end` the comment's
range in it: the page uses a mark only for a comment whose anchor is still that
range of that text.
"""
import json
import os
import re
import shutil
import subprocess

from . import anchor as anchor_mod
from .citemarks import CITE, DOCUMENTCLASS, LABELLED, _code_end, _markable, annotations

MACRO_FILE = "rdpins.tex"
MACROS = r"""% review desk: exact comment positions (reviewdesk/commentmarks.py); build copy only
\csname newwrite\endcsname\rdpin@out
\csname newcount\endcsname\rdpin@n
\ifdefined\pdfannot
  \pdfobjcompresslevel=0
  \def\rdpin@annot{\pdfannot width 0pt height 0pt depth 0pt}
\else\ifdefined\pdfextension
  \pdfvariable objcompresslevel=0
  \def\rdpin@annot{\pdfextension annot width 0pt height 0pt depth 0pt}
\else
  \def\rdpin@annot#1{\special{pdf:ann width 0pt height 0pt depth 0pt <<#1>>}}
\fi\fi
\AtBeginDocument{\immediate\openout\rdpin@out=\jobname.rdpin\relax
  \ifdefined\pdfstringdefDisableCommands\pdfstringdefDisableCommands{\let\rdpm\@gobble}\fi}
\protected\def\rdpm#1{\ifx\@onlypreamble\@notprerr\ifmmode\else\leavevmode\global\advance\rdpin@n\@ne
  \begingroup\edef\x{\endgroup
    \noexpand\rdpin@annot{/Subtype/Link/Border[0 0 0]/NM(rdpm-\the\rdpin@n)}%
    \write\rdpin@out{#1 \the\rdpin@n\space\noexpand\the\noexpand\ReadonlyShipoutCounter}}\x\fi\fi}
"""

# the first argument is typeset text where it stands
TEXT_COMMANDS = frozenset(["emph", "textbf", "textit", "textsl", "textsc", "textup", "textmd", "textrm", "textsf",
                           "texttt", "textnormal", "underline", "mbox", "footnote"])
# their text is typeset again elsewhere (the contents, the list of figures, running heads)
MOVING = frozenset(["part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph",
                    "caption", "title", "author", "date", "thanks", "addcontentsline", "addchap", "addsec",
                    "minisec", "markboth", "markright"])
# the number of mandatory arguments of commands after which text may follow (a mark there
# cannot become their argument); a command not listed: its arguments are not known
ARITY = dict({name: 0 for name in (
    "noindent indent par item centering raggedright raggedleft em bf it sl sc rm sf tt bfseries itshape "
    "slshape scshape upshape mdseries rmfamily sffamily ttfamily normalfont tiny scriptsize footnotesize "
    "small normalsize large Large LARGE huge Huge smallskip medskip bigskip newline linebreak nolinebreak "
    "pagebreak nopagebreak newpage clearpage cleardoublepage maketitle ldots dots textellipsis LaTeX TeX today "
    "appendix frontmatter mainmatter backmatter tableofcontents listoffigures listoftables hfill vfill "
    "quad qquad null relax ignorespaces leavevmode protect footnotemark hline".split()
)}, **{name: 1 for name in (
    "label ref eqref pageref autoref cref Cref nameref url footnotetext textsuperscript textsubscript "
    "vspace hspace input include".split()
)}, **{name: 1 for name in TEXT_COMMANDS | MOVING | LABELLED}, href=2, textcolor=2, colorbox=2, end=1)
ARITY.update({c: 0 for c in "\\,;:! /@%&$#_{}-"})
ARITY.update({"\n": 0, "\t": 0})
# environments that take no mandatory argument (an optional one is fine)
PLAIN_ENVS = frozenset(
    "document abstract itemize enumerate description quote quotation verse center flushleft flushright "
    "theorem lemma proposition corollary definition remark example proof assumption claim conjecture note "
    "figure table figure* table*".split())
MATH_ENVS = frozenset(
    "equation equation* align align* alignat alignat* flalign flalign* gather gather* multline multline* "
    "eqnarray eqnarray* math displaymath split dmath dmath*".split())
VERB_ENVS = frozenset("verbatim verbatim* Verbatim Verbatim* lstlisting minted comment alltt".split())
NONTEXT_ENVS = frozenset("tikzpicture pgfpicture picture axis forest tikzcd".split())
NOT_A_START = set("{}$&#^_~%[]*")
CONTROL = re.compile(r"\\([A-Za-z]+|.)", re.S)
ENV_NAME = re.compile(r"\s*\{([^{}]*)\}")


def _arity(name):
    """The mandatory arguments of a command (`begin:ENV`: an environment's after its
    name), or None when not known."""
    if name.startswith("begin:"):
        return 0 if name[6:] in PLAIN_ENVS else None
    return ARITY.get(name)


def _label(name):
    return "\\" + name if not name.startswith("begin:") else "\\begin{%s}" % name[6:]


def _space_before(text, at):
    """Whether TeX sees a space (or a paragraph end) right before `at`: the source has
    one there that no % comment ate (a line ending in % joins the next line to it)."""
    i = at
    while i > 0 and text[i - 1] in " \t":
        i -= 1
    if i == at and (i == 0 or text[i - 1] != "\n"):
        return i == 0
    if i > 0 and text[i - 1] != "\n":
        return True                       # spaces on the same line
    end = i - 1                           # the line end before `at`
    while end >= 0:
        start = text.rfind("\n", 0, end) + 1
        line = text[start:end]
        cut = _code_end(line)
        if cut == len(line):
            return True                   # the line end is a space (or ends a paragraph)
        if line[:cut].strip():
            return line[:cut][-1] in " \t"   # "word %": the space before the %
        end = start - 1                   # a line with only a comment: TeX sees nothing of it
    return True


def check(text, offsets, main=False):
    """For each offset of `offsets` in `text` (a .tex file; `main`: it has a preamble),
    None when a mark there is exact and safe, else the reason why not."""
    want = sorted(set(offsets))
    out = {}
    root = {"text": not main, "why": "in the preamble", "kind": "root"}
    stack = [root]
    math = None
    last = None           # the last token TeX sees: ("cs", name) | ("close", cmd, args) | ("open", frame) | ("char",) | ("par",)
    pending = None        # (cmd, mandatory args read): a command whose next {...} or [...] is its argument
    q = 0                 # the next query in `want`
    i, n = 0, len(text)

    def skip_to(end, reason):
        nonlocal q
        while q < len(want) and want[q] < end:
            if want[q] >= i:
                out[want[q]] = reason
            q += 1

    def query():
        """The query at i (a token's start), if any."""
        nonlocal q
        while q < len(want) and want[q] < i:
            out.setdefault(want[q], "inside a token")
            q += 1
        if q < len(want) and want[q] == i:
            out[i] = judge()
            q += 1

    def judge():
        if math:
            return "in math"
        for frame in stack:
            if not frame["text"]:
                return frame["why"]
        c = text[i]
        cite = c == "\\" and CITE.match(text, i) and _markable(CITE.match(text, i))
        if c == "\\" and not cite:
            m = CONTROL.match(text, i)
            return "starts at a command ({})".format(m.group(0) if m else "\\")
        if c.isspace():
            return "starts at a space"
        if c in NOT_A_START:
            return "starts at `{}`".format(c)
        prev = text[i - 1] if i else "\n"
        if prev == "{":
            top = stack[-1]
            opener = top.get("opened")
            if top["kind"] not in ("text-arg", "group") or opener is None or opener < 0 or not _space_before(text, opener):
                return "right after a `{` that does not start a word (a text command's or a group's)"
        elif cite and prev == "~":
            pass
        elif not _space_before(text, i):
            return ("not at a word's start (the line before ends in a % comment)" if prev == "\n"
                    else "not at a word's start (after `{}`)".format(prev))
        if last and last[0] == "cs" and _arity(last[1]) != 0:
            return "right after {}, whose arguments are not known".format(_label(last[1]))
        if last and last[0] == "close" and (_arity(last[1]) is None or last[2] < _arity(last[1])):
            return "right after an argument of {}, which may take more".format(_label(last[1]))
        return None

    while i < n:
        c = text[i]
        if c == "%":
            end = text.find("\n", i)
            end = n if end < 0 else end + 1
            skip_to(end, "in a % comment")
            i = end
            continue
        if c in " \t\n\r":
            j = i
            while j < n and text[j] in " \t\r\n":
                j += 1
            skip_to(j, "at a space")
            if text.count("\n", i, j) >= 2:   # a blank line: a paragraph end
                last, pending = ("par",), None
            i = j
            continue
        query()
        if c == "\\":
            m = CONTROL.match(text, i)
            if not m:
                i += 1
                continue
            name, end = m.group(1), m.end()
            skip_to(end, "inside a command name" if name.isalpha() else "between a backslash and its command")
            i = end
            if name == "verb" or name == "verb*":
                if i < n and text[i] == "*":
                    i += 1
                close = text.find(text[i], i + 1) if i < n else -1
                close = n if close < 0 else close + 1
                skip_to(close, "in \\verb")
                i, last, pending = close, ("char",), None
                continue
            if name in ("begin", "end"):
                e = ENV_NAME.match(text, i)
                if not e:
                    last, pending = ("cs", name), (name, 0)
                    continue
                env = e.group(1).strip()
                skip_to(e.end(), "in an environment's name")
                i = e.end()
                if name == "begin":
                    if env in VERB_ENVS:
                        stop = re.compile(r"\\end\s*\{%s\}" % re.escape(env)).search(text, i)
                        stop = n if not stop else stop.end()
                        skip_to(stop, "in a verbatim environment")
                        i, last, pending = stop, ("char",), None
                        continue
                    if env in MATH_ENVS and not math:
                        math = {"close": env}
                    if env == "document" and main:
                        root["text"] = True
                    stack.append({"kind": "env", "env": env, "text": env not in NONTEXT_ENVS,
                                  "why": "in a {} environment".format(env)})
                    key = "begin:" + env
                    last, pending = ("close", key, 0), (key, 0)
                else:
                    if math and math["close"] == env:
                        math = None
                    for k in range(len(stack) - 1, 0, -1):
                        if stack[k]["kind"] == "env" and stack[k]["env"] == env:
                            del stack[k:]
                            break
                    if env == "document" and main:
                        root.update(text=False, why="after \\end{document}")
                    last, pending = ("close", "end", 1), None
                continue
            if name in ("(", "["):
                math = math or {"close": "\\)" if name == "(" else "\\]"}
                last, pending = ("char",), None
                continue
            if name in (")", "]"):
                if math and math["close"] == "\\" + name:
                    math = None
                last, pending = ("char",), None
                continue
            last, pending = ("cs", name), (name, 0)
            if i < n and text[i] == "*" and name.isalpha():   # a starred form
                skip_to(i + 1, "in a command's star")
                i += 1
            continue
        if c == "$":
            two = text.startswith("$$", i)
            close = "$$" if two else "$"
            if math and math["close"] == close:
                math = None
            elif not math:
                math = {"close": close}
            i += 2 if two else 1
            last, pending = ("char",), None
            continue
        after_cmd = pending and last and last[0] in ("cs", "close") and last[1] == pending[0]
        if c == "{":
            if after_cmd:
                cmd, k = pending
                if cmd in MOVING:
                    frame = {"kind": "arg", "text": False, "why": "in {}'s argument (typeset again in the contents)".format(_label(cmd))}
                elif cmd in TEXT_COMMANDS and k == 0:
                    start = i
                    while start > 0 and text[start - 1] in " \t":
                        start -= 1
                    frame = {"kind": "text-arg", "text": True, "why": None,
                             "opened": text.rfind("\\" + cmd, 0, start)}
                else:
                    frame = {"kind": "arg", "text": False, "why": "in an argument of {}".format(_label(cmd))}
                frame.update(cmd=cmd, args=k + 1)
            else:
                frame = {"kind": "group", "text": True, "why": None, "opened": i}
            stack.append(frame)
            last, pending = ("open",), None
            i += 1
            continue
        if c == "}":
            frame = stack.pop() if len(stack) > 1 and stack[-1]["kind"] != "env" else None
            if frame and frame.get("cmd"):
                last, pending = ("close", frame["cmd"], frame["args"]), (frame["cmd"], frame["args"])
            else:
                last, pending = ("char",), None
            i += 1
            continue
        if c == "[" and after_cmd:
            cmd, k = pending
            stack.append({"kind": "opt", "text": False, "why": "in an optional argument of {}".format(_label(cmd)),
                          "cmd": cmd, "args": k})
            last, pending = ("open",), None
            i += 1
            continue
        if c == "]" and stack[-1]["kind"] == "opt":
            frame = stack.pop()
            last, pending = ("close", frame["cmd"], frame["args"]), (frame["cmd"], frame["args"])
            i += 1
            continue
        last, pending = ("char",), None
        i += 1
    for at in want[q:]:
        out.setdefault(at, "past the end of the file")
    return out


def _offset(text, at):
    starts = anchor_mod._line_starts(text)
    return starts[at["line"] - 1] + at["ch"], starts[at["end_line"] - 1] + at["end_ch"]


def _read_text(path):
    try:
        with open(path, "rb") as handle:
            data = handle.read()
        return data, data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None, None


def instrument(src_dir, source_dir, main, threads, blob):
    """Mark the start of each source comment of `threads` (open or resolved) in the
    build copy `src_dir` of the project at `source_dir`, and load the macros on the
    \\documentclass line of `main`. A comment is marked only when its file in the
    build copy is the file on disk, its text is in it (anchor.relocate from its base,
    `blob(sha)` -> text) and its start is a safe place (`check`).
    -> {"ids": [thread id], "made": {thread id: {"file", "line", "base", "start", "end"}},
        "skipped": [{"id", "file", "line", "reason"}], "originals": {name: bytes}}"""
    by_file, skipped = {}, []
    for thread in threads:
        a = thread.get("anchor") or {}
        if a.get("type") == "source" and thread.get("status") in ("open", "resolved"):
            by_file.setdefault(a["file"], []).append(thread)
    ids, made, originals = [], {}, {}
    for name in sorted(by_file):
        def skip(thread, reason, line=None):
            skipped.append({"id": thread["id"], "file": name, "line": line or thread["anchor"].get("line"), "reason": reason})
        data, text = _read_text(os.path.join(src_dir, name))
        disk = _read_text(os.path.join(source_dir, name))[0]
        if text is None or not name.endswith(".tex"):
            for t in by_file[name]:
                skip(t, "not a .tex file of the build")
            continue
        if disk != data:
            for t in by_file[name]:
                skip(t, "the build's copy of the file is not the file on disk (a chapter build's main file, or an edit during the build)")
            continue
        base = anchor_mod.text_id(text)
        places = []
        for t in by_file[name]:
            a = t["anchor"]
            at, _ = anchor_mod.relocate(text, a, blob(a["base"]) if a.get("base") else None)
            if at["status"] == "removed":
                skip(t, "its text is not in the file: " + at.get("reason", ""))
                continue
            start, end = _offset(text, at)
            places.append((t, start, end, at["line"]))
        verdicts = check(text, [p[1] for p in places], main=name == main)
        inserts = []
        for t, start, end, line in places:
            if verdicts[start]:
                skip(t, verdicts[start], line)
                continue
            if any(start == s for s, _ in inserts):
                skip(t, "another comment starts at the same place", line)
                continue
            ids.append(t["id"])
            made[t["id"]] = {"file": name, "line": line, "base": base, "start": start, "end": end}
            inserts.append((start, "\\rdpm{%d}" % (len(ids) - 1)))
        if not inserts:
            continue
        marked = text
        for at, mark in sorted(inserts, reverse=True):
            marked = marked[:at] + mark + marked[at:]
        originals[name] = data
        with open(os.path.join(src_dir, name), "w", encoding="utf-8") as handle:
            handle.write(marked)
    # the macros, on main's \documentclass line (main may hold marks itself)
    path = os.path.join(src_dir, main)
    mdata, mtext = _read_text(path)
    m = DOCUMENTCLASS.search(mtext or "")
    if ids and m:
        originals.setdefault(main, mdata)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(mtext[:m.start()] + "\\makeatletter\\input{%s}\\makeatother" % MACRO_FILE + mtext[m.start():])
        with open(os.path.join(src_dir, MACRO_FILE), "w", encoding="utf-8") as handle:
            handle.write(MACROS)
    elif ids:   # no \documentclass in main: the marks would be undefined; put every file back
        for name, data in originals.items():
            with open(os.path.join(src_dir, name), "wb") as handle:
                handle.write(data)
        skipped += [dict(made[i], id=i, reason="no \\documentclass in the main file") for i in ids]
        ids, made, originals = [], {}, {}
    return {"ids": ids, "made": made, "skipped": skipped, "originals": originals}


def read(path, instrumented, pdf):
    """Join `<job>.rdpin` with the PDF's `rdpm-K` annotations for the marks
    `instrumented` made (`instrument`'s result). A mark typeset more than once,
    or not at all, gives no place (skipped, with the reason)."""
    ids, made = instrumented["ids"], instrumented["made"]
    rects = annotations(pdf, "rdpm")
    seen = {}
    if path and os.path.isfile(path):
        with open(path, encoding="utf-8", errors="replace") as handle:
            for row in handle:
                parts = row.split()
                if len(parts) != 3:
                    continue
                try:
                    n, k, page = (int(p) for p in parts)
                except ValueError:
                    continue
                if 0 <= n < len(ids):
                    seen.setdefault(ids[n], []).append((k, page))
    marks, skipped = {}, list(instrumented["skipped"])
    for tid in ids:
        rows = seen.get(tid, [])
        info = made[tid]
        if len(rows) != 1 or rows[0][0] not in rects:
            reason = ("not typeset in this build" if not rows else "typeset {} times".format(len(rows)) if len(rows) > 1
                      else "no position annotation in the PDF")
            skipped.append({"id": tid, "file": info["file"], "line": info["line"], "reason": reason})
            continue
        x, y = rects[rows[0][0]]
        marks[tid] = dict(info, page=rows[0][1], x=x, y=y)
    return {"version": 1, "marks": marks, "skipped": skipped}


def empty():
    return {"version": 1, "marks": {}, "skipped": []}


def load(path):
    """A bundle's commentmarks.json (missing or broken: no marks)."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) and isinstance(data.get("marks"), dict) else empty()
    except (OSError, ValueError):
        return empty()


def mark_for(data, thread):
    """The mark of a source comment whose anchor (placed in the current text) is the
    range of the text the mark was made in, else None. -> {"page", "x", "y"}"""
    m = data["marks"].get(thread.get("id"))
    a = thread.get("anchor") or {}
    if not m or a.get("type") != "source" or a.get("file") != m["file"]:
        return None
    if (a.get("base"), a.get("start"), a.get("end")) != (m["base"], m["start"], m["end"]):
        return None
    return {"page": m["page"], "x": m["x"], "y": m["y"]}


WORD = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">|xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)<')


def verify(pdf, data, tolerance=0.6):
    """Check every mark against the PDF's own word boxes (pdftotext -bbox): it must
    sit where a word on its page starts, on that word's line. -> {"checked", "off":
    [mark + {"id", "near"}]}, or None without pdftotext."""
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
            pages[-1].append((x0, height - y1, x1, height - y0, m.group(7)))
    out = {"checked": 0, "off": []}
    for tid, mark in sorted(data["marks"].items()):
        out["checked"] += 1
        words = pages[mark["page"] - 1] if 0 < mark["page"] <= len(pages) else []
        if not any(abs(w[0] - mark["x"]) <= tolerance and w[1] - 1 <= mark["y"] <= w[3] + 1 for w in words):
            near = min(words, key=lambda w: abs(w[0] - mark["x"]) + abs(w[1] - mark["y"]), default=None)
            out["off"].append(dict(mark, id=tid, near=near[4] if near else None))
    return out
